"""Natural-language one-shot: describe the problem in English, get a solution.

The server compiles your description into structured goals (echoed back so
you can inspect / correct and resubmit as a structured spec).

Covers: upload_dataset, solve_nl, compiled-goal inspection.
Run: INTELLIGN_API_KEY=ik_... python examples/03_natural_language_solve.py
"""
import csv
import tempfile
from pathlib import Path

from _common import get_config

from intellign import Client

DRIVERS = [
    {"id": "v1", "name": "Van A", "zone_pref": "north", "capacity": 20},
    {"id": "v2", "name": "Van B", "zone_pref": "south", "capacity": 15},
]
ZONES = [
    {"id": "z1", "name": "North Zone", "zone": "north", "demand": 12},
    {"id": "z2", "name": "South Zone", "zone": "south", "demand": 10},
]


def _csv(rows: list[dict], path: Path) -> Path:
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return path


def main() -> None:
    api_key, base_url = get_config()
    tmp = Path(tempfile.mkdtemp())

    with Client(api_key=api_key, base_url=base_url) as client:
        ds_a = client.upload_dataset(_csv(DRIVERS, tmp / "drivers.csv"))["dataset_id"]
        ds_b = client.upload_dataset(_csv(ZONES, tmp / "zones.csv"))["dataset_id"]

        job = client.solve_nl(
            "Assign delivery vans to zones. Match each van's preferred zone, "
            "and don't exceed van capacity versus zone demand.",
            entities_dataset_id=ds_a,
            targets_dataset_id=ds_b,
            quality_mode="fast",
        )
        print(f"job {job.id} — waiting...")
        result = job.wait(timeout=120)

    for a in result.assignments:
        print(f"  {a['resource_id']} -> {a['target_id']}")


if __name__ == "__main__":
    main()
