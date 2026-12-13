import httpx
import pytest
from packaging.version import Version

from burrow.core.updates import (
    DEFAULT_INDEX,
    UpdateError,
    check_for_update,
    configured_index,
    latest_compatible,
    validate_index,
)

INDEX = "https://packages.example.test/artifactory/api/pypi/python-local/simple"


async def test_check_uses_artifactory_simple_index_and_filters_versions(monkeypatch):
    client = httpx.AsyncClient
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(
            200,
            text="""
                <a href="burrow-0.2.0-py3-none-any.whl#sha256=123">0.2.0</a>
                <a href="burrow-0.3.0.tar.gz" data-yanked>0.3.0</a>
                <a href="burrow-0.4.0rc1.tar.gz">preview</a>
                <a href="burrow-0.5.0.tar.gz" data-requires-python="&gt;=99">unsupported</a>
                <a href="other-1.0.0.tar.gz">other package</a>
                <a href="burrow-0.6.0-cp99-cp99-win_amd64.whl">wrong platform</a>
            """,
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs),
    )
    monkeypatch.setenv("UV_INDEX_BURROW_USERNAME", "")
    monkeypatch.setenv("UV_INDEX_BURROW_PASSWORD", "sample")
    monkeypatch.delenv("BURROW_UPDATE_USERNAME", raising=False)
    monkeypatch.delenv("BURROW_UPDATE_PASSWORD", raising=False)
    assert await check_for_update(INDEX, current="0.1.0") == Version("0.2.0")
    assert str(requests[0].url) == INDEX + "/burrow/"
    assert requests[0].headers["authorization"] == "Basic OnNhbXBsZQ=="
    assert latest_compatible([], Version("0.2.0")) is None


async def test_update_check_does_not_follow_redirects(monkeypatch):
    client = httpx.AsyncClient
    visited = []

    def respond(request):
        visited.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://another.example.test/"})

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs),
    )
    with pytest.raises(UpdateError, match="HTTP 302"):
        await check_for_update(INDEX, current="0.1.0")
    assert visited == ["packages.example.test"]


@pytest.mark.parametrize(
    "url",
    [
        "http://packages.example.test/simple",
        "https://user:pass@example.test/simple",
        INDEX + "?auth=secret",
    ],
)
def test_update_index_rejects_insecure_or_embedded_credentials(url):
    with pytest.raises(ValueError, match="without credentials"):
        validate_index(url)


def test_json_simple_index_accepts_empty_yank_reason_as_yanked():
    from burrow.core.updates import index_files

    files = index_files(
        b'{"files":[{"filename":"burrow-1.0.0.tar.gz","yanked":""},'
        b'{"filename":"burrow-0.3.0.tar.gz","yanked":false,"requires-python":null}]}',
        "application/vnd.pypi.simple.v1+json; charset=utf-8",
    )
    assert latest_compatible(files, Version("0.1")) == Version("0.3")


def test_configured_index_uses_default_and_respects_env_override(monkeypatch):
    monkeypatch.delenv("BURROW_UPDATE_INDEX", raising=False)
    assert configured_index() == DEFAULT_INDEX
    override = "https://staging.example.test/artifactory/pypi/simple"
    monkeypatch.setenv("BURROW_UPDATE_INDEX", f" {override}/ ")
    assert configured_index() == override
