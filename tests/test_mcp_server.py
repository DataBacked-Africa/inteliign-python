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
