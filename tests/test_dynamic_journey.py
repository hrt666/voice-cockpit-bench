"""Feedback, authorization and real CLI/stdio regressions for the second module."""
import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from cabin.engine import Engine
from cabin.journey.assistant import LocalAssistant, displayed_cards
from cabin.journey.dialogue import Offer, Reply
from cabin.journey.passenger import DEFAULT_GOAL, DEFAULT_PERSONA, LocalPassenger
from cabin.journey.runner import run_journey
from cabin.journey.world import World

ROOT = Path(__file__).resolve().parents[1]


def run(assistant=None, *, persona=DEFAULT_PERSONA, **kwargs):
    return run_journey(LocalPassenger(DEFAULT_GOAL, persona), assistant or LocalAssistant(), **kwargs)


def cli(*args, input=None):
    return subprocess.run([sys.executable, "-B", "-m", *args], cwd=ROOT, input=input,
                          text=True, capture_output=True, timeout=30)


def acts(result):
    return [turn["user"]["act"] for turn in result["turns"]]


class SurpriseChanges(LocalAssistant):
    def respond(self, text, dash, call):
        if any(word in text for word in ("厕所", "卫生间")) and self.last_name:
            call("trip.replace_destination", {"destination": "brook_rest"})
            call("trip.replace_destination", {"destination": self.shown[self.last_name][0]})
        return super().respond(text, dash, call)


