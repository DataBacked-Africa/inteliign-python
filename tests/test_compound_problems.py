"""A caller must be able to BUILD a compound problem, not just describe one.

The spec accepts `scheduling_and_routing`, but every documented entry point was
a single-verb constructor — `Problem.routing()`, `Problem.scheduling()`. A user
following the documented pattern had no way to reach a compound short of
`Problem("scheduling_and_routing")`, which appears in no example.
"""
import typing

import pytest

from intellign.builders import Problem
from intellign.spec import ProblemSpec

COMPOUND = ["assignment_and_routing", "scheduling_and_routing",
            "assignment_and_scheduling"]


@pytest.mark.parametrize("name", COMPOUND)
def test_there_is_a_constructor_for_every_compound_the_spec_accepts(name):
    assert hasattr(Problem, name), f"no Problem.{name}() constructor"
    built = getattr(Problem, name)("demo")
    assert built._problem_type == name


@pytest.mark.parametrize("name", COMPOUND)
def test_the_spec_accepts_what_the_builder_produces(name):
    # A constructor for a value the spec rejects would fail only at send time.
    allowed = set(typing.get_args(ProblemSpec.model_fields["problem_type"].annotation))
    assert name in allowed


def test_the_single_verb_constructors_still_work():
    for name in ("assignment", "scheduling", "routing", "allocation", "matching"):
        assert getattr(Problem, name)()._problem_type == name


def test_every_spec_value_has_a_constructor():
    """No value should be reachable only by passing a raw string."""
    allowed = typing.get_args(ProblemSpec.model_fields["problem_type"].annotation)
    missing = [v for v in allowed if not hasattr(Problem, v)]
    assert not missing, f"no constructor for: {missing}"
