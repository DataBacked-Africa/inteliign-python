from types import SimpleNamespace

import httpx
import pytest
import respx

import intellign.mcp.server as srv

BASE = "https://api.test"
PLAN = {"id": "p1", "name": "Ward roster", "ready_to_run": False, "missing": ["data"], "current_run_id": None,
        "spec": {"resources": {"name": "nurses"}, "targets": {"name": "wards"},
                 "rules": [{"id": "r1", "text": "No one works two nights in a row"}]}}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("INTELLIGN_BASE_URL", BASE)
    monkeypatch.setenv("INTELLIGN_API_KEY", "ik_test_123")


def ctx(name="claude-ai", version="0.1.0"):
    info = SimpleNamespace(name=name, version=version)
    return SimpleNamespace(session=SimpleNamespace(client_params=SimpleNamespace(clientInfo=info)),
                           request_context=SimpleNamespace())  # no HTTP request: the env key is used


@respx.mock
async def test_create_sends_the_key_and_labels_the_call_for_the_owners_log():
    made = respx.post(f"{BASE}/v1/plans").mock(return_value=httpx.Response(201, json=PLAN))
    told = respx.post(f"{BASE}/v1/plans/p1/extract").mock(return_value=httpx.Response(200, json={}))
    respx.get(f"{BASE}/v1/plans/p1").mock(return_value=httpx.Response(200, json=PLAN))
    out = await srv.plan_create("Ward roster", "Assign 40 nurses to 10 wards", ctx=ctx())
    sent = made.calls[0].request.headers
    assert sent["Authorization"] == "ApiKey ik_test_123" and sent["X-Intellign-Channel"] == "mcp"
    assert sent["X-Intellign-Client"] == "claude-ai/0.1.0" and sent["X-Intellign-Tool"] == "plan_create"
    assert told.called and out["plan_id"] == "p1" and out["rules"] == ["No one works two nights in a row"]
    assert out["missing"] == ["data"] and out["ready_to_run"] is False


@respx.mock
async def test_solve_waits_for_the_run_and_returns_the_answer(monkeypatch):
    monkeypatch.setattr(srv.PlanGateway, "wait", _instant_wait)
    respx.post(f"{BASE}/v1/plans/p1/runs").mock(return_value=httpx.Response(
        202, json={"id": "run1", "status": "queued", "kind": "preview"}))
    respx.get(f"{BASE}/v1/plans/runs/run1/result").mock(return_value=httpx.Response(200, json={"assignments": []}))
    out = await srv.plan_solve("p1", ctx=ctx())
    assert out == {"run_id": "run1", "status": "succeeded", "kind": "preview", "result": {"assignments": []}}


async def _instant_wait(self, run_id, *, timeout_s, poll_s=2.0):
    return {"id": run_id, "status": "succeeded", "kind": "preview"}


@respx.mock
async def test_the_gateways_error_comes_back_as_words_with_its_request_id():
    respx.post(f"{BASE}/v1/plans/p1/extract").mock(return_value=httpx.Response(
        403, json={"error": {"code": "forbidden", "message": "This call needs an API key with the 'plans' scope."}},
        headers={"X-Request-ID": "req-9"}))
    out = await srv.plan_tell("p1", "yes, go ahead", ctx=ctx())
    assert out["status"] == 403 and "plans" in out["error"] and out["request_id"] == "req-9"


async def test_no_key_anywhere_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("INTELLIGN_API_KEY")
    out = await srv.plan_get("p1", ctx=ctx())
    assert "API key" in out["error"]
