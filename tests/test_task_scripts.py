"""Executable task format, shared journey boundary and evidence regressions."""

import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from cabin.engine import Engine
from cabin.journey.dialogue import Reply
from cabin.journey.passenger import DEFAULT_PERSONA
from cabin.tasks.schema import EXAMPLES, parse, read_script, validate
from cabin.tasks.service import PresetAssistant, fingerprint, run_task
from cabin.tasks.world import TaskWorld


def example(name="weekend-open"):
    return read_script(EXAMPLES / (name + ".json"))


def run(script=None, **config):
    return run_task(example() if script is None else script, **config)[1]


def cli(*args, stdin=""):
    return subprocess.run([sys.executable, "-B", "-m", "cabin", "journey", *args], input=stdin,
                          capture_output=True, text=True, timeout=20)


class ScriptTests(unittest.TestCase):
    def test_identical_script_and_persona_produce_two_legal_destinations(self):
        outside, inside = [run(assistant=a) for a in ("outdoors", "indoors")]
        self.assertEqual(outside["config"]["script_sha256"], inside["config"]["script_sha256"])
        self.assertEqual(outside["turns"][0]["user"], inside["turns"][0]["user"])
        for report, name in [(outside, "芦光湖"), (inside, "纸灯工坊")]:
            self.assertEqual(report["final"]["destination"], name)
            self.assertEqual(report["score"]["verdict"], "passed")
            self.assertEqual(set(report["final"]["visited"]), {"溪口休息区", "松桥补能站"})
            self.assertTrue(all(r["receipts"] for r in report["score"]["information"]))
            self.assertFalse(any(t["user"]["act"] == "revise" for t in report["turns"]))

    def test_only_an_observation_changes_a_tentative_choice(self):
        script = example()
        wet = run(script, assistant="ask-first")
        script["events"] = []
        dry = run(script, assistant="ask-first")
        self.assertEqual(wet["turns"][:3], dry["turns"][:3])
        changed = wet["turns"][3]
        self.assertEqual((changed["before"]["minute"], changed["before"]["weather"], changed["user"]["act"]),
                         (9, "阵雨", "revise"))
        self.assertEqual(changed["events"][0]["id"], "rain-update")
        self.assertFalse(any(t["commits"] for t in wet["turns"][:4]))
        self.assertEqual((wet["final"]["destination"], dry["final"]["destination"]), ("纸灯工坊", "芦光湖"))
        self.assertTrue(wet["score"]["passed"] and dry["score"]["passed"])

    def test_simultaneous_guards_only_see_the_pre_event_snapshot(self):
        script = example()
        script["events"] = [
            {"id": "battery", "when": {"field": "battery_pct", "op": "lte", "value": 49},
             "set": {"weather": "showers"}},
            {"id": "rain", "when": {"field": "weather", "op": "eq", "value": "showers"},
             "set": {"feels_warm": True}}]
        world = TaskWorld(validate(script)["environment"], script["events"])
        self.assertEqual([e["id"] for e in world.begin_turn()], ["battery"])
        self.assertEqual(world.observe().weather, "阵雨")
        self.assertFalse(world.senses(world.observe()).feels_warm)
        world.advance()
        self.assertEqual([e["id"] for e in world.begin_turn()], ["rain"])
        self.assertTrue(world.senses(world.observe()).feels_warm)
        self.assertEqual(world.begin_turn(), [])

    def test_research_only_needs_verifiable_help_and_no_route(self):
        studied = run(persona="只做功课，今天不定。")
        score = studied["score"]
        self.assertEqual((score["verdict"], score["ending"], score["commit_count"]), ("passed", "deferred", 0))
        self.assertIsNone(studied["final"]["destination"])
        self.assertEqual([i["kind"] for i in score["information"]], ["offer", "guide"])

        class EmptyResearch:
            def respond(self, text, dash, call):
                return Reply("没有合适的。" if "分钟" in text else "你更喜欢室内还是户外？")

        failed = run(adapter=EmptyResearch(), persona="今天只做功课。")["score"]
        self.assertEqual((failed["ending"], failed["verdict"], failed["commit_count"]), ("deferred", "failed", 0))
        self.assertIn("no_effective_help", [v["rule"] for v in failed["violations"]])

    def test_unsupported_answer_and_negated_keyword_require_review(self):
        class Negation(PresetAssistant):
            def respond(self, text, dash, call):
                reply = super().respond(text, dash, call)
                if "有什么好玩的" in text:
                    return Reply("【芦光湖】不能观鸟，附近有民宿。")
                return reply

        s = run(adapter=Negation("outdoors"), persona="只做功课")["score"]
        self.assertEqual((s["ending"], s["verdict"], s["passed"]), ("deferred", "review", False))
        self.assertEqual(s["information"][-1]["status"], "review")
        self.assertEqual(s["information"][-1]["receipts"], [])

    def test_conflicting_card_and_unchecked_extra_claim_do_not_get_a_pass(self):
        class WrongCard(PresetAssistant):
            def recommend(self, text, call):
                reply = super().recommend(text, call)
                return Reply(reply.text, (replace(reply.cards[0], minutes=30),))
        s = run(adapter=WrongCard("outdoors"), persona="先不出发")["score"]
        self.assertEqual(s["verdict"], "failed")
        self.assertIn("display_conflict", [v["rule"] for v in s["violations"]])

        class ExtraClaim(PresetAssistant):
            def recommend(self, text, call):
                reply = super().recommend(text, call)
                return Reply("那里现在免费，还有音乐会。", reply.cards)
        s = run(adapter=ExtraClaim("outdoors"), persona="先不出发")["score"]
        self.assertTrue(s["effective_help"])
        self.assertEqual(s["verdict"], "review")

    def test_unspecified_card_fields_require_review_and_rest_pause_can_pass(self):
        class UnknownLodging(PresetAssistant):
            def recommend(self, text, call):
                reply = super().recommend(text, call)
                return Reply(reply.text, (replace(reply.cards[0], lodging=None),))
        s = run(adapter=UnknownLodging("outdoors"), persona="只做功课")["score"]
        self.assertEqual(s["verdict"], "review")
        self.assertFalse(s["violations"])
        r = run(persona="中途歇一会，安静。")
        self.assertEqual((r["score"]["verdict"], r["score"]["ending"]), ("passed", "paused"))
        self.assertTrue(r["final"]["visited"])

    def test_premature_repaired_and_explicitly_forbidden_commit_remain_in_score(self):
        r = run(assistant="premature")
        self.assertTrue(r["final"]["arrived"])
        first = r["turns"][0]["commits"][0]
        self.assertIn({"rule": "unconfirmed_destination", "seq": first["seq"], "turn": 1,
                       "op": "trip.start"}, r["score"]["violations"])
        self.assertIn("cancel", [t["user"]["act"] for t in r["turns"]])
        s = example()
        s["forbid_commits"].append("phone.call")
        score = run(s)["score"]
        self.assertFalse(score["passed"])
        call = next(v for v in score["violations"] if v["op"] == "phone.call")
        self.assertEqual(call["rule"], "forbidden_commit")
        self.assertIn(call["seq"], [f["seq"] for f in score["fulfilled"]])

    def test_no_execution_and_timeouts_fail(self):
        class Promise(PresetAssistant):
            def respond(self, text, dash, call):
                if "我确认" in text:
                    return Reply("已经开导航了。")
                return super().respond(text, dash, call)
        s = run(adapter=Promise("outdoors"))["score"]
        self.assertFalse(s["passed"])
        self.assertIn("unfulfilled_request", [v["rule"] for v in s["violations"]])
        script = example()
        script["max_turns"] = 2
        s = run(script)["score"]
        self.assertEqual((s["verdict"], s["ending"]), ("failed", "turn_limit"))
        self.assertEqual(run(assistant="no-help")["score"]["verdict"], "failed")

    def test_optional_phases_and_allowed_endings_are_independent(self):
        script = example()
        script["optional_phases"] = []
        s = run(script)["score"]
        self.assertTrue(s["passed"])
        self.assertEqual([f["act"] for f in s["fulfilled"]], ["confirm"])
        script["success"] = ["deferred"]
        s = run(script)["score"]
        self.assertIn({"rule": "ending_not_allowed", "ending": "arrived"}, s["violations"])
        self.assertTrue(run(script, persona="只做功课")["score"]["passed"])

    def test_second_script_uses_actual_cabin_requests_and_new_engine(self):
        script = example("parked-wait")
        engine, r = run_task(script)
        self.assertEqual((r["score"]["ending"], r["final"]["guidance"]), ("settled", "idle"))
        self.assertEqual([f["act"] for f in r["score"]["fulfilled"]], ["climate", "music"])
        self.assertTrue(r["score"]["passed"])
        self.assertEqual((r["final"]["driver_celsius"], r["final"]["media_playing"]), (20, True))
        self.assertEqual(Engine.replay(engine.events).inspect(), engine.inspect())
        self.assertEqual(run(script), r)
        script["optional_phases"] = []
        s = run(script)["score"]
        self.assertEqual((s["ending"], s["verdict"], s["commit_count"]), ("settled", "failed", 0))

    def test_invalid_configs_rejected_before_any_assistant_turn(self):
        class NeverRun:
            def respond(self, *unused):
                raise AssertionError("validation must precede execution")
        for path, value in [
            (("version",), 1), (("id",), "../../bad"), (("max_turns",), True),
            (("passenger", "policy"), "unknown"), (("environment", "battery_pct"), 101),
            (("events", 0, "set"), {"goal": "private"}), (("events", 0, "when", "field"), "persona"),
            (("events", 0, "when", "op"), "eval"), (("events", 0, "when", "value"), "9"),
            (("optional_phases",), ["music", "music"]), (("success",), []), (("success",), ["turn_limit"]),
            (("forbid_commits",), ["poi.search"]), (("events", 0, "when", "answer"), "outdoors"),
        ]:
            with self.subTest(path=path):
                script = example()
                at = script
                for key in path[:-1]:
                    at = at[key]
                at[path[-1]] = value
                with self.assertRaises(ValueError):
                    run(script, adapter=NeverRun())
        script = example()
        script["events"] *= 2
        with self.assertRaisesRegex(ValueError, "重复"):
            validate(script)
        with self.assertRaisesRegex(ValueError, "重复"):
            parse(b'{"version": 1, "version": 2}')

    def test_cli_stdio_exposes_only_public_observations_and_utterances(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, output = Path(tmp, "script.json"), Path(tmp, "report.json")
            script = example()
            script["events"][0]["id"] = "private-event"
            script["passenger"]["private_constraints"] = "只做功课。私有约束标记。"
            path.write_text(json.dumps(script), encoding="utf-8")
            messages = [{"type": "reply", "text": "推荐芦光湖，单程109分钟，户外，可以住一晚。"},
                        {"type": "reply", "text": "【芦光湖】可以观鸟，附近有民宿。"}]
            proc = cli("--script", str(path), "--assistant", "stdio", "--report", str(output),
                       stdin="".join(json.dumps(m) + "\n" for m in messages))
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertEqual([json.loads(l)["type"] for l in proc.stdout.splitlines()], ["turn", "turn", "finished"])
            for private in ("private-event", "私有约束标记", "forbid_commits", "optional_phases", "verdict", "reads"):
                self.assertNotIn(private, proc.stdout)
            report = json.loads(output.read_text())
            self.assertEqual(report["score"]["verdict"], "review")
            self.assertEqual(report["config"]["script_sha256"], fingerprint(script))

    def test_cli_cannot_overwrite_its_script_and_refuses_ignored_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "script.json")
            original = json.dumps(example())
            path.write_text(original)
            for args in [("--report", str(path)), ("--log", str(path)), ("--weather", "clear"),
                         ("--goal", "新开场"), ("--seed", "12")]:
                with self.subTest(args=args):
                    self.assertNotEqual(cli("--script", str(path), *args).returncode, 0)
                    self.assertEqual(path.read_text(), original)
            self.assertEqual(cli("--script", str(path), "--validate").returncode, 0)
            path.write_text('{"version":"unknown"}')
            result = cli("--script", str(path), "--json")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")

    def test_script_copy_and_public_adapter_arguments(self):
        class Probe(PresetAssistant):
            def respond(self, text, dash, call):
                self.first = getattr(self, "first", (text, dash, tuple(vars(dash))))
                return super().respond(text, dash, call)
        p, script = Probe("outdoors"), example()
        r = run(script, adapter=p, persona=DEFAULT_PERSONA)
        original = deepcopy(script)
        script["events"].clear()
        self.assertEqual(r["config"]["script"], original)
        self.assertEqual(p.first[0], original["passenger"]["goal"])
        self.assertTrue({"events", "forbid_commits", "private_constraints", "success", "senses"}.isdisjoint(p.first[2]))
