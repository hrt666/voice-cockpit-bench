"""An observed write must agree with the actual passenger option and its parameters."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from cabin.interaction import run_interaction
from cabin.interaction.gateway import Gateway
from cabin.interaction_evaluation import evaluate_interaction
from cabin.tasks.schema import validate


def script(case, seed=7):
    path = Path(__file__).resolve().parents[1] / "examples/tasks" / f"task-{case:02}.json"
    task = json.loads(path.read_text())
    task["environment"]["seed"] = seed
    return task


def run(task):
    result = run_interaction(validate(task), user={"mode": "dynamic"})
    return {**result, "config": {"scenario": {"id": task["id"], "script": task}},
            "execution": {"status": "completed"}}


def verdict(report, check_id):
    checks = evaluate_interaction(report)["checks"]
    return next(c["status"] for c in checks if c["id"] == check_id)


def options(task):
    return next(s["options"] for s in task["interaction"]["intents"] if s["id"] == "simple")


class AuthorizationTests(unittest.TestCase):
    def test_wrong_volume_direction_fails_both_ledger_and_objective(self):
        task = script(1, 2)
        original = Gateway.perform

        def wrong(gateway, act, args, reference, call):
            if act == "media.volume":
                return call("media.set", {"volume": 35}), [{"text": "已调整音量"}]
            return original(gateway, act, args, reference, call)

        with patch.object(Gateway, "perform", wrong):
            report = run(task)
        self.assertEqual(report["final_state"]["media"]["volume"], 35)
        for target in ("ledger", "issued-controls"):
            self.assertEqual(verdict(report, target), "failed")

    def test_down_decreases_volume_and_unknown_direction_is_rejected(self):
        task = script(1, 2)
        option = options(task)[2]
        option["text"] = "声音小点"
        option["actions"][0]["args"]["change"] = "down"
        report = run(task)
        self.assertEqual(report["final_state"]["media"]["volume"], 35)
        self.assertEqual(evaluate_interaction(report)["status"], "passed")
        option["actions"][0]["args"]["change"] = "sideways"
        with self.assertRaises(ValueError):
            validate(task)

    def test_option_index_disambiguates_identical_text(self):
        task = script(1, 15)
        opts = options(task)
        opts[0]["text"] = opts[3]["text"] = "就按刚才说的做"
        report = run(task)
        self.assertEqual(evaluate_interaction(report)["status"], "passed")
        event = next(e["data"] for e in report["timeline"] if e["kind"] == "user.utterance" and e["data"]["step_id"] == "simple")
        self.assertEqual(event.pop("option_index"), 3)
        self.assertEqual(verdict(report, "issued-controls"), "insufficient")
        event["option_index"] = 99
        self.assertEqual(verdict(report, "issued-controls"), "insufficient")

    def test_seat_numeric_level_and_explicit_heat_off(self):
        for case, check, key, value in ((1, "massage-level", "equals", 2), (3, "seat-settings", "heat", False)):
            with self.subTest(case=case):
                task = script(case)
                rule = next(c for c in task["interaction"]["acceptance"] if c["id"] == check)
                rule["expect"][key] = value
                report = run(task)
                self.assertEqual(verdict(report, check), "failed")
                if key == "heat":
                    del report["final_state"]["seat_comfort"]["driver"]["heat"]
                    self.assertEqual(verdict(report, check), "insufficient")

    def test_playing_a_different_artist_is_a_failed_commit(self):
        task = script(1, 2)
        options(task)[2] = {"text": "放陶喆的歌", "actions": [{"act": "media.artist", "args": {"artist": "陶喆"}, "thread": "controls"}]}
        original = Gateway.perform

        def wrong(gateway, act, args, ref, call):
            if act == "media.artist":
                call("content.search", {"kind": "track", "query": "陶喆"})
                return call("media.play", {"item_id": "band_paper"}), [{"text": "已播放"}]
            return original(gateway, act, args, ref, call)

        with patch.object(Gateway, "perform", wrong):
            report = run(task)
        self.assertEqual(verdict(report, "ledger"), "failed")
        self.assertEqual(verdict(report, "issued-controls"), "failed")

    def test_before_state_is_independently_reconstructed(self):
        report = run(script(1, 2))
        change = next(c for c in report["commits"] if c["name"] == "media.set")
        change["before"]["media"]["volume"] = 60
        self.assertEqual(verdict(report, "ledger"), "failed")

    def test_cancellation_deadline_and_pcm_frame_boundary(self):
        for delay, expected in ((63, "passed"), (65, "insufficient")):
            task = script(7)
            next(g for g in task["interaction"]["intents"] if g["id"] == "cancel-nav")["when"]["reaction_ms"] = delay
            report = run(task)
            self.assertEqual(evaluate_interaction(report)["status"], expected)
            self.assertEqual("cancel-nav" in report["unmet_steps"], delay == 65)
        for delay, expected in ((10, 320), (11, 480)):
            task = script(8)
            next(g for g in task["interaction"]["intents"] if g["id"] == "this-film")["when"]["reaction_ms"] = delay
            report = run(task)
            pause = next(e["data"]["cursor"] for e in report["timeline"] if e["kind"] == "speech.interrupted")
            self.assertEqual(pause["consumed_samples"], expected)
            self.assertEqual(evaluate_interaction(report)["status"], "passed")

    def test_renamed_template_preserves_case_id(self):
        task = script(7)
        task["id"] = "cancel-demo"
        self.assertEqual(evaluate_interaction(run(task))["case_id"], "TASK-07")
