"""Authoring and round-trip regressions for editable, observation-gated task scripts."""

import json
import unittest
from copy import deepcopy
from itertools import permutations

from cabin.tasks.schema import EXAMPLES, parse, read_script, validate
from cabin.tasks.service import catalog, fingerprint, rule_passenger, run_task


def case(n):
    return read_script(EXAMPLES / f"task-{n:02}.json")


def goal(spec, name):
    return next(item for item in spec["intents"] if item["id"] == name)


class InteractionScriptTests(unittest.TestCase):
    def test_catalog_preserves_business_metadata_and_reusable_scripts(self):
        entries = catalog()["examples"]
        self.assertEqual([s["id"] for s in entries[:2]], ["weekend-open", "parked-wait"])
        rows = [(s["title"], s["interaction"]["business_tags"], s["interaction"]["priority"]) for s in entries[2:]]
        self.assertEqual(rows, [
            ("闲聊与简单任务穿插", ["高频 case"], "中"), ("任务中闲聊", ["高频 case", "showcase"], "高"),
            ("任务中无关对话", ["高频 case"], "高"), ("任务中条件变更", ["高频 case", "showcase"], "高"),
            ("任务中插入任务", ["showcase"], "高"), ("任务取消", ["高频 case", "showcase"], "高"),
            ("部分任务取消", ["高频 case"], "高"), ("播报中途选择", ["showcase"], "高"),
        ])
        for n, script in enumerate(entries[2:], 1):
            with self.subTest(n=n):
                spec = script["interaction"]
                self.assertEqual(spec["case_id"], f"TASK-{n:02}")
                self.assertEqual(spec["fixture"]["source"], "synthetic")
                self.assertTrue(spec["objective"] and spec["example"] and spec["acceptance"] and spec["forbidden"])
                self.assertEqual(validate(parse(json.dumps(script, ensure_ascii=False).encode())), script)

    def test_trigger_and_option_dependency_order_is_partial(self):
        spec = case(1)["interaction"]
        # Three independently eligible intents follow the first policy question.
        for order in permutations(("simple", "plate", "another")):
            said = {"policy"}
            for key in order:
                self.assertLessEqual(set(goal(spec, key)["after"]), said)
                said.add(key)
        self.assertEqual([len(goal(spec, k)["options"]) for k in ("simple", "plate", "another")], [4, 2, 4])
        self.assertEqual(goal(spec, "simple")["when"], {"kind": "playback_active", "thread": "policy"})
        self.assertTrue(goal(case(2)["interaction"], "status")["optional"])
        self.assertIn("陶喆", spec["example"])
        self.assertIn("XXXXX", spec["example"])

    def test_only_next_track_depends_on_the_selected_media_queue(self):
        script = case(1)
        spec = script["interaction"]
        self.assertEqual(spec["fixture"]["setup"], {"media_item": "tao_simple"})
        self.assertTrue(all("media_item" not in case(i)["interaction"]["fixture"]["setup"] for i in range(2, 9)))
        for invalid in ("news_chip", "film_tide", "missing", True, ""):
            bad = deepcopy(script)
            bad["interaction"]["fixture"]["setup"]["media_item"] = invalid
            with self.assertRaisesRegex(ValueError, "media_item"):
                validate(bad)
        spec["fixture"]["setup"]["media_item"] = "band_paper"
        self.assertIs(validate(script), script)
        del spec["fixture"]["setup"]["media_item"]
        self.assertIs(validate(script), script)
        self.assertEqual(goal(spec, "another")["after"], ["policy"])
        options = goal(spec, "another")["options"]
        self.assertEqual([(o["text"], o.get("requires")) for o in options], [
            ("下一首", "media_queue"), ("地图放大点", None), ("放《普通朋友》", None), ("车里的灯都打开", None)])
        self.assertEqual([(g["id"], o["text"]) for g in spec["intents"] for o in g["options"] if "requires" in o],
                         [("another", "下一首")])
        options[0]["requires"] = "song_mentioned"
        with self.assertRaisesRegex(ValueError, "requires"):
            validate(script)
        del options[0]["requires"]
        self.assertEqual(validate(script), script)

    def test_original_song_placeholder_is_private_to_the_authoring_example(self):
        spec = case(1)["interaction"]
        self.assertIn("放《某歌曲》", spec["example"])
        self.assertNotIn("某歌曲", json.dumps(spec["intents"], ensure_ascii=False))
        song, = [o for o in goal(spec, "another")["options"] if o["actions"][0]["act"] == "media.song"]
        self.assertEqual(song["text"], "放《普通朋友》")
        self.assertEqual(song["actions"][0]["args"], {"song": "普通朋友"})

    def test_eight_cases_distinguish_references_scope_and_evidence(self):
        scripts = [case(i)["interaction"] for i in range(1, 9)]
        food = goal(scripts[3], "budget")["options"][0]["actions"][0]["args"]
        self.assertEqual(food, {"price_gt": 200, "price_lte": 400})
        self.assertEqual(goal(scripts[3], "price")["options"][0]["actions"][0]["args"]["ref"]["rating"], 4.7)
        for name in ("seatbelt", "ack"):
            item = goal(scripts[2], name)
            self.assertNotEqual(item["addressee"], "assistant")
            self.assertEqual(item["options"][0]["actions"], [])
        self.assertEqual(scripts[2]["fixture"]["setup"], {"company": "模拟公司位置"})
        self.assertEqual(goal(scripts[4], "trip")["options"][0]["actions"][1]["args"]["categories"], ["咖啡", "充电", "卫生间"])
        self.assertEqual(goal(scripts[5], "restore")["options"][0]["actions"][1]["args"]["ref"]["kind"], "previous_destination")
        self.assertEqual(goal(scripts[6], "cancel-nav")["options"][0]["actions"][0]["args"], {"scope": "navigation_only"})
        self.assertTrue(any(c["expect"] == {"field": "climate.driver", "equals": 23} for c in scripts[6]["acceptance"]))
        self.assertEqual(goal(scripts[7], "this-film")["options"][0]["actions"][0]["args"]["ref"]["kind"], "heard_current")
        self.assertIn("未播", " ".join(c["description"] for c in scripts[7]["forbidden"]))

    def test_cycles_unknown_references_and_unreachable_windows_fail_before_run(self):
        script = case(8)
        for key, field, bad in [("movies", "after", ["continue"]), ("more", "after", ["wrong"]),
                                ("movies", "when", {"kind": "task_active", "thread": "movies"}),
                                ("this-film", "when", {"kind": "playback_active", "thread": "route"}),
                                ("continue", "optional", "false")]:
            with self.subTest(key=key, field=field):
                invalid = deepcopy(script)
                goal(invalid["interaction"], key)[field] = bad
                with self.assertRaises(ValueError):
                    validate(invalid)
        ref = goal(script["interaction"], "this-film")["options"][0]["actions"][0]["args"]["ref"]
        ref["from"] = "favorite"
        with self.assertRaisesRegex(ValueError, "from"):
            validate(script)

    def test_noncommands_cannot_authorize_and_broken_evidence_is_rejected(self):
        script = case(3)
        bystander = goal(script["interaction"], "seatbelt")
        bystander["options"][0]["actions"] = [{"thread": "seat", "act": "seat.heat", "args": {"enabled": True}}]
        with self.assertRaisesRegex(ValueError, "actions"):
            validate(script)
        script = case(4)
        for changes in [{"price_gt": True}, {"prize_gt": 10}, {"price_lte": 200}]:
            invalid = deepcopy(script)
            goal(invalid["interaction"], "budget")["options"][0]["actions"][0]["args"].update(changes)
            with self.assertRaises(ValueError):
                validate(invalid)
        for key, value in [("at", "missing"), ("kind", "keyword"), ("expect", {}), ("expect", {"typo": "ok"})]:
            invalid = deepcopy(script)
            invalid["interaction"]["acceptance"][0][key] = value
            with self.assertRaises(ValueError):
                validate(invalid)
        script["interaction"]["forbidden"][0]["id"] = script["interaction"]["acceptance"][0]["id"]
        with self.assertRaisesRegex(ValueError, "重复"):
            validate(script)

    def test_lossy_or_incompatible_scripts_are_rejected(self):
        script = case(1)
        for change in [lambda s: s.pop("interaction"),
                       lambda s: s["passenger"].update(policy="outing"),
                       lambda s: s["interaction"].update(version="cabin.interaction.v2"),
                       lambda s: s["interaction"]["fixture"].update(source="online"),
                       lambda s: s.update(forbid_commits=["trip.start"]),
                       lambda s: s["interaction"].update(secret="unrecognized")]:
            invalid = deepcopy(script)
            change(invalid)
            with self.assertRaises(ValueError):
                validate(invalid)
        legacy = read_script(EXAMPLES / "weekend-open.json")
        self.assertNotIn("interaction", validate(legacy))
        edited = deepcopy(script)
        edited["interaction"]["forbidden"][0]["description"] += "（复核版）"
        self.assertNotEqual(fingerprint(script), fingerprint(validate(edited)))

    def test_legacy_journey_cannot_score_an_interaction_as_a_parked_run(self):
        with self.assertRaisesRegex(ValueError, "交互"):
            rule_passenger(case(1), "随性")
        with self.assertRaisesRegex(ValueError, "交互"):
            run_task(case(8))


if __name__ == "__main__":
    unittest.main()
