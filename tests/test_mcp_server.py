import json
import os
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
KEY = "ik_test_0123456789abcdef"
MCP_ACCEPT = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
              "Authorization": f"Bearer {KEY}"}


def _client():
    from starlette.testclient import TestClient
    srv.mcp._session_manager = None    # FastMCP keeps one session manager, which runs once: a fresh one per test app
    srv._bridge = None                 # sign-in set up afresh, with a known secret
    os.environ["INTELLIGN_MCP_SECRET"] = "test-secret-for-sealing"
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
            r = c.post("/mcp", headers={"Accept": "application/json", "Content-Type": "application/json",
                                        "Authorization": f"Bearer {KEY}"}, json=INIT)
        assert r.status_code == 200 and r.json()["result"]["serverInfo"]["name"] == "intellign", r.text
    finally:
        srv.mcp.settings.json_response = False


# ------------------------------------------------------------------- sign-in for clients that cannot send headers
CALLBACK = "https://claude.ai/api/mcp/auth_callback"


def _pkce():
    import base64
    import hashlib
    import secrets
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _local(url):
    from urllib.parse import urlparse
    u = urlparse(url)
    return u.path + ("?" + u.query if u.query else "")


def _sign_in(c, monkeypatch, key=KEY, client_id=None):
    """Register (unless a client id is given), authorize, paste the key, come back with a code: the code and verifier."""
    from urllib.parse import parse_qs, urlparse

    async def accepted(_key):
        return None
    monkeypatch.setattr(srv._bridge, "_check_key", accepted)
    if client_id is None:
        reg = c.post("/register", json={"redirect_uris": [CALLBACK], "client_name": "Claude",
                                        "token_endpoint_auth_method": "none",
                                        "grant_types": ["authorization_code", "refresh_token"]})
        assert reg.status_code == 201, reg.text
        client_id = reg.json()["client_id"]
    verifier, challenge = _pkce()
    auth = c.get("/authorize", params={"response_type": "code", "client_id": client_id, "redirect_uri": CALLBACK,
                                       "code_challenge": challenge, "code_challenge_method": "S256", "state": "xyz"})
    assert auth.status_code == 302, auth.text
    page = c.get(_local(auth.headers["location"]))
    assert page.status_code == 200 and "to Intellign</h1>" in page.text and 'name="api_key"' in page.text
    req = parse_qs(urlparse(auth.headers["location"]).query)["req"][0]
    done = c.post("/connect", data={"req": req, "api_key": key})
    assert done.status_code == 302, done.text
    back = urlparse(done.headers["location"])
    assert f"{back.scheme}://{back.netloc}{back.path}" == CALLBACK
    q = parse_qs(back.query)
    assert q["state"] == ["xyz"]
    return client_id, q["code"][0], verifier


def test_without_a_key_the_mcp_address_asks_the_client_to_sign_in():
    with _client() as c:
        r = c.post("/mcp", headers={k: v for k, v in MCP_ACCEPT.items() if k != "Authorization"}, json=INIT)
        assert r.status_code == 401
        assert "resource_metadata" in r.headers["www-authenticate"]
        meta = c.get("/.well-known/oauth-authorization-server").json()
        assert meta["issuer"].rstrip("/") == "https://mcp.intellign.ai"
        assert meta["registration_endpoint"] == "https://mcp.intellign.ai/register"
        assert "S256" in meta["code_challenge_methods_supported"]
        rs = c.get("/.well-known/oauth-protected-resource/mcp").json()
        assert rs["resource"] == "https://mcp.intellign.ai/mcp"


def test_claude_signs_in_by_pasting_a_key_and_the_token_carries_it(monkeypatch):
    with _client() as c:
        client_id, code, verifier = _sign_in(c, monkeypatch)
        tok = c.post("/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK,
                                     "client_id": client_id, "code_verifier": verifier})
        assert tok.status_code == 200, tok.text
        t = tok.json()
        assert KEY not in t["access_token"] and t["refresh_token"]       # sealed, never the key in the clear
        assert srv._bridge.api_key_for(t["access_token"]) == KEY
        headers = {**MCP_ACCEPT, "Authorization": f"Bearer {t['access_token']}"}
        assert c.post("/mcp", headers=headers, json=INIT).status_code == 200
        again = c.post("/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"],
                                       "client_id": client_id})
        assert again.status_code == 200 and srv._bridge.api_key_for(again.json()["access_token"]) == KEY
        # the code cannot be used without its verifier, and a forged token is refused
        bad = c.post("/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK,
                                     "client_id": client_id, "code_verifier": "wrong" * 10})
        assert bad.status_code == 400
        assert c.post("/mcp", headers={**MCP_ACCEPT, "Authorization": "Bearer forged"}, json=INIT).status_code == 401


def test_sign_in_survives_a_restart_and_a_lost_registration(monkeypatch):
    with _client() as c:
        _cid, code, verifier = _sign_in(c, monkeypatch, client_id="registered-before-the-restart")
        tok = c.post("/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK,
                                     "client_id": "registered-before-the-restart", "code_verifier": verifier})
        assert tok.status_code == 200, tok.text
        access = tok.json()["access_token"]
    with _client() as c:                                                 # a new process, the same secret
        assert c.post("/mcp", headers={**MCP_ACCEPT, "Authorization": f"Bearer {access}"}, json=INIT).status_code == 200


def test_a_wrong_key_is_explained_on_the_page_and_unknown_callbacks_are_refused(monkeypatch):
    from urllib.parse import parse_qs, urlparse
    with _client() as c:
        _v, challenge = _pkce()
        auth = c.get("/authorize", params={"response_type": "code", "client_id": "someone", "redirect_uri": CALLBACK,
                                           "code_challenge": challenge, "code_challenge_method": "S256"})
        req = parse_qs(urlparse(auth.headers["location"]).query)["req"][0]
        r = c.post("/connect", data={"req": req, "api_key": "not-a-key"})
        assert r.status_code == 400 and "start with ik_" in r.text

        async def refused(_key):
            return "Intellign did not accept that key."
        monkeypatch.setattr(srv._bridge, "_check_key", refused)
        r = c.post("/connect", data={"req": req, "api_key": KEY})
        assert r.status_code == 400 and "did not accept" in r.text and KEY not in r.text
        assert c.get("/connect", params={"req": "tampered"}).status_code == 400
        evil = c.get("/authorize", params={"response_type": "code", "client_id": "someone",
                                           "redirect_uri": "https://evil.example/cb", "code_challenge": challenge,
                                           "code_challenge_method": "S256"})
        assert evil.status_code == 400


def test_spec_tool_calls_are_labelled_as_the_mcp_server_with_the_tool(monkeypatch):
    """So the key owner sees them under Settings, Assistants and in a plan's activity, not as anonymous API use."""
    monkeypatch.setenv("INTELLIGN_API_KEY", KEY)
    c = srv._client(None, "create_problem")
    assert c._http.headers["X-Intellign-Channel"] == "mcp" and c._http.headers["X-Intellign-Tool"] == "create_problem"
    c = srv._client(None)
    assert "X-Intellign-Tool" not in c._http.headers
