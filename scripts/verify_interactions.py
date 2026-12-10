"""Reproduce the eight-case benchmark and its two negative controls offline."""

from copy import deepcopy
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


def verify_run(store, script, user, seed, *, failed_check=None, review=False):
    assistant = "premature" if failed_check else "outdoors"
    request = {
        "request_id": uuid4().hex,
        "scenario": {"kind": "task", "script": script},
        "inputs": [{"mode": "dynamic", "seed": seed, "spec": user}],
        "assistants": [{"mode": "text", "id": assistant}],
    }
    row, = run_matrix(request, store)["runs"]
    report = store.get(row["run_id"])
    expected = "review" if review else "unfulfilled" if failed_check else "passed"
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
    return report


def timing_probes(store, script, user, step, expectations):
    for delay, expected in expectations:
        variant = deepcopy(script)
        when = next(g["when"] for g in variant["interaction"]["intents"] if g["id"] == step)
        when["reaction_ms"] = delay
        report = verify_run(store, variant, user, 7, review=expected == "missed")
        rows = report["timeline"]
        if step == "cancel-nav":
            observed = "cancelled" if any(e["kind"] == "task.cancelled" for e in rows) else "missed"
            if expected == "missed" and not any(e["kind"] == "interaction.finished" and step in e["data"]["unmet_steps"] for e in rows):
                raise RuntimeError("missed cancellation did not leave an unmet input")
        else:
            stop, = [e for e in rows if e["kind"] == "speech.interrupted"]
            observed = stop["data"]["cursor"]["consumed_samples"]
        if observed != expected:
            raise RuntimeError(f"{step} +{delay} ms: observed {observed}, expected {expected}")
        print(f"  {step} +{delay} ms: {observed}")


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
            paths = set()
            for seed in range(20):
                report = verify_run(store, script, user, seed)
                paths.add(tuple((e["data"]["step_id"], e["data"]["option_index"], e["data"]["virtual_ms"])
                                for e in report["timeline"] if e["kind"] == "user.utterance"))
                passed += 1
            print(f"{case}  20/20 passed and replayed, {len(paths)} distinct timed input path(s)")
            if case in controls:
                verify_run(store, script, user, 7, failed_check=controls[case])
                rejected += 1
                print(f"{case}  negative control rejected by {controls[case]}")
            if case == "TASK-07":
                timing_probes(store, script, user, "cancel-nav", [(1, "cancelled"), (63, "cancelled"), (65, "missed")])
            if case == "TASK-08":
                timing_probes(store, script, user, "this-film", [(1, 320), (10, 320), (11, 480), (19, 480)])
    print(f"{passed} baseline runs passed; {rejected} negative controls rejected; all replays matched.")


if __name__ == "__main__":
    main()
