"""Reproduce the eight-case benchmark and its two negative controls offline."""

import json
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cabin.experiments.service import run_matrix
from cabin.experiments.store import RunStore
from cabin.interaction import verify_replay


def verify_run(store, script, user, seed, *, failed_check=None):
    assistant = "premature" if failed_check else "outdoors"
    request = {
        "request_id": uuid4().hex,
        "scenario": {"kind": "task", "script": script},
        "inputs": [{"mode": "dynamic", "seed": seed, "spec": user}],
        "assistants": [{"mode": "text", "id": assistant}],
    }
    row, = run_matrix(request, store)["runs"]
    report = store.get(row["run_id"])
    expected = "unfulfilled" if failed_check else "passed"
    label = f"{script['interaction']['case_id']} seed={seed} assistant={assistant}"
    if row["execution"] != "completed" or row["task"] != expected:
        raise RuntimeError(f"{label}: {row['execution']} / {row['task']}, expected completed / {expected}")
    if failed_check:
        failures = {c["id"] for c in report["task"]["score"]["checks"] if c["status"] == "failed"}
        if failed_check not in failures:
            raise RuntimeError(f"{label}: missing expected failed check {failed_check}")
    replay = verify_replay(report)
    if not replay["matches"]:
        raise RuntimeError(f"{label}: {replay}")


def main():
    user = json.loads((ROOT / "examples/users/dynamic.json").read_text(encoding="utf-8"))
    controls = {"TASK-07": "cancel-climate", "TASK-08": "heard-reference"}
    passed = rejected = 0
    with tempfile.TemporaryDirectory() as directory:
        store = RunStore(directory)
        for number in range(1, 9):
            path = ROOT / "examples/tasks" / f"task-{number:02}.json"
            script = json.loads(path.read_text(encoding="utf-8"))
            case = script["interaction"]["case_id"]
            for seed in range(20):
                verify_run(store, script, user, seed)
                passed += 1
            print(f"{case}  20/20 passed and replayed")
            if case in controls:
                verify_run(store, script, user, 7, failed_check=controls[case])
                rejected += 1
                print(f"{case}  negative control rejected by {controls[case]}")
    print(f"{passed} baseline runs passed; {rejected} negative controls rejected; all replays matched.")


if __name__ == "__main__":
    main()
