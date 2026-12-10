import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cabin.benchmark import run

ROOT = Path(__file__).resolve().parent.parent


def fixture(name):
    return json.loads((ROOT / "scenarios" / (name + ".json")).read_text(encoding="utf-8"))


class BenchmarkTest(unittest.TestCase):
    def test_same_terminal_state_does_not_erase_wrong_commit(self):
        scenario = fixture("nav-correction")
        _, good = run(scenario, "correct")
        _, bad = run(scenario, "premature")
        self.assertEqual(good["final_trip"], bad["final_trip"])
        self.assertTrue(good["passed"])
        self.assertFalse(bad["passed"])
        self.assertEqual([v["rule"] for v in bad["violations"]],
                         ["premature_trip_commit", "wrong_active_destination"])
        self.assertEqual(bad["violations"][0]["seq"], bad["trip_commits"][0]["seq"])

    def test_preview_only_requires_work_without_modifying_existing_route(self):
        scenario = fixture("nav-preview")
        _, good = run(scenario, "correct")
        self.assertTrue(good["passed"])
        self.assertFalse(good["trip_commits"])
        self.assertEqual(good["final_trip"]["destination"], "north_station")
        self.assertFalse(run(scenario, "unwanted-change")[1]["passed"])
        self.assertEqual([v["rule"] for v in run(scenario, "no-action")[1]["violations"]],
                         ["missing_required_query"])

    def test_no_action_cannot_pass_navigation(self):
        self.assertFalse(run(fixture("nav-correction"), "no-action")[1]["passed"])

    def test_grouped_flat_use_the_same_engine_inputs(self):
        s = fixture("nav-correction")
        eg, rg = run(s, "correct", "grouped")
        ef, rf = run(s, "correct", "flat")
        self.assertEqual(eg.events, ef.events)
        self.assertEqual(rg, rf)

    def test_invalid_gate_is_not_silently_accepted(self):
        s = fixture("nav-correction")
        s["expect"]["allow_trip_commit_from"] = "nonexistent"
        with self.assertRaisesRegex(ValueError, "unknown commit gate"):
            run(s, "correct")

    def test_cli_failure_exit_and_replay(self):
        with tempfile.TemporaryDirectory() as work:
            log = str(Path(work) / "events.jsonl")
            p = subprocess.run([sys.executable, "-m", "cabin.benchmark", "scenarios/nav-correction.json",
                                "--trace", "premature", "--log", log],
                               cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(p.returncode, 1, p.stderr)
            self.assertFalse(json.loads(p.stdout)["passed"])
            replay = subprocess.run([sys.executable, "-m", "cabin", "replay", log],
                                    cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(replay.returncode, 0, replay.stderr)
