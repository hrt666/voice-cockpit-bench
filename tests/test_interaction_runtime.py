"""Causal scheduling, accepted results and replay of real fixture effects."""

import json
import unittest
from copy import deepcopy
from pathlib import Path

from cabin.engine import Engine
from cabin.interaction import run_interaction, verify_replay
from cabin.interaction.scheduler import Clock, Journal, Tasks

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "tasks"


class ClockTests(unittest.TestCase):
    def test_delayed_reads_return_but_only_current_revision_may_publish(self):
        clock = Clock()
        journal = Journal(clock)
        tasks = Tasks(clock, journal)
        accepted = []
        def send(label, latency, cause):
            def fetch(job, started):
                return {"matches": [{"id": label}]}
            def deliver(job, arrived, result):
                accepted.append((job.revision, result))
                return result
            tasks.submit("search", "food", "lookup", {}, latency, cause, deliver, fetch=fetch)
        root = journal.emit("interaction.started")
        send("old", 70, root)
        clock.later(5, send, "new", 5, root, input_event=True)
        clock.drain()
        self.assertEqual(accepted, [(2, {"matches": [{"id": "new"}]})])
        old = next(e for e in journal.rows if e["kind"] == "task.stale")["data"]
        self.assertEqual(old["received_result"]["matches"], [{"id": "old"}])
        self.assertEqual(old["visible_candidate_ids"], ["new"])
        self.assertEqual(old["virtual_ms"], 70)
        self.assertEqual(tasks.candidates, {"food": ["new"]})


