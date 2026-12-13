"""GET-only RabbitMQ Management topology reader."""

import asyncio
from urllib.parse import quote

import httpx

from burrow.live_topology.model import Graph, parse_graph

LIST_ENDPOINTS = frozenset({"exchanges", "queues", "bindings", "consumers", "vhosts"})


def vhost_segment(vhost: str) -> str:
    if vhost in {".", ".."}:
        return "%2E" * len(vhost)
    return quote(vhost, safe="")


class TopologyError(Exception):
    """A safe management error for display to the operator."""


class Reader:
    def __init__(
        self,
        management: str,
        auth: tuple[str, str],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.client = httpx.AsyncClient(
            base_url=f"{management.rstrip('/')}/api/",
            auth=auth,
            timeout=8,
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        )

    async def close(self) -> None:
        await self.client.aclose()

    async def overview(self) -> dict:
        payload = await self._get("overview")
        if not isinstance(payload, dict):
            raise TopologyError("Management API returned an unexpected overview response.")
        return payload

    async def _get(self, path: str, **params: str | int):
        try:
            response = await self.client.get(path, params=params)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            if status in (401, 403):
                raise TopologyError(
                    "Management API denied access. Check credentials and vhost permissions."
                ) from None
            raise TopologyError(f"Management API returned HTTP {status}.") from None
        except httpx.TimeoutException:
            raise TopologyError("Management API timed out.") from None
        except httpx.HTTPError, ValueError:
            raise TopologyError(
                "Cannot read the Management API. Check the URL, TLS and plugin."
            ) from None

    async def rows(self, kind: str, scope: str | None, *, columns: str = "") -> list[dict]:
        if kind not in LIST_ENDPOINTS:
            raise TopologyError("That endpoint is outside the read-only topology API.")
        path = kind if scope is None else f"{kind}/{vhost_segment(scope)}"
        params: dict[str, str | int] = {"columns": columns} if columns else {}
        paginated = kind in {"queues", "exchanges"}
        rows: list[dict] = []
        for page in range(1, 10_001):
            if paginated:
                params.update(page=page, page_size=250, pagination="true")
            payload = await self._get(path, **params)
            if isinstance(payload, list):
                return [row for row in payload if isinstance(row, dict)]
            if paginated and isinstance(payload, dict) and isinstance(payload.get("items"), list):
                rows.extend(row for row in payload["items"] if isinstance(row, dict))
                last = payload.get("page_count")
                if type(last) is not int or page >= last:
                    return rows
            else:
                raise TopologyError("Management API returned an unexpected topology response.")
        raise TopologyError("Management API returned too many topology pages.")

    async def vhosts(self) -> list[str]:
        return sorted(
            {
                row["name"]
                for row in await self.rows("vhosts", None, columns="name")
                if isinstance(row.get("name"), str)
            }
        )

    async def structure(self, scope: str | None, *, definitions: bool = False) -> Graph:
        if definitions:
            suffix = "" if scope is None else f"/{vhost_segment(scope)}"
            payload = await self._get(f"definitions{suffix}")
            if not isinstance(payload, dict):
                raise TopologyError("Management API returned unexpected definitions.")

            def definitions_rows(kind: str) -> list[dict]:
                values = payload.get(kind)
                if not isinstance(values, list):
                    return []
                return [
                    {**row, "vhost": row.get("vhost", scope)}
                    for row in values
                    if isinstance(row, dict)
                ]

            exchanges, queues, bindings = map(definitions_rows, ("exchanges", "queues", "bindings"))
            return parse_graph(exchanges, queues, bindings, [])
        exchanges, queues, bindings, consumers = await asyncio.gather(
            self.rows("exchanges", scope, columns="name,vhost,type,durable,arguments"),
            self.rows("queues", scope, columns="name,vhost,type,durable,arguments"),
            self.rows("bindings", scope),
            self.rows("consumers", scope, columns="queue,consumer_tag,channel_details,active"),
        )
        return parse_graph(exchanges, queues, bindings, consumers)

    async def rates(self, scope: str | None) -> tuple[list[dict], list[dict]]:
        queues, exchanges = await asyncio.gather(
            self.rows(
                "queues",
                scope,
                columns=(
                    "name,vhost,messages_ready,messages_unacknowledged,consumers,message_stats"
                ),
            ),
            self.rows("exchanges", scope, columns="name,vhost,message_stats"),
        )
        return queues, exchanges
