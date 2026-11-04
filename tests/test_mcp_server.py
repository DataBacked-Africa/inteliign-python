import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import intellign.mcp.server as srv


@pytest.fixture(autouse=True)
def _reset_client():
    srv._client_instance = None
    yield
    srv._client_instance = None


def _mock_client():
    return AsyncMock()


async def test_create_problem_tool_validates_spec():
    client = _mock_client()
    client.create_problem = AsyncMock(return_value="p1")
    with patch.object(srv, "_client", return_value=client):
        out = await srv.create_problem({
            "problem_type": "assignment",
            "entities": {"rows": [{"id": "r1", "skills": "a"}]},
            "targets": {"rows": [{"id": "t1", "required_skills": "a"}]},
            "objectives": [{"metric": "skill_match", "weight": 60,
                            "entity_column": "skills", "target_column": "required_skills"}],
        })
    assert out["problem_id"] == "p1"


async def test_create_problem_tool_reports_invalid_spec():
    out = await srv.create_problem({"problem_type": "assignment"})
    assert "error" in out
    assert "objectives" in out["error"] or "entities" in out["error"]


async def test_solve_problem_waits_and_returns_result():
    job = AsyncMock()
    job.id = "j1"
    result = MagicMock(assignments=[{"resource_id": "r1", "target_id": "t1"}],
                       metrics={"m": 1}, best_fitness=0.8)
    job.wait = AsyncMock(return_value=result)
    client = _mock_client()
    client.solve_problem = AsyncMock(return_value=job)
    with patch.object(srv, "_client", return_value=client):
        out = await srv.solve_problem("p1", wait=True, timeout_s=30)
    assert out["assignments"][0]["target_id"] == "t1"
    assert out["best_fitness"] == 0.8


async def test_list_templates_tool():
    client = _mock_client()
    client.templates = AsyncMock(return_value=[{"name": "x"}])
    with patch.object(srv, "_client", return_value=client):
        out = await srv.list_templates()
    assert out["templates"][0]["name"] == "x"


def test_spec_schema_resource():
    schema = json.loads(srv.spec_schema())
    assert schema.get("title") == "ProblemSpec" or "properties" in schema


async def test_mcp_app_registers_tools():
    tools = await srv.mcp.list_tools()
    names = {t.name for t in tools}
    assert {"create_problem", "solve_problem", "get_status", "get_result",
            "list_templates", "get_template"} <= names


def test_base_url_normalizes_missing_scheme(monkeypatch):
    monkeypatch.setenv("INTELLIGN_BASE_URL", "backend.railway.internal:8080")
    assert srv._base_url() == "http://backend.railway.internal:8080"
    monkeypatch.setenv("INTELLIGN_BASE_URL", "api.intellign.ai")
    assert srv._base_url() == "https://api.intellign.ai"
    monkeypatch.setenv("INTELLIGN_BASE_URL", "https://api.intellign.ai")
    assert srv._base_url() == "https://api.intellign.ai"


# ---------------------------------------------------------------------------------------------------- the HTTP surface
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}}
MCP_ACCEPT = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _client():
    from starlette.testclient import TestClient
    srv.mcp._session_manager = None    # FastMCP keeps one session manager, which runs once: a fresh one per test app
    return TestClient(srv.http_app(), base_url="http://localhost:8001", follow_redirects=False)


def test_the_page_at_the_root_is_the_brand_page_with_this_servers_own_address():
    with _client() as c:
        r = c.get("/", headers={"x-forwarded-proto": "https", "x-forwarded-host": "mcp.intellign.ai"})
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    page = r.text
    assert "https://mcp.intellign.ai/mcp" in page and "{base}" not in page
    assert 'class="mark"' in page and 'fill="currentColor"' in page          # the wordmark, in the page's colour
    assert 'href="/favicon.ico"' in page and 'href="/apple-touch-icon.png"' in page
    assert "#5C1427" in page and "Instrument Serif" in page


def test_the_brand_icons_are_served():
    with _client() as c:
        for path, media in (("/favicon.ico", "image/x-icon"), ("/apple-touch-icon.png", "image/png"),
                            ("/icon.svg", "image/svg+xml"), ("/icon-512.png", "image/png")):
            r = c.get(path)
            assert r.status_code == 200 and r.headers["content-type"].startswith(media) and r.content, path


def test_a_browser_on_the_mcp_address_goes_to_the_page_not_a_protocol_error():
    with _client() as c:
        for accept in ("text/html,application/xhtml+xml", "*/*", ""):
            r = c.get("/mcp", headers={"Accept": accept} if accept else {})
            assert r.status_code == 307 and r.headers["location"] == "/", accept


def test_an_mcp_client_still_connects_on_the_mcp_address():
    with _client() as c:
        r = c.post("/mcp", headers=MCP_ACCEPT, json=INIT)
        assert r.status_code == 200, r.text
        assert "intellign" in r.text                               # the server's own name in the handshake
        stream = c.get("/mcp", headers={"Accept": "text/event-stream"})
        assert stream.status_code != 307                            # the client's stream request is never redirected


def test_json_only_clients_are_served_when_switched_on(monkeypatch):
    monkeypatch.setenv("INTELLIGN_MCP_JSON_RESPONSE", "1")
    monkeypatch.setattr(srv.mcp.settings, "json_response", False)
    try:
        with _client() as c:
            r = c.post("/mcp", headers={"Accept": "application/json", "Content-Type": "application/json"}, json=INIT)
        assert r.status_code == 200 and r.json()["result"]["serverInfo"]["name"] == "intellign", r.text
    finally:
        srv.mcp.settings.json_response = False