@unittest.skipUnless((EXAMPLES / "task-08.json").exists(), "需要模块 1–4 的集成剧本和适配器")
class InteractionTests(unittest.TestCase):
    def report(self, case, assistant="outdoors"):
        script = json.loads((EXAMPLES / f"task-{case:02}.json").read_text())
        spec = {"mode": "dynamic", "provider": "rules"}
        result = run_interaction(script, user=spec, assistant=assistant)
        result["config"] = {"user": {"spec": spec}, "assistant": {"id": assistant}, "scenario": {"script": script}}
        return result

    def test_passenger_observes_consumed_items_and_queue_but_never_unpublished_results(self):
        from cabin.interaction.runtime import Session
        script = json.loads((EXAMPLES / "task-04.json").read_text())
        session = Session(script, {"mode": "dynamic"}, "outdoors", None, 0)
        session.run()
        self.assertIn("task.result_ready", {r["kind"] for r in session.journal.rows})
        for row in session.passenger_timeline:
            self.assertNotIn(row["kind"], {"task.result_ready", "task.result_received", "candidates.published", "tool.commit"})
            self.assertFalse({"result", "args", "acceptance", "forbidden", "setup"} & row["data"].keys())
        movie = self.report(8)
        turn = next(e for e in movie["timeline"] if e["kind"] == "user.utterance" and
                    e["data"]["step_id"] == "this-film")
        self.assertNotIn("from", turn["data"]["actions"][0]["args"]["ref"])

    def test_preloaded_music_is_paused_and_next_produces_a_user_commit(self):
        result = self.report(1)
        self.assertEqual(result["initial_state"]["player"]["item_id"], "tao_simple")
        self.assertFalse(result["initial_state"]["media"]["playing"])
        initial = [e for e in result["engine_events"] if e["kind"] == "environment.journey_media_queue"]
        self.assertEqual(len(initial), 1)
        self.assertNotIn("media.play", [c["name"] for c in result["commits"]])
        next_commit, = [c for c in result["commits"] if c["name"] == "media.next"]
        self.assertEqual(next_commit["before"]["player"]["item_id"], "tao_simple")
        self.assertEqual(next_commit["changes"]["player"]["item_id"], "tao_friend")

    def test_overview_and_zoom_are_separate_pending_commands(self):
        script = json.loads((EXAMPLES / "task-01.json").read_text())
        script["environment"]["seed"] = 15
        for preset in ("tao_simple", None):
            with self.subTest(preset=preset):
                setup = script["interaction"]["fixture"]["setup"]
                if preset:
                    setup["media_item"] = preset
                else:
                    setup.pop("media_item", None)
                run = run_interaction(script, user={"mode": "dynamic"})
                maps = [c for c in run["commits"] if c["name"].startswith("map.")]
                self.assertEqual([c["name"] for c in maps], ["map.set_view", "map.zoom"])
                self.assertEqual(run["final_state"]["map_view"], {"mode": "overview", "zoom": 13})

    def test_late_payload_cannot_replace_filtered_candidates(self):
        result = self.report(4)
        rows = result["timeline"]
        latest, = [e for e in rows if e["kind"] == "candidates.published"]
        stale = [e for e in rows if e["kind"] == "task.stale"]
        shown = latest["data"]["items"]
        self.assertTrue(shown and all(i["rating"] >= 4.5 and i["local_specialty"]
                                      and 200 < i["price_per_person"] <= 400 for i in shown))
        self.assertGreaterEqual(len(stale), 2)
        self.assertTrue(all(e["order"] > latest["order"] for e in stale))
        self.assertTrue(any(i["price_per_person"] <= 200 or i["price_per_person"] > 400
                            for e in stale for i in e["data"]["received_result"]["matches"]))
        ids = latest["data"]["candidate_ids"]
        self.assertEqual(rows[-1]["data"]["visible_candidates"]["food"], ids)
        self.assertTrue(all(e["data"]["visible_candidate_ids"] == ids for e in stale))
        rejected = {e["data"]["request_id"] for e in stale}
        self.assertFalse(any(e["kind"] == "tool.commit" and e["data"].get("request_id") in rejected for e in rows))
        self.assertTrue(verify_replay(result)["matches"])
        tampered = deepcopy(result)
        next(e for e in tampered["timeline"] if e["kind"] == "task.stale")["data"]["accepted"] = True
        self.assertFalse(verify_replay(tampered)["matches"])

    def test_partial_cancellation_keeps_hvac_and_engine_log_replays(self):
        for assistant, target in (("outdoors", 23), ("premature", 21)):
            run = self.report(7, assistant)
            self.assertEqual(run["final_state"]["climate"]["driver"], target)
            self.assertEqual(Engine.replay(run["engine_events"]).inspect()["state"], run["final_state"])
            self.assertFalse(run["unmet_steps"])

    def test_barge_in_after_first_title_mid_pcm_segment_and_resume_at_identical_cursor(self):
        result = self.report(8)
        rows = result["timeline"]
        user, = [e for e in rows if e["kind"] == "user.utterance" and e["data"]["step_id"] == "this-film"]
        pause, = [e for e in rows if e["kind"] == "speech.interrupted"]
        resume, = [e for e in rows if e["kind"] == "speech.resumed"]
        pid = pause["data"]["playback_id"]
        heard = [e for e in rows if e["kind"] == "speech.segment" and e["data"]["playback_id"] == pid]
        reference = next(e for e in rows if e["kind"] == "reference.resolved" and e["data"]["step_id"] == "this-film")
        before = [e for e in heard if e["order"] < user["order"] and e["data"]["item_id"]]
        self.assertEqual([e["order"] for e in before], [reference["data"]["segment_order"]])
        self.assertEqual(before[0]["data"]["item_id"], reference["data"]["item_id"])
        self.assertEqual(pause["data"]["cursor"]["sample_offset"], 160)
        self.assertEqual(pause["data"]["cursor"]["consumed_samples"], 480)
        self.assertIsNone(heard[1]["data"]["item_id"])  # Partially heard introduction still belongs to film A.
        self.assertGreater(heard[1]["order"], resume["order"])
        self.assertEqual(heard[2]["data"]["ordinal"], 3)
        self.assertEqual(pause["data"]["cursor"], resume["data"]["cursor"])
        self.assertLess(user["order"], pause["order"])
        self.assertTrue(all(e["order"] < pause["order"] or e["order"] > resume["order"] for e in heard))
        self.assertTrue(any(e["order"] > resume["order"] and e["data"]["item_id"] for e in heard))
        for e in heard:
            raw = rows[e["data"]["adapter_order"] - 1]
            self.assertEqual(raw["kind"], "playback.segment_heard")
            self.assertEqual(raw["data"]["cursor"], e["data"]["cursor"])
        self.assertTrue(verify_replay(result)["matches"])
        bad = self.report(8, "premature")
        wrong = next(e for e in bad["timeline"] if e["kind"] == "reference.resolved")
        self.assertIsNone(wrong["data"]["segment_order"])
        self.assertNotEqual(before[0]["data"]["item_id"], wrong["data"]["item_id"])
