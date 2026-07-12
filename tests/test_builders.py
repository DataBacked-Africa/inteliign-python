import pytest

from intellign.builders import Problem
from intellign.errors import InvalidSpecError


def test_fluent_build():
    spec = (
        Problem.assignment(name="Nurses")
        .entities(rows=[{"id": "r1", "skills": "a"}])
        .targets(rows=[{"id": "t1", "required_skills": "a"}])
        .maximize("skill_match", weight=60, entity_column="skills",
                  target_column="required_skills")
        .minimize("cost", weight=30, entity_column="hourly_cost")
        .require("entity.skills superset_of target.required_skills")
        .quality("fast")
        .time_budget(120)
        .generations(100)
        .build()
    )
    assert spec.problem_type == "assignment"
    assert spec.objectives[0].direction == "maximize"
    assert spec.objectives[1].direction == "minimize"
    assert spec.constraints[0].hard is True
    assert spec.quality_mode == "fast"
    assert spec.solver_params.time_budget_seconds == 120
    assert spec.solver_params.generations == 100


def test_dataset_ref_entities():
    spec = (
        Problem.assignment()
        .entities(dataset_id="ds_abc")
        .targets(rows=[{"id": "t1"}])
        .maximize("attribute_match", weight=50)
        .build()
    )
    assert spec.entities.dataset_id == "ds_abc"


def test_build_reports_missing_pieces():
    with pytest.raises(InvalidSpecError) as exc:
        Problem.assignment().build()
    msg = str(exc.value)
    assert "entities" in msg and "targets" in msg and "objective" in msg
