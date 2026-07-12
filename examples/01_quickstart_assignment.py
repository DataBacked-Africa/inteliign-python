"""Quickstart: build an assignment problem inline, solve it, print the roster.

Covers: fluent builder, objectives, hard constraints, submit + wait.
Run: INTELLIGN_API_KEY=ik_... python examples/01_quickstart_assignment.py
"""
from _common import get_config

from intellign import Client, Problem

nurses = [
    {"id": "n1", "name": "Ada",  "skills": "triage,general"},
    {"id": "n2", "name": "Bola", "skills": "surgery,general"},
    {"id": "n3", "name": "Chi",  "skills": "cardio,triage"},
    {"id": "n4", "name": "Dayo", "skills": "triage,general"},
]
clinics = [
    {"id": "c1", "name": "City Clinic",  "required_skills": "triage",  "capacity": 2},
    {"id": "c2", "name": "Heart Center", "required_skills": "cardio",  "capacity": 1},
    {"id": "c3", "name": "Surgery Ward", "required_skills": "surgery", "capacity": 1},
]


def main() -> None:
    api_key, base_url = get_config()

    problem = (
        Problem.assignment(name="Nurse assignment quickstart")
        .entities(rows=nurses)
        .targets(rows=clinics)
        .maximize("skill_match", weight=70,
                  entity_column="skills", target_column="required_skills")
        .maximize("workload_balance", weight=30, target_column="capacity")
        .require("entity.skills superset_of target.required_skills")
        .quality("fast")
    )

    with Client(api_key=api_key, base_url=base_url) as client:
        job = client.submit(problem)
        print(f"job {job.id} submitted, waiting...")
        result = job.wait(timeout=120)

    print(f"\nbest fitness: {result.best_fitness}")
    for a in result.assignments:
        print(f"  {a['resource_id']} -> {a['target_id']}  (score {a.get('score')})")


if __name__ == "__main__":
    main()
