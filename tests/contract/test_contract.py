"""Contract tests vs a LIVE server. Skipped unless env vars are set:
  INTELLIGN_CONTRACT_BASE_URL   e.g. http://localhost:8000
  INTELLIGN_CONTRACT_API_KEY    a real ik_live_/ik_test_ key (enables e2e)
"""
import os
import typing

import httpx
import pytest

from intellign import Problem
from intellign.client import Client
from intellign.spec import MetricName, ProblemSpec

BASE = os.environ.get("INTELLIGN_CONTRACT_BASE_URL")
KEY = os.environ.get("INTELLIGN_CONTRACT_API_KEY")

pytestmark = [
    pytest.mark.contract,
    pytest.mark.skipif(not BASE, reason="INTELLIGN_CONTRACT_BASE_URL not set"),
]


def test_openapi_has_public_paths():
    paths = httpx.get(f"{BASE}/openapi.json", timeout=30).json()["paths"]
    for p in ["/api/public/v1/problems", "/api/public/v1/jobs/{job_id}",
              "/api/public/v1/solve", "/api/public/v1/templates",
              "/api/public/v1/capabilities", "/api/public/v1/datasets",
              "/api/public/v1/webhooks", "/api/public/v1/sessions"]:
        assert p in paths, f"missing {p}"


@pytest.mark.skipif(not KEY, reason="INTELLIGN_CONTRACT_API_KEY not set")
def test_capabilities_metrics_match_sdk():
    with Client(api_key=KEY, base_url=BASE) as client:
        caps = client.capabilities()
    server_metrics = {o["metric"] for o in caps["objectives"]}
    sdk_metrics = set(typing.get_args(MetricName))
    assert server_metrics == sdk_metrics
    assert caps["limits"]["max_inline_rows"] == 2000


@pytest.mark.skipif(not KEY, reason="INTELLIGN_CONTRACT_API_KEY not set")
def test_live_solve_end_to_end():
    problem = (
        Problem.assignment(name="sdk-e2e")
        .entities(rows=[{"id": "r1", "skills": "triage"}, {"id": "r2", "skills": "surgery"}])
        .targets(rows=[{"id": "t1", "required_skills": "triage"},
                       {"id": "t2", "required_skills": "surgery"}])
        .maximize("skill_match", weight=70,
                  entity_column="skills", target_column="required_skills")
        .quality("fast")
    )
    with Client(api_key=KEY, base_url=BASE) as client:
        result = client.submit(problem).wait(timeout=120)
    pairs = {(a["resource_id"], a["target_id"]) for a in result.assignments}
    assert ("r1", "t1") in pairs and ("r2", "t2") in pairs


@pytest.mark.skipif(not KEY, reason="INTELLIGN_CONTRACT_API_KEY not set")
def test_live_template_roundtrip():
    with Client(api_key=KEY, base_url=BASE) as client:
        t = client.template("nurse_clinic_assignment")
        spec = ProblemSpec.model_validate(t["spec"])  # server template parses client-side
    assert spec.objectives
