"""Acceptance through public tool dispatch and both user-facing CLI views."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cabin.engine import Engine
from cabin.navigation_demo import run_demo


ROOT = Path(__file__).resolve().parents[1]


def cli(*args):
    return subprocess.run([sys.executable, "-B", "-m", *args], cwd=ROOT, capture_output=True,
                          text=True, check=True, timeout=10).stdout


class NavigationDemoTests(unittest.TestCase):
    def test_refusals_and_map_queries_do_not_start_or_override_navigation(self):
        engine, transcript = run_demo("grouped")
        rows = {row["id"]: row for row in transcript if "id" in row}
        self.assertEqual(rows["location"]["result"]["source"], "fixture")
        self.assertEqual([p["id"] for p in rows["nearby"]["result"]["matches"]], ["garden_charger"])
        self.assertEqual([p["id"] for p in rows["along"]["result"]["matches"]], ["willow_charger"])
        self.assertEqual([p["address"] for p in rows["address"]["result"]["matches"]], ["临江西路36号"])
        self.assertEqual(rows["manual-conflict"]["result"]["code"], "stale_plan")
        self.assertEqual(rows["after-manual"]["result"]["destination"], "south_station")
        self.assertEqual(rows["north-active"]["result"]["preference"], "shortest")
        self.assertEqual(rows["refresh-conflict"]["result"]["code"], "stale_candidates")
        self.assertEqual(rows["still-idle"]["result"]["status"], "idle")
        self.assertIsNone(rows["still-idle"]["result"]["destination"])
        self.assertEqual(rows["final-status"]["result"]["preference"], "avoid_tolls")
        commits = [row["data"]["id"] for row in engine.events if row["kind"] == "tool.commit"]
        self.assertEqual(commits, ["cancel-manual", "confirmed-north", "confirmed-c"])
        self.assertEqual(engine.inspect(), Engine.replay(engine.events).inspect())

    def test_selection_targets_the_actual_displayed_pair_and_never_an_ordinal(self):
        engine, transcript = run_demo("flat")
        displayed = {row["id"]: row["result"] for row in transcript if "id" in row}
        requests = {row["data"]["id"]: row["data"] for row in engine.events if row["kind"] == "tool.request"}
        for plan, selection in [("initial-plan", "manual-conflict"), ("new-north-plan", "confirmed-north"),
                                ("ab-plan", "refresh-conflict"), ("ac-plan", "confirmed-c")]:
            old = displayed[plan]
            option = old["alternatives"][1]
            with self.subTest(plan=plan):
                self.assertEqual(2, option["ordinal"])
                self.assertEqual(requests[selection]["args"], {"plan_id": old["plan_id"], "option_id": option["option_id"]})
        ab, ac = displayed["ab-plan"], displayed["ac-plan"]
        self.assertEqual(ab["route_revision"], ac["route_revision"])
        self.assertNotEqual(ab["candidate_generation"], ac["candidate_generation"])
        self.assertEqual("shortest", ab["alternatives"][1]["preference"])
        self.assertEqual("avoid_tolls", ac["alternatives"][1]["preference"])
        self.assertNotEqual(ab["alternatives"][1]["option_id"], ac["alternatives"][1]["option_id"])
        self.assertEqual(ab["alternatives"][0]["route_id"], ac["alternatives"][0]["route_id"])
        self.assertNotEqual(ab["alternatives"][1]["route_id"], ac["alternatives"][1]["route_id"])
        self.assertNotEqual(ab["plan_id"], ac["plan_id"])

    def test_cli_grouped_and_flat_produce_identical_replayable_jsonl(self):
        with tempfile.TemporaryDirectory() as directory:
            logs = []
            for view in ("grouped", "flat"):
                path = Path(directory) / (view + ".jsonl")
                output = cli("cabin.navigation_demo", "--view", view, "--log", str(path))
                self.assertIn("stale_plan", output)
                self.assertIn("stale_candidates", output)
                self.assertIn("走第二条。", output)
                self.assertIn("避开收费路的，确认", output)
                self.assertIn("重放验证通过", cli("cabin", "replay", str(path)))
                logs.append(path.read_bytes())
            self.assertEqual(logs[0], logs[1])
            events = [json.loads(line) for line in logs[0].splitlines()]
            intents = [r["data"]["text"] for r in events if r["kind"] == "user.utterance"]
            self.assertIn("走第二条。", intents)
            self.assertIn("确认结束去南站的导航。", intents)


if __name__ == "__main__":
    unittest.main()