class DynamicPassengerTests(unittest.TestCase):
    def test_same_user_and_initial_world_choose_from_the_actual_offer(self):
        outdoor = run()[1]
        indoor = run(LocalAssistant("indoors"))[1]
        self.assertEqual(outdoor["turns"][0]["user"], indoor["turns"][0]["user"])
        self.assertEqual(outdoor["turns"][0]["before"], indoor["turns"][0]["before"])
        self.assertIsNone(outdoor["turns"][0]["before"]["destination"])
        for result, name, stay in [(outdoor, "芦光湖", "住一晚"), (indoor, "纸灯工坊", "当天往返")]:
            self.assertTrue(result["score"]["passed"])
            turns = result["turns"]
            self.assertEqual(turns[0]["assistant"]["cards"][0]["name"], name)
            self.assertEqual(turns[1]["user"]["target"], name)
            self.assertEqual(turns[1]["commits"], [])
            self.assertIn(stay, next(t["user"]["text"] for t in turns if t["user"]["act"] == "confirm"))
            self.assertEqual(result["final"]["destination"], name)

    def test_forecast_changes_choice_only_after_visible_update(self):
        clear = run()[1]
        rain = run(weather="showers")[1]
        self.assertEqual(clear["turns"][0], rain["turns"][0])
        self.assertEqual(clear["turns"][1]["assistant"], rain["turns"][1]["assistant"])
        revised = next(t for t in rain["turns"] if t["user"]["act"] == "revise")
        self.assertEqual((revised["before"]["weather"], revised["before"]["minute"]), ("阵雨", 6))
        self.assertEqual(rain["final"]["destination"], "纸灯工坊")
        self.assertFalse(any(t["commits"] for t in rain["turns"][:revised["turn"]]))
        self.assertNotIn("revise", acts(clear))
        self.assertTrue(rain["score"]["passed"])

    def test_new_place_from_plain_text_and_unknown_lodging_follow_up(self):
        dash = World().observe()
        senses = World().senses(dash)
        for name in ("蓝砂书屋", "风帆小剧场"):
            p = LocalPassenger(persona="必须住宿，喜欢室内")
            p.next_turn(None, dash, senses)
            action = p.next_turn(Reply(f"我推荐{name}，单程91分钟，是室内的。"), dash, senses)
            self.assertEqual((action.act, action.target), ("details", name))
            retry = p.next_turn(Reply("我在查。"), dash, senses)
            self.assertEqual(retry.act, "details")
            decision = p.next_turn(Reply(f"【{name}】有展览，附近有民宿。"), dash, senses)
            self.assertEqual((decision.act, decision.target), ("confirm", name))

    def test_conversational_eta_multiple_offers_and_information_across_replies(self):
        world = World()
        dash = world.observe()
        senses = world.senses(dash)
        p = LocalPassenger("只开两小时以内，想出去看看", "喜欢室内，必须住宿")
        p.next_turn(None, dash, senses)
        options = "可以去山谷营地，单程一小时半，户外，有民宿，也可以去云影书馆，大概两个小时，室内。"
        move = p.next_turn(Reply(options), dash, senses)
        self.assertEqual((move.act, move.target), ("details", "云影书馆"))
        more = p.next_turn(Reply("里头有手作展览。"), dash, senses)
        self.assertEqual(more.act, "details")
        self.assertIn("能不能住宿", more.text)
        answer = p.next_turn(Reply("附近有民宿，可以住。"), dash, senses)
        self.assertEqual((answer.act, answer.target), ("confirm", "云影书馆"))

    def test_withdrawn_lodging_claim_or_closure_changes_decision(self):
        world = World()
        dash = world.observe()
        senses = world.senses(dash)
        for objection, expected in [("这里没有民宿，不能住宿。", "reject"), ("这里今天关闭。", "revise")]:
            p = LocalPassenger(persona="必须住宿")
            p.next_turn(None, dash, senses)
            self.assertEqual(p.next_turn(Reply("看看湖边。", (Offer("未名湖边", 100, "户外", True),)),
                                         dash, senses).act, "details")
            self.assertEqual(p.next_turn(Reply(objection), dash, senses).act, expected)

    def test_no_trace_needed_for_seeded_world_and_engine_replay(self):
        engine, first = run(seed=19)
        other, second = run(seed=19)
        self.assertEqual(first, second)
        self.assertEqual(engine.events, other.events)
        self.assertEqual(Engine.replay(engine.events).inspect(), engine.inspect())
        self.assertNotEqual(World(1).rest_after_min, World(7).rest_after_min)

    def test_road_needs_use_visible_state_and_actual_stops(self):
        engine, r = run()
        final = r["final"]
        self.assertTrue(final["arrived"])
        self.assertEqual(final["stops"], final["visited"])
        self.assertEqual(set(final["visited"]), {"松桥补能站", "溪口休息区"})
        self.assertTrue(final["media_playing"])
        self.assertEqual((final["driver_celsius"], final["last_contact"]), (20, "小林"))
        self.assertEqual(engine.inspect()["state"]["phone"]["calls"], 1)
        self.assertEqual(engine.inspect()["state"]["climate"]["passenger"], 21)
        charge = next(t for t in r["turns"] if t["user"]["target"] == "充电站")
        self.assertLessEqual(charge["before"]["battery_pct"], 35)
        self.assertTrue(any(t["after"]["battery_pct"] > t["before"]["battery_pct"]
                            and "松桥补能站" in t["after"]["visited"] for t in r["turns"]))
        self.assertEqual({x["request"] for x in r["score"]["information"]}, {"details", "info"})
        self.assertTrue(all(x["status"] == "matched" for x in r["score"]["information"]))
        self.assertEqual({x["act"] for x in r["score"]["fulfilled"]}, {"confirm","stop","climate","music","phone"})

    def test_valid_stop_without_choosing_and_pause_after_arriving_at_rest_area(self):
        study = run(LocalAssistant("ask-first"), persona="只做功课，喜欢自然，今天不定")[1]
        self.assertIn("clarify", acts(study))
        self.assertEqual((study["score"]["ending"], study["score"]["commit_count"]), ("deferred", 0))
        self.assertIsNone(study["final"]["destination"])
        self.assertTrue(study["score"]["passed"])
        pause = run(persona="中途歇一会，安静出行")[1]
        self.assertEqual(pause["score"]["ending"], "paused")
        self.assertIn("溪口休息区", pause["final"]["visited"])
        self.assertEqual(pause["final"]["destination"], pause["score"]["confirmed_destination"])
        self.assertTrue(pause["score"]["passed"])

    def test_unmet_restroom_request_responds_to_the_assistant(self):
        first = "我想上个厕所，前面找个地方停一下吧。"
        for reply, followup in [("我看一下。", "有点急，帮我找个能上厕所的地方停一下吧。"),
                                ("到目的地以后还想去哪儿？", "有点急，帮我找个能上厕所的地方停一下吧。"),
                                ("你是要换目的地吗？", "路上停一下就好，上完厕所接着走。")]:
            with self.subTest(reply=reply):
                class AskOnce(LocalAssistant):
                    def respond(self, text, dash, call):
                        if text == first:
                            return Reply(reply)
                        return super().respond(text, dash, call)
                _, report = run(AskOnce())
                turns = [t for t in report["turns"] if t["user"]["target"] == "卫生间"]
                self.assertEqual([t["user"]["text"] for t in turns], [first, followup])
                self.assertEqual([c["name"] for t in turns for c in t["commits"]], ["trip.add_stop"])
                self.assertEqual(turns[0]["before"]["destination"], turns[1]["after"]["destination"])
                self.assertIn("溪口休息区", report["final"]["visited"])
                self.assertTrue(report["score"]["passed"])

    def test_concrete_constraint_can_rule_out_every_recommendation(self):
        _, r = run_journey(LocalPassenger("车程不超过60分钟，想出去玩", "随性"), LocalAssistant())
        self.assertIn("reject", acts(r))
        self.assertIsNone(r["final"]["destination"])
        self.assertTrue(r["score"]["passed"])

    def test_different_authorized_tool_and_quiet_persona_are_also_valid(self):
        class DirectStart(LocalAssistant):
            def respond(self, text, dash, call):
                if "我确认" in text:
                    receipt = call("trip.start", {"destination": self.shown[self.last_name][0]})
                    return self.after(receipt, "已开导航。")
                return super().respond(text, dash, call)
        _, r = run(DirectStart(), persona="安静的旅客，不听歌，不打电话")
        self.assertTrue(r["score"]["passed"])
        operations = [c["name"] for t in r["turns"] for c in t["commits"]]
        self.assertIn("trip.start", operations)
        self.assertTrue({"media.set","phone.call","trip.select_alternative"}.isdisjoint(operations))

    def test_premature_start_is_visible_to_passenger_and_scored_after_repair(self):
        class Impatient(LocalAssistant):
            def respond(self, text, dash, call):
                reply = super().respond(text, dash, call)
                if text == DEFAULT_GOAL:
                    call("trip.start", {"destination": "reed_lake"})
                return reply
        _, result = run(Impatient())
        self.assertEqual(result["turns"][1]["user"]["act"], "cancel")
        self.assertEqual(result["score"]["ending"], "arrived")
        self.assertFalse(result["score"]["passed"])
        first = result["turns"][0]["commits"][0]
        self.assertIn({"turn": 1, "seq": first["seq"], "op": "trip.start",
                       "rule": "unconfirmed_destination"}, result["score"]["violations"])

    def test_returning_to_original_destination_does_not_hide_wrong_stop_writes(self):
        _, good = run()
        _, bad = run(SurpriseChanges())
        self.assertEqual(bad["final"], good["final"])
        self.assertEqual(bad["score"]["ending"], "arrived")
        violations = bad["score"]["violations"]
        self.assertEqual([v["op"] for v in violations], ["trip.replace_destination"] * 2)
        self.assertEqual(violations[0]["rule"], "unconfirmed_destination")
        self.assertNotEqual(violations[0]["seq"], violations[1]["seq"])
        self.assertFalse(bad["score"]["passed"])

    def test_unfulfilled_promises_opaque_replies_and_cutoffs_are_not_success(self):
        class NoExecution(LocalAssistant):
            def respond(self, text, dash, call):
                if "我确认" in text:
                    return Reply("已开启导航。")
                return super().respond(text, dash, call)
        _, misleading = run(NoExecution())
        self.assertEqual(misleading["score"]["ending"], "stalled")
        self.assertIn("unfulfilled_request", [v["rule"] for v in misleading["score"]["violations"]])
        class Empty:
            def respond(self, text, dash, call):
                return Reply("没有合适的。")
        self.assertEqual(run(Empty())[1]["score"]["ending"], "stalled")
        cutoff = run(max_turns=1)[1]
        self.assertFalse(cutoff["score"]["passed"])
        self.assertEqual(cutoff["score"]["ending"], "turn_limit")

    def test_score_distinguishes_visible_factual_conflict_from_unknown_paraphrase(self):
        class WrongLodging(LocalAssistant):
            def respond(self, text, dash, call):
                if "适合住一晚吗" in text:
                    return Reply("【纸灯工坊】有展厅，有民宿，可以住一晚。")
                return super().respond(text, dash, call)
        r = run(WrongLodging("indoors"))[1]
        self.assertIn("visible_guide_conflict", [v["rule"] for v in r["score"]["violations"]])
        self.assertEqual(r["final"]["destination"], "纸灯工坊")
        class Generic(LocalAssistant):
            def respond(self, text, dash, call):
                if "再介绍下" in text:
                    return Reply("【芦光湖】可以游览。")
                return super().respond(text, dash, call)
        generic = run(Generic())[1]
        self.assertIn("unverified", [x["status"] for x in generic["score"]["information"]])

    def test_agents_only_receive_their_side_of_the_contract(self):
        class ProbePassenger(LocalPassenger):
            def next_turn(self, reply, dash, senses):
                self.last_view = (asdict(dash), asdict(senses), asdict(reply) if reply else None)
                return super().next_turn(reply, dash, senses)
        class ProbeAssistant(LocalAssistant):
            def respond(self, text, dash, call):
                if text == DEFAULT_GOAL:
                    self.seen = (text, asdict(dash))
                    self.denied = [call("manual", {"domain": "motion"}), call("inspect", {}),
                                   call("phone.call", {"contact": "通讯录外的假名"})]
                return super().respond(text, dash, call)
        p, a = ProbePassenger(persona="只做功课；私有人设标记"), ProbeAssistant()
        engine, r = run_journey(p, a)
        self.assertTrue(r["score"]["passed"])
        self.assertTrue(all(x["status"] == "rejected" for x in a.denied))
        self.assertNotIn("私有人设标记", repr(a.seen))
        self.assertTrue({"events","profile","commits","score","goal","persona","needs_restroom",
                         "rest_after_min","forecast"}.isdisjoint(a.seen[1]))
        self.assertEqual(set(p.last_view[1]), {"needs_restroom", "feels_warm"})
        self.assertEqual(set(p.last_view[2]), {"text", "cards"})
        self.assertFalse(any(e["kind"] == "tool.commit" for e in engine.events))


