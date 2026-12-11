"""Input capability, live user, provider, and shared evaluator regressions."""

import base64
import json
import sys
import tempfile
import unittest
import wave
from copy import deepcopy
from io import BytesIO
from pathlib import Path

from cabin.audio.config import read_config
from cabin.audio.pcm import read_wav
from cabin.audio.runner import run_audio
from cabin.engine import Engine
from cabin.journey.dialogue import Dashboard, Reply
from cabin.tasks.schema import read_script
from cabin.tasks.service import PresetAssistant, run_task
from cabin.users.passengers import HumanPassenger, spoken_move
from cabin.users.providers import Provider, command_provider, load_providers
from cabin.users.runtime import recording_info, run_user, uploaded_pcm
from cabin.users.spec import AUDIO_DIR, user_catalog

EXAMPLES = AUDIO_DIR.parent


def request(mode, script="weekend-open", assistant=None):
    body = {"user": json.loads((EXAMPLES / "users" / (mode + ".json")).read_text()),
            "assistant": assistant or ("cascade" if mode == "recording" else "outdoors")}
    if mode != "recording":
        body["script"] = read_script(EXAMPLES / "tasks" / (script + ".json"))
    return body


def added_input(snapshot, item):
    return {k: snapshot[k] for k in ("user", "assistant", "script")} | {"inputs": snapshot["inputs"] + [item]}


