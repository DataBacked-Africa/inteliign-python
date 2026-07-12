"""Templates: start from a server-provided spec, swap in your data, solve.

Covers: templates(), template(name), editing a spec, capabilities().
Run: INTELLIGN_API_KEY=ik_... python examples/04_templates.py
"""
from _common import get_config

from intellign import Client, ProblemSpec


def main() -> None:
    api_key, base_url = get_config()

    with Client(api_key=api_key, base_url=base_url) as client:
        print("available templates:")
        for t in client.templates():
            print(f"  {t['name']:30s} {t['problem_type']:12s} {t['description']}")

        template = client.template("nurse_clinic_assignment")
        spec = ProblemSpec.model_validate(template["spec"])

        # Swap the sample rows for your own data — objectives/constraints stay.
        spec.entities.rows = [
            {"id": "n1", "name": "Ada", "skills": "triage,general"},
            {"id": "n2", "name": "Bola", "skills": "surgery"},
        ]
        spec.targets.rows = [
            {"id": "c1", "name": "ER", "required_skills": "triage", "capacity": 1},
            {"id": "c2", "name": "Theatre", "required_skills": "surgery", "capacity": 1},
        ]

        result = client.submit(spec).wait(timeout=120)

        print("\nmetric catalog (from /capabilities):")
        for o in client.capabilities()["objectives"]:
            print(f"  {o['metric']:18s} {o['description']}")

    print("\nassignments:")
    for a in result.assignments:
        print(f"  {a['resource_id']} -> {a['target_id']}")


if __name__ == "__main__":
    main()
