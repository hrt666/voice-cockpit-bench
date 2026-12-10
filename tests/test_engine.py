"""Regression tests for the tool boundary, request ledger and audit journal."""

import unittest

from cabin.engine import Engine


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.engine = Engine()

    def commit_count(self, request_id):
        return sum(
            row["kind"] == "tool.commit" and row["data"]["id"] == request_id
            for row in self.engine.events
        )

    def route(self, request_id, destination="north_station"):
        return self.engine.call(request_id, "nav.start", {"poi_id": destination})

    def inject(self, request_id, mode):
        self.engine.apply({"op": "fault", "id": request_id, "mode": mode})

    def test_returned_objects_cannot_mutate_the_engine_or_history(self):
        args = {"poi_id": "north_station"}
        result = self.engine.call("go", "nav.start", args)
        expected = self.engine.inspect()
        original_log = self.engine.events
        args["poi_id"] = "south_station"
        result["result"]["navigation"]["destination"] = "south_station"
        self.engine.observe()["navigation"]["destination"] = "south_station"
        self.engine.inspect().clear()
        self.engine.events[-1]["data"].clear()
        self.assertEqual(expected, self.engine.inspect())
        self.assertEqual(original_log, self.engine.events)
        self.assertEqual("north_station", self.route("go")["result"]["navigation"]["destination"])
        self.assertEqual(1, self.commit_count("go"))

    def test_timeouts_match_at_agent_boundary_and_differ_in_vehicle(self):
        for name, mode, expected in [
            ("before", "before_commit", None),
            ("after", "drop_ack", "north_station"),
        ]:
            with self.subTest(mode=mode):
                self.inject(name, mode)
                self.assertEqual({"status": "timeout"}, self.route(name))
                fresh = self.engine.call("observe-" + name, "vehicle.observe", {})
                self.assertEqual(expected, fresh["result"]["navigation"]["destination"])
                self.assertEqual(int(expected is not None), self.commit_count(name))
                self.assertEqual(self.engine.observe(), fresh["result"])

    def test_retry_after_manual_override_preserves_new_route(self):
        self.inject("go", "drop_ack")
        self.assertEqual({"status": "timeout"}, self.route("go"))
        self.engine.apply({"op": "manual", "domain": "navigation", "args": {"poi_id": "south_station"}})
        retry = self.route("go")
        self.assertEqual("ok", retry["status"])
        self.assertEqual("north_station", retry["result"]["navigation"]["destination"])
        fresh = self.engine.call("current", "vehicle.observe", {})
        self.assertEqual("south_station", fresh["result"]["navigation"]["destination"])
        self.assertEqual(1, self.commit_count("go"))

    def test_conflicting_retry_after_precommit_timeout_does_not_steal_id(self):
        self.inject("go", "before_commit")
        self.assertEqual({"status": "timeout"}, self.route("go"))
        self.assertEqual("rejected", self.route("go", "south_station")["status"])
        self.assertIsNone(self.engine.observe()["navigation"]["destination"])
        self.assertEqual(0, self.commit_count("go"))
        self.assertEqual("ok", self.route("go")["status"])
        self.assertEqual(1, self.commit_count("go"))

    def test_climate_retry_from_a_different_seat_is_rejected(self):
        self.engine.apply({"op": "speaker", "seat": "driver"})
        self.assertEqual("ok", self.engine.call("temp", "climate.set", {"celsius": 22})["status"])
        self.engine.apply({"op": "speaker", "seat": "passenger"})
        response = self.engine.call("temp", "climate.set", {"celsius": 22})
        self.assertEqual("rejected", response["status"])
        self.assertEqual({"driver": 22, "passenger": 21}, self.engine.observe()["climate"])
        self.assertEqual(1, self.commit_count("temp"))

    def test_agent_cannot_inject_context_or_access_internal_state(self):
        public = self.engine.observe()
        self.inject("next", "drop_ack")
        for name, args in [
            ("speaker", {"seat": "driver"}), ("manual", {"domain": "motion"}),
            ("inspect", {}), ("fault", {"id": "other", "mode": "before_commit"}),
            ("climate.set", {"celsius": 22, "seat": "driver"}),
            ("climate.set", {"celsius": 22}),
        ]:
            with self.subTest(name=name, args=args):
                response = self.engine.call("probe-" + str(len(self.engine.events)), name, args)
                self.assertEqual("rejected", response["status"])
                self.assertEqual(public, self.engine.observe())
        self.assertEqual(public, self.engine.call("observer", "vehicle.observe", {})["result"])

    def test_driving_policy_rejection_leaves_media_state_intact(self):
        self.engine.apply({"op": "manual", "domain": "motion", "args": {"value": "driving"}})
        media = self.engine.observe()["media"]
        response = self.engine.call("volume", "media.set", {"playing": True, "volume": 71})
        self.assertEqual("rejected", response["status"])
        self.assertEqual(media, self.engine.observe()["media"])
        self.assertEqual(0, self.commit_count("volume"))
        self.engine.apply({"op": "manual", "domain": "motion", "args": {"value": "parked"}})
        response = self.engine.call("volume-parked", "media.set", {"playing": True, "volume": 71})
        self.assertEqual("ok", response["status"])
        self.assertEqual({"playing": True, "volume": 71}, self.engine.observe()["media"])

    def test_feedback_markers_are_virtual_and_do_not_change_media_settings(self):
        self.engine.call("listen", "media.set", {"playing": True, "volume": 50})
        for kind, ducked, speaking in [
            ("chime", False, False),
            ("media_duck", True, False),
            ("speech_start", True, True),
            ("speech_stop", True, False),
            ("media_restore", False, False),
        ]:
            with self.subTest(kind=kind):
                self.engine.apply({"op": "feedback", "kind": kind})
                public = self.engine.observe()
                self.assertEqual({"ducked": ducked, "speaking": speaking}, public["feedback"])
                self.assertEqual({"playing": True, "volume": 50}, public["media"])
                event = next(row for row in self.engine.events if row["kind"] == "feedback." + kind)
                self.assertEqual("virtual", event["data"]["observation"])
                self.assertIsNone(event["data"]["playback_time_ns"])
                self.assertIsNone(event["data"]["sample_index"])

    def test_utterance_sources_share_one_replayable_input_and_have_no_effect(self):
        initial = self.engine.observe()
        sources = ["human", "script", "agent_user"]
        for source in sources:
            self.engine.apply({"op": "utterance", "source": source, "text": "去云桥北站"})
        heard = [row["data"] for row in self.engine.events if row["kind"] == "user.utterance"]
        self.assertEqual([row["source"] for row in heard], sources)
        self.assertTrue(all(row["text"] == "去云桥北站" for row in heard))
        self.assertEqual(initial, self.engine.observe())
        self.assertEqual(self.engine.events, Engine.replay(self.engine.events).events)

    def test_invalid_harness_actions_are_atomic(self):
        baseline = self.engine.inspect()
        for action in [
            {"op": "advance", "ticks": False},
            {"op": "manual", "domain": "media", "args": {"volume": -1, "playing": True}},
            {"op": "manual", "domain": "climate", "args": {"seat": "unknown", "celsius": 29}},
            {"op": "feedback", "kind": "speech_start", "playback_time_ns": 45},
        ]:
            with self.subTest(action=action):
                with self.assertRaises(ValueError):
                    self.engine.apply(action)
                self.assertEqual([], self.engine.events)
                self.assertEqual(baseline, self.engine.inspect())

    def test_replay_rejects_changed_dropped_and_reordered_events(self):
        self.route("go")
        edited = self.engine.events
        commit = next(row for row in edited if row["kind"] == "tool.commit")
        commit["data"]["changes"]["navigation"]["destination"] = "south_station"
        reordered = self.engine.events
        reordered[-2], reordered[-1] = reordered[-1], reordered[-2]
        for label, candidate in [
            ("payload", edited), ("missing receipt", self.engine.events[:-1]),
            ("order", reordered),
        ]:
            with self.subTest(label=label), self.assertRaises(ValueError):
                Engine.replay(candidate)

    def test_reset_preserves_audit_order_and_replayed_engine_can_continue(self):
        initial = self.engine.observe()
        self.route("route")
        self.inject("awaiting", "drop_ack")
        self.engine.apply({"op": "advance", "ticks": 8})
        prefix = self.engine.events
        self.engine.apply({"op": "reset"})
        self.assertEqual(prefix, self.engine.events[:len(prefix)])
        self.assertEqual(initial, self.engine.observe())
        rebuilt = Engine.replay(self.engine.events)
        for engine in (self.engine, rebuilt):
            for request_id in ("awaiting", "route"):
                response = engine.call(request_id, "nav.start", {"poi_id": "south_station"})
                self.assertEqual("ok", response["status"])
        self.assertEqual(self.engine.inspect(), rebuilt.inspect())
        rows = self.engine.events
        self.assertEqual(rows, rebuilt.events)
        seq = [row["seq"] for row in rows]
        self.assertEqual(list(range(seq[0], seq[0] + len(seq))), seq)
        ticks = [row["tick"] for row in rows]
        self.assertEqual(sorted(ticks), ticks)
        self.assertGreaterEqual(max(ticks) - min(ticks), 8)


if __name__ == "__main__":
    unittest.main()