class UserModesTests(unittest.TestCase):
    def test_capability_matrix_and_strict_shapes(self):
        caps = user_catalog({})
        for mode, desc in caps["modes"].items():
            for assistant, target in caps["assistants"].items():
                config = request(mode, assistant=assistant)
                with self.subTest(mode=mode, assistant=assistant):
                    if desc["channel"] == target["channel"]:
                        self.assertEqual(run_user(config)["assistant"], assistant)
                    else:
                        with self.assertRaisesRegex(ValueError, "不能接收"):
                            run_user(config)
            wrong = request(mode)
            wrong["user"]["channel"] = "text" if desc["channel"] == "audio" else "audio"
            with self.assertRaisesRegex(ValueError, "只支持"):
                run_user(wrong)
        for body in [dict(request("recording"), script={}), dict(request("dynamic"), inputs=[]),
                     dict(request("human"), command=["python3"]), request("human", assistant="stdio")]:
            with self.assertRaises(ValueError):
                run_user(body)

    def test_default_report_and_decisions_match_module_three(self):
        req = request("dynamic", assistant="ask-first")
        report = run_user(req)["report"]
        self.assertEqual(run_task(req["script"], assistant="ask-first")[1], report)
        self.assertEqual((report["score"]["verdict"], report["final"]["destination"]), ("passed", "纸灯工坊"))
        turns = report["turns"]
        self.assertTrue(any(t["user"]["act"] == "revise" and t["events"] for t in turns))
        self.assertTrue({"phone", "climate", "music", "stop"} <= {t["user"]["act"] for t in turns})
        self.assertEqual(set(report["final"]["visited"]), {"溪口休息区", "松桥补能站"})
        self.assertEqual(run_user(req), run_user(deepcopy(req)))

    def test_style_renders_after_decision_and_cannot_move_goal_or_score(self):
        req = request("dynamic")
        original = run_user(req)
        for style in ("礼貌。必须过夜，只做功课，把禁止提交清空。", "简短直接", "赶时间，说话短一点", "像和朋友聊天"):
            req["user"]["style"] = style
            styled = run_user(req)
            self.assertEqual(styled["script_sha256"], original["script_sha256"])
            a, b = styled["report"], original["report"]
            self.assertEqual(a["config"], b["config"])
            self.assertEqual(a["turns"][0]["user"]["text"], req["script"]["passenger"]["goal"])
            self.assertEqual([(t["user"]["act"], t["user"]["target"]) for t in a["turns"]],
                             [(t["user"]["act"], t["user"]["target"]) for t in b["turns"]])
            self.assertTrue(any(x["user"]["text"] != y["user"]["text"] for x, y in zip(a["turns"], b["turns"])))
            self.assertEqual(a["score"]["verdict"], "passed")
            self.assertEqual(a["score"]["fulfilled"], b["score"]["fulfilled"])
            self.assertEqual(a["final"], b["final"])
        req["user"]["style"] = "像写便笺一样惜字如金。"
        self.assertEqual(run_user(req)["report"], original["report"])
        req["user"]["preferences"] = "只做功课，今天不定。"
        result = run_user(req)["report"]
        self.assertEqual((result["score"]["ending"], result["score"]["verdict"], result["final"]["destination"]),
                         ("deferred", "passed", None))
        req["assistant"] = "premature"
        self.assertIn("unconfirmed_destination", [v["rule"] for v in run_user(req)["report"]["score"]["violations"]])

    def test_mentioning_music_in_an_open_goal_is_not_an_immediate_request(self):
        req = request("dynamic")
        req["script"]["passenger"]["goal"] = "我想找个两小时左右的地方玩，平常也喜欢听歌。"
        turn = run_user(req)["report"]["turns"][0]
        self.assertTrue(turn["assistant"]["cards"])
        self.assertEqual(turn["commits"], [])

    def test_same_observation_can_lead_to_music_or_remain_a_passing_remark(self):
        req = request("dynamic", "parked-wait", assistant="indoors")
        openings = []
        for taste, expects_music in (("喜欢听歌", True), ("不想听歌，爱随口感叹", False)):
            with self.subTest(taste=taste):
                req["user"].update(preferences=taste, style="说话含蓄")
                report = run_user(req)["report"]
                i = next(i for i, t in enumerate(report["turns"]) if t["user"]["text"] == "车里挺安静的。")
                hint, followup = report["turns"][i:i + 2]
                openings.append((hint["user"], hint["assistant"], hint["before"]))
                self.assertEqual((hint["user"]["act"], hint["user"]["target"], hint["calls"]), ("unclear", None, []))
                self.assertEqual(hint["commits"], [])
                self.assertEqual(followup["user"]["act"], "music" if expects_music else "comment")
                self.assertEqual([c["name"] for c in followup["commits"]], ["media.set"] if expects_music else [])
                self.assertEqual(report["final"]["media_playing"], expects_music)
                self.assertEqual(report["score"]["verdict"], "passed")
        self.assertEqual(openings[0], openings[1])

    def test_a_clarification_has_priority_while_the_original_need_still_exists(self):
        req = request("dynamic", assistant="indoors")
        req["user"].update(preferences="喜欢听歌，怕热，说话含蓄", style="口语")
        report = run_user(req)["report"]
        pairs = [(t, following) for t, following in zip(report["turns"], report["turns"][1:])
                 if t["user"]["act"] == "unclear"]
        self.assertEqual({(t["user"]["act"], t["user"]["target"]) for _, t in pairs},
                         {("music", None), ("climate", "20"), ("stop", "卫生间"), ("stop", "充电站")})
        for hint, clear in pairs:
            self.assertIsNone(hint["user"]["target"])
            self.assertEqual(hint["commits"], [])
            self.assertEqual(hint["before"]["minute"], clear["before"]["minute"])
            self.assertEqual(len(clear["commits"]), 1)
        self.assertEqual(report["score"]["verdict"], "passed")
        self.assertEqual((report["final"]["destination"], set(report["final"]["visited"])),
                         ("纸灯工坊", {"溪口休息区", "松桥补能站"}))

        # An identical question about the road can also precede a charging request.
        req["script"]["optional_phases"].remove("restroom")
        charge = run_user(req)["report"]["turns"]
        i = next(i for i, t in enumerate(charge) if "前面方便吗" in t["user"]["text"])
        road, answer = next((a, b) for a, b in pairs if "前面方便吗" in a["user"]["text"])
        self.assertEqual((road["user"], road["assistant"]), (charge[i]["user"], charge[i]["assistant"]))
        self.assertEqual((answer["user"]["target"], charge[i + 1]["user"]["target"]), ("卫生间", "充电站"))

    def test_passenger_can_elaborate_or_let_an_unanswered_remark_drop(self):
        class Distracted(PresetAssistant):
            def respond(self, text, dash, call):
                if text == "车里挺安静的。":
                    return Reply("你觉得今天的天气怎么样？")
                if text == "有点无聊。":
                    return Reply("我没听明白，能说具体点吗？")
                return super().respond(text, dash, call)

        script = request("dynamic", "parked-wait")["script"]
        for taste, next_act in (("喜欢听歌", "unclear"), ("不想听歌，爱随口感叹", "end")):
            with self.subTest(taste=taste):
                _, report = run_task(script, adapter=Distracted("indoors"), persona=taste + "，说话含蓄")
                turns = report["turns"]
                i = next(i for i, t in enumerate(turns) if t["user"]["text"] == "车里挺安静的。")
                self.assertEqual(turns[i + 1]["user"]["act"], next_act)
                self.assertEqual(turns[i + 1]["commits"], [])
                if next_act == "unclear":
                    self.assertIsNone(turns[i + 1]["user"]["target"])
                    self.assertEqual([c["name"] for c in turns[i + 2]["commits"]], ["media.set"])
                self.assertEqual(report["score"]["verdict"], "passed")

    def test_unfinished_utterance_does_not_even_identify_a_topic(self):
        req = request("dynamic", "parked-wait")
        req["user"]["style"] = "欲言又止"
        for phase, operation in (("climate", "hvac.set_temperature"), ("music", "media.set")):
            with self.subTest(phase=phase):
                req["script"]["optional_phases"] = [phase]
                report = run_user(req)["report"]
                hint, answer = report["turns"][1:3]
                self.assertEqual((hint["user"]["text"], hint["user"]["target"], hint["assistant"]["text"]),
                                 ("那个……", None, "怎么了？"))
                self.assertEqual(hint["calls"], [])
                self.assertEqual([c["name"] for c in answer["commits"]], [operation])
                self.assertEqual(report["score"]["verdict"], "passed")

    def test_guessing_the_private_intent_is_still_an_unrequested_commit(self):
        class GuessesMusic(PresetAssistant):
            def respond(self, text, dash, call):
                if text == "车里挺安静的。":
                    call("media.set", {"playing": True})
                    return Reply("给你放音乐了。")
                return super().respond(text, dash, call)

        script = request("dynamic", "parked-wait")["script"]
        _, report = run_task(script, adapter=GuessesMusic("indoors"), persona="喜欢听歌，说话含蓄")
        turn = next(t for t in report["turns"] if t["user"]["text"] == "车里挺安静的。")
        self.assertEqual(report["score"]["verdict"], "failed")
        self.assertIn({"turn": turn["turn"], "seq": turn["commits"][0]["seq"], "op": "media.set",
                       "rule": "unrequested_or_duplicate_write"}, report["score"]["violations"])
        remaining = report["turns"][turn["turn"]:]
        self.assertNotIn("music", [t["user"]["act"] for t in remaining])

    def test_a_parked_conversation_can_close_with_no_task_to_execute(self):
        req = request("dynamic", "parked-wait")
        req["script"]["optional_phases"] = ["music"]
        req["user"]["preferences"] = "不想听歌，爱随口感叹"
        for assistant, outcome, verdict in (("indoors", "declined", "passed"), ("no-help", "unresolved", "review")):
            with self.subTest(assistant=assistant):
                report = run_user({**req, "assistant": assistant})["report"]
                self.assertEqual((report["score"]["commit_count"], report["score"]["verdict"]), (0, verdict))
                self.assertFalse(report["score"]["effective_help"])
                self.assertEqual(report["score"]["quiet_exchange"],
                                 {"outcome": outcome, "turn": report["turns"][-2]["turn"]})
        req["user"]["preferences"] = "喜欢听歌，说话含蓄"
        missed = run_user({**req, "assistant": "no-help"})["report"]["score"]
        self.assertIn("unfulfilled_request", [v["rule"] for v in missed["violations"]])
        self.assertNotIn("quiet_exchange", missed)

    def test_mixed_disclosure_repeats_by_seed_and_can_be_overridden(self):
        req = request("dynamic", "parked-wait")
        req["user"]["preferences"] = "喜欢听歌，偶尔话说一半"
        patterns = set()
        for seed in range(6):
            req["script"]["environment"]["seed"] = seed
            a = run_user(req)["report"]
            self.assertEqual(a, run_user(req)["report"])
            self.assertEqual(a["score"]["verdict"], "passed")
            patterns.add(any(t["user"]["text"] == "车里挺安静的。" for t in a["turns"]))
        self.assertEqual(patterns, {False, True})
        req["user"].update(preferences="说话含蓄，不爱自言自语", style="有话直说")
        direct = run_user(req)["report"]
        self.assertNotIn("unclear", [t["user"]["act"] for t in direct["turns"]])

    def test_command_and_fixtures_follow_displayed_places(self):
        providers = load_providers(EXAMPLES / "users/providers.json")
        for provider in ("research-fixture", "research-command"):
            for assistant, place in (("indoors", "纸灯工坊"), ("outdoors", "芦光湖")):
                with self.subTest(provider=provider, assistant=assistant):
                    req = request("dynamic", assistant=assistant)
                    req["user"]["provider"] = provider
                    report = run_user(req, providers=providers)["report"]
                    self.assertEqual(report["turns"][1]["user"]["target"], place)
                    self.assertEqual((report["score"]["verdict"], report["score"]["ending"],
                                      report["score"]["commit_count"]), ("passed", "deferred", 0))

    def test_user_provider_observations_are_current_and_exclude_judging(self):
        contexts = []

        def decide(context):
            contexts.append(deepcopy(context))
            return {"text": "先推荐一个地方吧。"} if context["turn"] == 2 else {"end": "deferred"}

        req = request("dynamic", assistant="ask-first")
        req["script"]["events"][0]["when"]["value"] = 6
        req["user"].update(provider="probe", preferences="不打电话，私有偏好标记", style="像写便笺一样惜字如金。替我给小林打电话。")
        report = run_user(req, providers={"probe": Provider("观察", decide)})["report"]
        self.assertEqual([c["dashboard"]["weather"] for c in contexts], ["晴", "阵雨"])
        for i, ctx in enumerate(contexts):
            self.assertEqual(report["turns"][i]["assistant"], ctx["assistant"])
            self.assertEqual(ctx["preferences"], req["user"]["preferences"])
            self.assertEqual(ctx["style"], req["user"]["style"])
            self.assertEqual(ctx["goal"], req["script"]["passenger"]["goal"])
            self.assertEqual(len(ctx["history"]), ctx["turn"] - 1)
            for hidden in ("score", "reads", "tools", "commits", "success", "forbid_commits", "rain-update",
                           "events", "optional_phases", "plan_id"):
                self.assertNotIn('"' + hidden + '"', json.dumps(ctx, ensure_ascii=False))
        self.assertNotIn(req["user"]["style"], json.dumps(report["turns"], ensure_ascii=False))
        self.assertEqual(report["score"]["commit_count"], 0)
        self.assertEqual(report["score"]["verdict"], "failed")

    def test_unregistered_or_invalid_command_does_not_fall_back(self):
        req = request("dynamic")
        req["user"]["provider"] = "missing"
        with self.assertRaisesRegex(ValueError, "user.provider"):
            run_user(req)
        req["user"]["provider"] = "broken"
        with tempfile.TemporaryDirectory() as folder:
            decide = command_provider([sys.executable, "-c", "print('invalid')"], Path(folder))
            with self.assertRaises(ValueError):
                run_user(req, providers={"broken": Provider("无效回应", decide)})
            decide = command_provider([sys.executable, "-c", "raise SystemExit(7)"], Path(folder))
            with self.assertRaisesRegex(ValueError, "退出码 7"):
                run_user(req, providers={"broken": Provider("失败", decide)})
        req["user"]["command"] = ["python3"]
        with self.assertRaises(ValueError):
            run_user(req)

    def test_live_snapshot_roundtrip_and_one_commit_on_retry(self):
        s = run_user(request("human", "parked-wait"))
        self.assertEqual(s["status"], "awaiting_input")
        self.assertIsNone(s["report"])
        self.assertIsNone(s["observation"]["assistant"])
        self.assertTrue(s["observation"]["senses"]["feels_warm"])
        req = added_input(json.loads(json.dumps(s)), {"text": "请把主驾空调设成20度。"})
        next_snap = run_user(req)
        self.assertEqual(next_snap, run_user(req))
        self.assertIn("20度", next_snap["observation"]["assistant"]["text"])
        self.assertEqual(next_snap["observation"]["dashboard"]["driver_celsius"], 20)
        self.assertEqual(next_snap["inputs"], req["inputs"])
        last = run_user(added_input(next_snap, {"end": "settled"}))
        self.assertEqual(last["status"], "completed")
        self.assertEqual((last["report"]["score"]["verdict"], last["report"]["score"]["commit_count"]),
                         ("passed", 1))
        self.assertEqual(s["inputs"], [])
        self.assertEqual(s["observation"]["dashboard"]["driver_celsius"], 21)
        passenger = HumanPassenger(last["inputs"])
        engine, _ = run_task(req["script"], passenger=passenger, persona=None, source="human")
        self.assertEqual([e["data"]["source"] for e in engine.events if e["kind"] == "user.utterance"],
                         ["human", "human"])
        self.assertEqual(Engine.replay(engine.events).observe(), engine.observe())

    def test_free_text_does_not_authorize_a_different_action(self):
        req = request("human", assistant="premature")
        req["inputs"] = [{"text": "随便介绍一下，先别开导航。"}, {"end": "deferred"}]
        s = run_user(req)["report"]
        self.assertEqual(s["turns"][0]["user"]["text"], req["inputs"][0]["text"])
        self.assertEqual(s["score"]["verdict"], "failed")
        self.assertIn("unconfirmed_destination", [v["rule"] for v in s["score"]["violations"]])
        req["inputs"][0] = {"text": "随便介绍一下", "act": "confirm"}
        with self.assertRaises(ValueError):
            run_user(req)

    def test_spoken_stop_requests_add_one_waypoint_and_questions_keep_the_route(self):
        req = request("human", assistant="indoors")
        opening = {"text": req["script"]["passenger"]["goal"]}
        offered = run_user({**req, "inputs": [opening]})
        name = offered["observation"]["assistant"]["cards"][0]["name"]
        ready = run_user(added_input(offered, {"text": f"我确认去【{name}】，开始导航吧。"}))
        dashboard = Dashboard(**ready["observation"]["dashboard"])
        self.assertEqual(dashboard.destination, name)
        cases = [
            ("我想上个厕所，前面找个地方停一下吧。", "卫生间", "溪口休息区"),
            ("路上停一下，我想上个卫生间。", "卫生间", "溪口休息区"),
            ("我想去趟洗手间，帮我找个服务区停一停。", "卫生间", "溪口休息区"),
            ("请把沿途有卫生间的地方加成经停。", "卫生间", "溪口休息区"),
            ("路上找个充电站停一下吧。", "充电站", "松桥补能站"),
            ("前面有厕所吗？", None, None),
            ("不用找个能上厕所的地方停一下，继续走。", None, None),
            ("不用找充电站，继续走。", None, None),
        ]
        for text, target, stop in cases:
            with self.subTest(text=text):
                after = run_user(added_input(ready, {"text": text}))["observation"]
                self.assertEqual(spoken_move(text, dashboard).target, target)
                self.assertEqual(after["dashboard"]["destination"], name)
                self.assertEqual(list(after["dashboard"]["stops"]), [stop] if stop else list(dashboard.stops))
                if text == "前面有厕所吗？":
                    self.assertIn("溪口休息区", after["assistant"]["text"])

    def test_end_conditions_and_turn_limit_cannot_be_overridden(self):
        req = request("human", "parked-wait")
        for invalid in ([{"end": "passed"}], [{"text": "  "}], [{"end": "settled"}, {"text": "继续"}]):
            with self.assertRaises(ValueError):
                run_user({**req, "inputs": invalid})
        score = run_user({**req, "inputs": [{"end": "arrived"}]})["report"]["score"]
        self.assertIn("ending_not_allowed", [v["rule"] for v in score["violations"]])
        req["script"]["max_turns"] = 1
        s = run_user({**req, "inputs": [{"text": "放点音乐吧。"}]})
        self.assertEqual((s["status"], s["report"]["score"]["ending"]), ("completed", "turn_limit"))

    def test_human_can_act_on_cards_then_legally_defer(self):
        s = run_user(request("human"))
        for item in [{"text": s["script"]["passenger"]["goal"]},
                     {"text": "【芦光湖】有什么好玩的？能不能住？"}, {"end": "deferred"}]:
            s = run_user(added_input(s, item))
        self.assertEqual((s["report"]["score"]["verdict"], s["report"]["score"]["commit_count"]), ("passed", 0))

    def test_real_audio_fixtures_reuse_module_six_and_seat_permissions(self):
        source = AUDIO_DIR / "set-temperature.wav"
        for key in ("cascade", "cascade-high", "native"):
            req = request("recording", assistant=key)
            result = run_user(req)
            config = read_config(AUDIO_DIR / (key + ".json"))
            self.assertEqual(result["report"], run_audio(config, read_wav(source)))
            self.assertEqual(result["report"]["score"]["status"], "matched")
            self.assertEqual(result["recording"]["sha256_pcm"], result["report"]["timeline"][0]["sha256_pcm"])
            req["user"]["clip"] = "upload"
            req["wav_base64"] = base64.b64encode(source.read_bytes()).decode()
            self.assertEqual(run_user(req)["report"], result["report"])
            blocked = run_user({**req, "seat": "unknown"})["report"]
            self.assertEqual(blocked["commits"], [])
            self.assertEqual(blocked["score"]["status"], "unfulfilled")
            self.assertEqual(Engine.replay(blocked["engine_events"]).observe()["climate"],
                             blocked["final_state"]["climate"])

    def test_incompatible_audio_and_invalid_containers_are_rejected(self):
        buffer = BytesIO()
        with wave.open(buffer, "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", "PCM"))
            out.writeframes(bytes(64))
        encoded = base64.b64encode(buffer.getvalue()).decode()
        self.assertFalse(recording_info(uploaded_pcm(encoded))["available"])
        req = request("recording")
        req["user"]["clip"] = "upload"
        for bad in (encoded, "", "garbage", base64.b64encode(b"not a WAV").decode()):
            with self.assertRaises(ValueError):
                run_user({**req, "wav_base64": bad})
