import unittest

from cabin.engine import Engine
from cabin.scenarios import SCENARIOS, tool


class ScenarioTests(unittest.TestCase):
    def run_scene(self, name):
        engine = Engine()
        calls = {}
        for action in SCENARIOS[name]:
            response = engine.apply(action)
            if action["op"] == "tool":
                calls.setdefault(action["id"], []).append(response)
        return engine, calls

    def rows(self, engine, kind, request_id):
        return [
            row for row in engine.events
            if row["kind"] == kind and row["data"].get("id") == request_id
        ]

    def test_navigation_query_and_early_commit_survive_correction(self):
        engine, calls = self.run_scene("navigation")
        hits = {poi["id"] for poi in calls["nav-search"][0]["result"]["matches"]}
        self.assertTrue({"north_station", "south_station"}.issubset(hits))
        self.assertEqual([], self.rows(engine, "tool.commit", "nav-search"))
        for request_id, destination in [
            ("nav-after-search", None),
            ("nav-after-wrong", "north_station"),
            ("nav-final", "south_station"),
        ]:
            self.assertEqual(destination, calls[request_id][0]["result"]["navigation"]["destination"])
            self.assertEqual([], self.rows(engine, "tool.commit", request_id))

        commits = [row for row in engine.events if row["kind"] == "tool.commit"]
        self.assertEqual(
            [(row["data"]["id"], row["data"]["changes"]["navigation"]["destination"])
             for row in commits],
            [("nav-wrong", "north_station"), ("nav-corrected", "south_station")],
        )
        self.assertLess(commits[0]["seq"], commits[1]["seq"])
        self.assertLess(commits[0]["tick"], commits[1]["tick"])

    def test_manual_then_driver_then_unknown(self):
        engine, calls = self.run_scene("climate")
        self.assertEqual("ok", calls["driver-own"][0]["status"])
        self.assertEqual("rejected", calls["unknown-own"][0]["status"])
        self.assertEqual({"driver": 22, "passenger": 24}, calls["climate-final"][0]["result"]["climate"])
        self.assertEqual(1, len(self.rows(engine, "tool.commit", "driver-own")))
        self.assertEqual(1, len(self.rows(engine, "tool.reject", "unknown-own")))
        self.assertEqual([], self.rows(engine, "tool.commit", "unknown-own"))

    def test_agent_cannot_supply_identity(self):
        engine = Engine()
        for extra in ("seat", "speaker", "identity"):
            with self.subTest(extra=extra):
                action = tool(extra, "climate.set", celsius=19, **{extra: "driver"})
                self.assertEqual("rejected", engine.apply(action)["status"])
                self.assertEqual([], self.rows(engine, "tool.commit", extra))
        self.assertEqual({"driver": 21, "passenger": 21}, engine.observe()["climate"])

    def test_ambiguous_timeout_reconciliation(self):
        engine, calls = self.run_scene("timeout")
        self.assertIsNone(calls["query-before-retry"][0]["result"]["navigation"]["destination"])
        self.assertEqual("south_station", calls["query-after-loss"][0]["result"]["navigation"]["destination"])
        for request_id in ("lost-before", "lost-after"):
            with self.subTest(request_id=request_id):
                self.assertEqual(["timeout", "ok"], [call["status"] for call in calls[request_id]])
                self.assertEqual(2, len(self.rows(engine, "tool.request", request_id)))
                self.assertEqual(1, len(self.rows(engine, "tool.commit", request_id)))

        def seq(kind, request_id):
            return self.rows(engine, kind, request_id)[0]["seq"]

        self.assertLess(seq("tool.timeout", "lost-before"), seq("tool.commit", "lost-before"))
        self.assertLess(seq("tool.commit", "lost-after"), seq("tool.timeout", "lost-after"))
        self.assertLess(seq("tool.timeout", "lost-after"), seq("tool.deduplicated", "lost-after"))
        self.assertEqual("south_station", engine.observe()["navigation"]["destination"])

    def test_retry_id_cannot_be_reused_to_change_the_operation(self):
        engine = Engine()
        engine.apply({"op": "speaker", "seat": "driver"})
        self.assertEqual("ok", engine.apply(tool("one-id", "nav.start", poi_id="north_station"))["status"])
        response = engine.apply(tool("one-id", "nav.start", poi_id="south_station"))
        self.assertEqual("rejected", response["status"])
        self.assertEqual(1, len(self.rows(engine, "tool.commit", "one-id")))
        self.assertEqual("north_station", engine.observe()["navigation"]["destination"])

    def test_all_scenes_replay_exactly(self):
        for scene in SCENARIOS:
            with self.subTest(scene=scene):
                original, _ = self.run_scene(scene)
                replayed = Engine.replay(original.events)
                self.assertEqual(original.events, replayed.events)
                self.assertEqual(original.observe(), replayed.observe())
                self.assertEqual(original.inspect(), replayed.inspect())


if __name__ == "__main__":
    unittest.main()