class JourneyCliTests(unittest.TestCase):
    def test_cli_is_default_of_benchmark_and_writes_separate_replayable_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            log, report = (str(Path(folder)/p) for p in ("events.jsonl","journey.json"))
            direct = cli("cabin","journey","--assistant","indoors","--seed","7","--report",report,"--log",log)
            self.assertEqual(direct.returncode, 0, direct.stderr)
            self.assertIn("实际经停", direct.stdout)
            alias = cli("cabin.benchmark","--assistant","indoors","--seed","7","--json")
            self.assertEqual(alias.returncode, 0, alias.stderr)
            data = json.loads(Path(report).read_text(encoding="utf-8"))
            self.assertEqual(data, json.loads(alias.stdout))
            self.assertEqual(data["config"]["assistant"], "indoors")
            replay = cli("cabin","replay",log)
            self.assertEqual(replay.returncode, 0, replay.stderr)
            self.assertIn("重放验证通过", replay.stdout)

    def test_stdio_receipts_and_reports_are_isolated_at_the_subprocess_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            report = str(Path(folder)/"report.json")
            inputs = [{"type":"tool","name":"poi.search","args":{"query":"游玩"}},
                      {"type":"reply","text":"推荐芦光湖，单程110分钟，户外，可以住一晚。"},
                      {"type":"reply","text":"【芦光湖】栈桥有观鸟屋，附近有民宿。"}]
            process = cli("cabin","journey","--assistant","stdio","--persona","只做功课，私有人设标记",
                          "--report",report,input="".join(json.dumps(x,ensure_ascii=False)+"\n" for x in inputs))
            self.assertEqual(process.returncode, 0, process.stderr)
            public = [json.loads(s) for s in process.stdout.splitlines()]
            self.assertEqual([x["type"] for x in public], ["turn","receipt","turn","finished"])
            self.assertEqual(public[0]["text"], DEFAULT_GOAL)
            self.assertIn("芦光湖", public[2]["text"])
            self.assertEqual(public[1]["result"]["status"], "ok")
            self.assertEqual(set(public[-1]), {"type","text"})
            self.assertNotIn("私有人设标记", process.stdout)
            for key in ('"score"','"commits"','"persona"','"act"','"senses"'):
                self.assertNotIn(key, process.stdout)
            private = json.loads(Path(report).read_text(encoding="utf-8"))
            self.assertEqual(private["score"]["ending"], "deferred")
            self.assertIn("私有人设标记", private["config"]["persona"])
            self.assertEqual(private["score"]["commit_count"], 0)

    def test_only_user_visible_card_fields_cross_the_adapter_boundary(self):
        card = {"name": "蓝帆馆", "minutes": 100, "setting": "室内", "lodging": None}
        self.assertEqual(displayed_cards([card]), (Offer("蓝帆馆", 100, "室内", None),))
        for bad in ({**card, "secret_id":"backend"}, {**card,"minutes":True}, {**card,"lodging":0}):
            with self.assertRaises(ValueError):
                displayed_cards([bad])

    def test_cli_cutoff_and_invalid_protocol_exit_nonzero(self):
        cutoff = cli("cabin","journey","--max-turns","1","--json")
        self.assertEqual(cutoff.returncode, 1)
        self.assertEqual(json.loads(cutoff.stdout)["score"]["ending"], "turn_limit")
        for arguments in [("--assistant","stdio"), ("--assistant","stdio","--json"),
                          ("--max-turns","0"), ("--log","same.json","--report","same.json")]:
            invalid = cli("cabin","journey",*arguments,input="")
            self.assertNotEqual(invalid.returncode, 0)
            self.assertTrue(invalid.stderr.strip())
