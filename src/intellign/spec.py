"""
ProblemSpec — client-side mirror of the Intellign public problem format
(spec_version 1). Field-for-field identical to the server's
src/schema/spec.py; contract tests verify drift against a live server.
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

MAX_INLINE_ROWS = 2000

MetricName = Literal[
    "skill_match",       # entity skill set covers target requirements (set_coverage)
    "distance",          # geographic proximity (spatial_proximity)
    "workload_balance",  # even assignment counts vs target capacity (numeric_threshold)
    "attribute_match",   # exact categorical match (categorical_match)
    "cost",              # minimize a numeric entity column (custom_logic)
    "preference_match",  # scheduling preference alignment (preference_match)
]


class DataRef(BaseModel):
    """Inline rows (small problems) or a reference to an uploaded dataset."""
    rows: Optional[List[Dict[str, Any]]] = Field(None, max_length=MAX_INLINE_ROWS)
    dataset_id: Optional[str] = None
    id_column: str = "id"

    @model_validator(mode="after")
    def _exactly_one_source(self) -> "DataRef":
        if bool(self.rows) == bool(self.dataset_id):
            raise ValueError("Provide exactly one of 'rows' or 'dataset_id'.")
        return self


class SpecObjective(BaseModel):
    metric: MetricName
    weight: float = Field(..., gt=0, le=100)
    direction: Literal["maximize", "minimize"] = "maximize"
    entity_column: Optional[str] = None
    target_column: Optional[str] = None


class SpecConstraint(BaseModel):
    expression: str = Field(..., min_length=1)
    hard: bool = True


class SpecSolverParams(BaseModel):
    time_budget_seconds: int = Field(60, ge=1, le=600)
    solver_preference: Optional[str] = None
    generations: Optional[int] = Field(None, ge=1, le=500)
    population_size: Optional[int] = Field(None, ge=10, le=1000)


class ProblemSpec(BaseModel):
    spec_version: Literal["1"] = "1"
    # Mirrors the API's `ProblemSpec`. The compound values describe a request
    # naming two concerns — "schedule AND route" — which the API accepts and
    # routes to a solver that answers both halves. Without them here the SDK
    # rejected a valid spec before it ever reached the server.
    problem_type: Literal[
        "assignment", "scheduling", "routing", "allocation", "matching",
        "assignment_and_routing", "scheduling_and_routing",
        "assignment_and_scheduling",
    ]
    name: Optional[str] = None
    description: Optional[str] = None

    entities: DataRef
    targets: DataRef

    objectives: List[SpecObjective] = Field(..., min_length=1)
    constraints: List[SpecConstraint] = Field(default_factory=list)

    solver_params: SpecSolverParams = Field(default_factory=SpecSolverParams)
    quality_mode: Literal["fast", "balanced", "best"] = "balanced"
