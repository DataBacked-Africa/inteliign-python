import httpx
import pytest
import respx

from intellign import Problem
from intellign.client import AsyncClient, Client

BASE = "http://testserver"
API = f"{BASE}/api/public/v1"


def _spec_builder():
    return (Problem.assignment()
            .entities(rows=[{"id": "r1", "skills": "a"}])
            .targets(rows=[{"id": "t1", "required_skills": "a"}])
            .maximize("skill_match", weight=60,
                      entity_column="skills", target_column="required_skills"))


@respx.mock
def test_sync_create_and_solve_problem():
    create = respx.post(f"{API}/problems").mock(
        return_value=httpx.Response(201, json={"problem_id": "p1", "status": "draft",
                                               "goals_compiled": 1}))
    respx.post(f"{API}/problems/p1/solve").mock(
        return_value=httpx.Response(202, json={"job_id": "j1"}))

    with Client(api_key="ik_live_x", base_url=BASE) as client:
        job = client.submit(_spec_builder())

    assert job.id == "j1"
    sent = create.calls[0].request
    assert sent.headers["authorization"] == "Bearer ik_live_x"
    assert b'"skill_match"' in sent.content


@respx.mock
def test_sync_retries_on_503_then_succeeds():
    route = respx.get(f"{API}/capabilities").mock(side_effect=[
        httpx.Response(503, json={"error": {"code": "internal_error", "message": "x",
                                            "request_id": "r"}}),
        httpx.Response(200, json={"spec_version": "1"}),
    ])
    with Client(api_key="k", base_url=BASE, retries=2) as client:
        caps = client.capabilities()
    assert caps["spec_version"] == "1"
    assert route.call_count == 2


@respx.mock
def test_sync_error_maps():
    respx.get(f"{API}/problems/nope").mock(
        return_value=httpx.Response(404, json={"error": {
            "code": "problem_not_found", "message": "no", "request_id": "r"}}))
    from intellign.errors import NotFoundError
    with Client(api_key="k", base_url=BASE) as client:
        with pytest.raises(NotFoundError):
            client.get_problem("nope")


@respx.mock
def test_sync_idempotency_header():
    route = respx.post(f"{API}/problems").mock(
        return_value=httpx.Response(201, json={"problem_id": "p1", "status": "draft",
                                               "goals_compiled": 1}))
    with Client(api_key="k", base_url=BASE) as client:
        client.create_problem(_spec_builder(), idempotency_key="idem-1")
    assert route.calls[0].request.headers["idempotency-key"] == "idem-1"


@respx.mock
async def test_async_solve_nl():
    respx.post(f"{API}/solve").mock(
        return_value=httpx.Response(202, json={"job_id": "j2", "compiled_goals": []}))
    async with AsyncClient(api_key="k", base_url=BASE) as client:
        job = await client.solve_nl("assign nurses", "ds_a", "ds_b")
    assert job.id == "j2"


@respx.mock
async def test_async_export_session():
    spec_dict = {
        "problem_type": "assignment",
        "entities": {"rows": [{"id": "r1"}]},
        "targets": {"rows": [{"id": "t1"}]},
        "objectives": [{"metric": "attribute_match", "weight": 50}],
    }
    respx.get(f"{API}/sessions/s1/export").mock(
        return_value=httpx.Response(200, json={"spec": spec_dict, "warnings": ["w"]}))
    async with AsyncClient(api_key="k", base_url=BASE) as client:
        spec, warnings = await client.export_session("s1")
    assert spec.problem_type == "assignment"
    assert warnings == ["w"]
