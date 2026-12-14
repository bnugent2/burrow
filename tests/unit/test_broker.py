import json
import re

import httpx
import pytest

from burrow.broker.client import Broker, BrokerError, status_failure
from burrow.core.models import Source


async def test_management_pagination_bindings_and_queue_creation(monkeypatch):
    requests = []

    def respond(request):
        requests.append(request)
        assert request.headers["authorization"] == "Basic dXNlcjpwYXNz"
        path = request.url.raw_path.split(b"?")[0]
        assert b"/team%2Fdev" in path
        if request.method == "PUT":
            assert path == b"/rabbit/api/queues/team%2Fdev/orders%2Feu"
            assert json.loads(request.content) == {
                "durable": True,
                "auto_delete": False,
                "arguments": {},
            }
            return httpx.Response(201)
        if path.endswith(b"/bindings/source"):
            return httpx.Response(
                200,
                json=[
                    {
                        "destination": "orders/eu",
                        "destination_type": "queue",
                        "routing_key": "order.*",
                        "arguments": {},
                    }
                ],
            )
        if b"/exchanges/" in path:
            page = int(request.url.params["page"])
            return httpx.Response(
                200,
                json={
                    "page_count": 2,
                    "items": [{"name": f"events-{page}", "type": "topic"}],
                },
            )
        return httpx.Response(200, json=[{"name": "orders/eu", "type": "classic"}])

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs),
    )
    broker = Broker(
        "http://localhost/rabbit", "amqp://user:pass@localhost/team%2Fdev", "user", "pass"
    )

    assert [source.name for source in await broker.topology()] == [
        "events-1",
        "events-2",
        "orders/eu",
    ]
    (binding,) = await broker.bindings(Source("Exchange", "events-1", "topic"))
    assert binding.destination == "orders/eu"
    await broker.create_queue("orders/eu", True)
    assert len(requests) == 5
    assert "user:pass" not in broker.identity


async def test_management_auth_error_omits_credentials(monkeypatch):
    client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(401))
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: client(transport=transport, **kwargs)
    )
    broker = Broker("http://localhost", "amqp://user:pass@localhost", "user", "pass")
    try:
        await broker.topology()
    except BrokerError as exc:
        assert str(exc).startswith("Management API returned HTTP 401. Check the username")
        assert "user:pass" not in str(exc)
    else:
        raise AssertionError("Expected a broker authentication error")


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"),
            "use an http:// URL with the plain management port",
        ),
        (
            httpx.ConnectError("[SSL: WRONG_VERSION_NUMBER] wrong version number"),
            "does not speak TLS",
        ),
        (httpx.RemoteProtocolError("illegal request line"), "may expect TLS"),
        (httpx.ConnectTimeout("timed out"), "did not answer within 8 seconds"),
        (httpx.ConnectError("refused"), "management plugin is enabled"),
        (ValueError("Expecting value"), "not Management API JSON"),
    ],
)
async def test_management_failures_name_the_cause_and_the_fix(monkeypatch, error, expected):
    def fail(request):
        raise error

    client = httpx.AsyncClient
    transport = httpx.MockTransport(fail)
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: client(transport=transport, **kwargs)
    )
    broker = Broker("http://localhost", "amqp://user:pass@localhost", "user", "pass")
    with pytest.raises(BrokerError, match=re.escape(expected)):
        await broker.request("GET", "overview")


@pytest.mark.parametrize(
    ("status", "expected"),
    [(403, "management tag"), (404, "vhost may not exist"), (503, "pods are Ready"), (418, "418.")],
)
def test_management_status_advice(status, expected):
    assert expected in status_failure(status)
