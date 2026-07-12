import httpx
import pytest
import respx

from intellign.client import Client
from intellign.errors import ExportError, SolveFailedError
from intellign.job import Job
from intellign.result import Result

BASE = "http://testserver"
API = f"{BASE}/api/public/v1"

RESULT_BODY = {
    "job_id": "j1", "status": "completed",
    "result": {"assignments": [{"resource_id": "r1", "target_id": "t1", "score": 0.9}],
               "metrics": {"coverage": 1.0}, "best_fitness": 0.9},
}


@respx.mock
def test_wait_polls_until_completed():
    respx.get(f"{API}/jobs/j1").mock(side_effect=[
        httpx.Response(200, json={"job_id": "j1", "status": "PROCESSING", "progress": None}),
        httpx.Response(200, json={"job_id": "j1", "status": "completed", "progress": None}),
    ])
    respx.get(f"{API}/jobs/j1/result").mock(return_value=httpx.Response(200, json=RESULT_BODY))

    with Client(api_key="k", base_url=BASE) as client:
        result = Job(client, "j1").wait(timeout=10, poll_interval=0)
    assert result.assignments[0]["target_id"] == "t1"
    assert result.best_fitness == 0.9


@respx.mock
def test_failed_job_raises():
    respx.get(f"{API}/jobs/j1").mock(
        return_value=httpx.Response(200, json={"job_id": "j1", "status": "failed",
                                               "progress": None}))
    respx.get(f"{API}/jobs/j1/result").mock(
        return_value=httpx.Response(200, json={"job_id": "j1", "status": "failed",
                                               "error": "solver exploded"}))
    with Client(api_key="k", base_url=BASE) as client:
        with pytest.raises(SolveFailedError, match="solver exploded"):
            Job(client, "j1").wait(timeout=5, poll_interval=0)


def test_result_to_dataframe():
    result = Result(RESULT_BODY["result"])
    df = result.to_dataframe()
    assert list(df["resource_id"]) == ["r1"]


def test_export_ical_requires_times(tmp_path):
    result = Result(RESULT_BODY["result"])
    with pytest.raises(ExportError):
        result.export_ical(tmp_path / "x.ics")


def test_export_ical_with_times(tmp_path):
    raw = {"assignments": [{
        "resource_id": "r1", "target_id": "t1",
        "start": "2026-07-13T08:00:00", "end": "2026-07-13T16:00:00",
    }], "metrics": {}}
    out = tmp_path / "roster.ics"
    Result(raw).export_ical(out)
    content = out.read_bytes()
    assert b"BEGIN:VCALENDAR" in content and b"r1" in content
