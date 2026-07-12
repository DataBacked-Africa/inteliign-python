import pytest
from pydantic import ValidationError

from intellign.spec import DataRef, ProblemSpec, SpecConstraint, SpecObjective


def test_minimal_spec():
    spec = ProblemSpec(
        problem_type="assignment",
        entities=DataRef(rows=[{"id": "r1", "skills": "a"}]),
        targets=DataRef(rows=[{"id": "t1", "required_skills": "a"}]),
        objectives=[SpecObjective(metric="skill_match", weight=60,
                                  entity_column="skills", target_column="required_skills")],
    )
    assert spec.spec_version == "1"
    assert spec.quality_mode == "balanced"
    assert spec.solver_params.time_budget_seconds == 60


def test_dataref_exactly_one_source():
    with pytest.raises(ValidationError):
        DataRef()
    with pytest.raises(ValidationError):
        DataRef(rows=[{"id": "1"}], dataset_id="ds_x")


def test_inline_row_cap():
    with pytest.raises(ValidationError):
        DataRef(rows=[{"id": str(i)} for i in range(2001)])


def test_round_trips_server_shape():
    payload = {
        "spec_version": "1", "problem_type": "assignment",
        "entities": {"rows": [{"id": "r1"}], "id_column": "id"},
        "targets": {"dataset_id": "ds_abc", "id_column": "id"},
        "objectives": [{"metric": "cost", "weight": 30, "direction": "minimize",
                        "entity_column": "cost"}],
        "constraints": [{"expression": "entity.hours <= 40", "hard": False}],
        "solver_params": {"time_budget_seconds": 120, "generations": 100},
        "quality_mode": "fast",
    }
    spec = ProblemSpec.model_validate(payload)
    assert spec.model_dump(mode="json")["constraints"][0]["hard"] is False
