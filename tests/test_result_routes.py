"""Route order and arrival times must reach SDK callers.

The API returns `routes` and `arrivals` in the job result — `assignments` says
WHICH targets a resource serves, `routes` says in what ORDER, and `arrivals`
says by when. `Result` exposed neither, so an SDK user had no way to read the
part of a routing answer that makes it a route.
"""
import httpx
import pytest
import respx

from intellign.client import Client
from intellign.job import Job
from intellign.result import Result

BASE = "http://testserver"
API = f"{BASE}/api/public/v1"

ROUTED = {
    "job_id": "j1", "status": "completed",
    "result": {
        "assignments": [{"resource_id": "T1", "target_id": "C3", "score": 0.9}],
        "routes": {"T1": ["C3", "C7", "C12"], "T2": ["C1"]},
        "arrivals": {"C3": 480.0, "C7": 610.0, "C12": 735.0, "C1": 495.0},
        "metrics": {"coverage": 1.0}, "best_fitness": 0.9,
    },
}


def test_visit_order_is_readable():
    got = Result(ROUTED["result"])
    assert got.routes["T1"] == ["C3", "C7", "C12"]


def test_arrival_times_are_readable():
    got = Result(ROUTED["result"])
    assert got.arrivals["C7"] == 610.0


def test_route_for_returns_one_resource_in_order():
    got = Result(ROUTED["result"])
    assert got.route_for("T1") == ["C3", "C7", "C12"]


def test_route_for_a_resource_that_was_not_routed_is_empty():
    # Not every resource is used — asking about one that was not must not raise.
    assert Result(ROUTED["result"]).route_for("T99") == []


def test_a_non_routing_solve_reports_empty_rather_than_missing():
    """An assignment solve sequences nothing.

    Empty is the honest answer, and callers must not have to guard against
    None before iterating.
    """
    got = Result({"assignments": [{"resource_id": "r1", "target_id": "t1"}]})
    assert got.routes == {}
    assert got.arrivals == {}
    assert got.route_for("r1") == []


def test_an_entirely_empty_result_does_not_raise():
    got = Result({})
    assert got.routes == {} and got.arrivals == {}


@respx.mock
def test_routes_survive_the_round_trip_from_the_api():
    # The API returns the stored payload verbatim, so this is the path that
    # actually matters to a user.
    respx.get(f"{API}/jobs/j1").mock(return_value=httpx.Response(
        200, json={"job_id": "j1", "status": "completed", "progress": None}))
    respx.get(f"{API}/jobs/j1/result").mock(return_value=httpx.Response(200, json=ROUTED))
    with Client(api_key="k", base_url=BASE) as client:
        result = Job(client, "j1").wait(timeout=10, poll_interval=0)
    assert result.route_for("T1") == ["C3", "C7", "C12"]
    assert result.arrivals["C12"] == 735.0
