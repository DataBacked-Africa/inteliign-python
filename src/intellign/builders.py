"""Fluent ProblemSpec builder. Terminal .build() validates via pydantic."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import ValidationError

from intellign.errors import InvalidSpecError
from intellign.spec import (
    DataRef, ProblemSpec, SpecConstraint, SpecObjective, SpecSolverParams,
)


class Problem:
    def __init__(self, problem_type: str, name: Optional[str] = None):
        self._problem_type = problem_type
        self._name = name
        self._description: Optional[str] = None
        self._entities: Optional[DataRef] = None
        self._targets: Optional[DataRef] = None
        self._objectives: List[SpecObjective] = []
        self._constraints: List[SpecConstraint] = []
        self._solver: Dict[str, Any] = {}
        self._quality: str = "balanced"

    # ── constructors ──────────────────────────────────────────────
    @classmethod
    def assignment(cls, name: Optional[str] = None) -> "Problem":
        return cls("assignment", name)

    @classmethod
    def scheduling(cls, name: Optional[str] = None) -> "Problem":
        return cls("scheduling", name)

    @classmethod
    def routing(cls, name: Optional[str] = None) -> "Problem":
        return cls("routing", name)

    @classmethod
    def allocation(cls, name: Optional[str] = None) -> "Problem":
        return cls("allocation", name)

    @classmethod
    def matching(cls, name: Optional[str] = None) -> "Problem":
        return cls("matching", name)

    # ── Compound problems ────────────────────────────────────────────────
    # A request naming two concerns — "schedule AND route these tractors".
    # The spec accepts these values, but without a constructor a caller
    # following the documented `Problem.routing()` pattern had no way to reach
    # them short of `Problem("scheduling_and_routing")`, which appears nowhere
    # in the docs. Each maps to a solver that answers both halves rather than
    # the dominant verb.

    @classmethod
    def assignment_and_routing(cls, name: Optional[str] = None) -> "Problem":
        """Assign resources to targets AND sequence each one's stops."""
        return cls("assignment_and_routing", name)

    @classmethod
    def scheduling_and_routing(cls, name: Optional[str] = None) -> "Problem":
        """Schedule within time windows AND sequence each route."""
        return cls("scheduling_and_routing", name)

    @classmethod
    def assignment_and_scheduling(cls, name: Optional[str] = None) -> "Problem":
        """Assign resources to targets AND respect time constraints."""
        return cls("assignment_and_scheduling", name)

    # ── data ──────────────────────────────────────────────────────
    def entities(self, rows: Optional[List[Dict[str, Any]]] = None,
                 dataset_id: Optional[str] = None, id_column: str = "id") -> "Problem":
        self._entities = DataRef(rows=rows, dataset_id=dataset_id, id_column=id_column)
        return self

    def targets(self, rows: Optional[List[Dict[str, Any]]] = None,
                dataset_id: Optional[str] = None, id_column: str = "id") -> "Problem":
        self._targets = DataRef(rows=rows, dataset_id=dataset_id, id_column=id_column)
        return self

    # ── objectives / constraints ─────────────────────────────────
    def _objective(self, metric: str, weight: float, direction: str,
                   entity_column: Optional[str], target_column: Optional[str]) -> "Problem":
        self._objectives.append(SpecObjective(
            metric=metric, weight=weight, direction=direction,
            entity_column=entity_column, target_column=target_column))
        return self

    def maximize(self, metric: str, weight: float,
                 entity_column: Optional[str] = None,
                 target_column: Optional[str] = None) -> "Problem":
        return self._objective(metric, weight, "maximize", entity_column, target_column)

    def minimize(self, metric: str, weight: float,
                 entity_column: Optional[str] = None,
                 target_column: Optional[str] = None) -> "Problem":
        return self._objective(metric, weight, "minimize", entity_column, target_column)

    def require(self, expression: str, hard: bool = True) -> "Problem":
        self._constraints.append(SpecConstraint(expression=expression, hard=hard))
        return self

    # ── tuning ────────────────────────────────────────────────────
    def quality(self, mode: str) -> "Problem":
        self._quality = mode
        return self

    def time_budget(self, seconds: int) -> "Problem":
        self._solver["time_budget_seconds"] = seconds
        return self

    def generations(self, n: int) -> "Problem":
        self._solver["generations"] = n
        return self

    def population(self, n: int) -> "Problem":
        self._solver["population_size"] = n
        return self

    def solver(self, name: str) -> "Problem":
        self._solver["solver_preference"] = name
        return self

    def describe(self, text: str) -> "Problem":
        self._description = text
        return self

    # ── terminal ──────────────────────────────────────────────────
    def build(self) -> ProblemSpec:
        missing = []
        if self._entities is None:
            missing.append("entities (call .entities(rows=... or dataset_id=...))")
        if self._targets is None:
            missing.append("targets (call .targets(rows=... or dataset_id=...))")
        if not self._objectives:
            missing.append("at least one objective (call .maximize(...)/.minimize(...))")
        if missing:
            raise InvalidSpecError("Problem is incomplete: " + "; ".join(missing))
        try:
            return ProblemSpec(
                problem_type=self._problem_type,
                name=self._name,
                description=self._description,
                entities=self._entities,
                targets=self._targets,
                objectives=self._objectives,
                constraints=self._constraints,
                solver_params=SpecSolverParams(**self._solver),
                quality_mode=self._quality,
            )
        except ValidationError as exc:
            raise InvalidSpecError(f"Invalid problem spec: {exc}") from exc
