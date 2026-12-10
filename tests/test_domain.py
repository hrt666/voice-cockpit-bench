"""Public cabin domain contracts, independent from the scripted demos."""

import unittest

from cabin.domain import DomainError, POIS, TOOLS, initial_state, public, resolve_manual, resolve_tool
from cabin.engine import Engine


class DomainTests(unittest.TestCase):
    def setUp(self):
        self.state = initial_state()

    def test_fixed_poi_search_then_start_and_cancel(self):
        queries = {
            "": list(POIS),
            "站": ["north_station", "south_station"],
            "  NORTH_Sta  ": ["north_station"],
            "不存在的地点": [],
        }
        for query, ids in queries.items():
            with self.subTest(query=query):
                changes, result = resolve_tool("nav.search", {"query": query}, self.state, "unknown")
                self.assertEqual({}, changes)
                self.assertEqual([{"id": item, "name": POIS[item]} for item in ids], result["matches"])
        self.assertIsNone(self.state["navigation"]["destination"])
        for poi_id in POIS:
            with self.subTest(poi_id=poi_id):
                changes, _ = resolve_tool("nav.start", {"poi_id": poi_id}, self.state, "unknown")
                self.state.update(changes)
                self.assertEqual(poi_id, public(self.state)["navigation"]["destination"])
                cancelled, _ = resolve_tool("nav.cancel", {}, self.state, "unknown")
                self.state.update(cancelled)
                self.assertIsNone(public(self.state)["navigation"]["destination"])
        with self.assertRaises(DomainError) as error:
            resolve_tool("nav.start", {"poi_id": "unlisted"}, self.state, "unknown")
        self.assertEqual("unknown_poi", error.exception.code)

    def test_half_degree_steps_and_range_apply_to_both_climate_entries(self):
        for value in [16, 16.5, 23, 29.5, 30]:
            with self.subTest(value=value):
                agent, _ = resolve_tool("climate.set", {"celsius": value}, self.state, "passenger")
                manual = resolve_manual("climate", {"seat": "passenger", "celsius": value}, self.state)
                self.assertEqual({"climate": {"driver": 21, "passenger": value}}, agent)
                self.assertEqual(agent, manual)
        for value in [False, True, "22", None, 15.5, 30.5, 23.1, 24.25]:
            with self.subTest(value=value):
                with self.assertRaises(DomainError):
                    resolve_tool("climate.set", {"celsius": value}, self.state, "driver")
                with self.assertRaises(DomainError):
                    resolve_manual("climate", {"seat": "driver", "celsius": value}, self.state)
        self.assertEqual(initial_state(), self.state)

    def test_motion_changes_gate_voice_volume_and_preserve_manual_controls(self):
        parked = resolve_tool("media.set", {"volume": 100}, self.state, "unknown")[0]
        self.assertEqual({"media": {"playing": False, "volume": 100}}, parked)
        self.state.update(resolve_manual("motion", {"value": "driving"}, self.state))
        accepted = resolve_tool("media.set", {"volume": 70}, self.state, "unknown")[0]
        self.assertEqual(70, accepted["media"]["volume"])
        with self.assertRaises(DomainError) as error:
            resolve_tool("media.set", {"volume": 71}, self.state, "unknown")
        self.assertEqual("driving_restriction", error.exception.code)
        self.state.update(resolve_manual("media", {"playing": True, "volume": 92}, self.state))
        paused = resolve_tool("media.set", {"playing": False}, self.state, "unknown")[0]
        self.assertEqual({"media": {"playing": False, "volume": 92}}, paused)

    def test_partial_media_updates_reject_invalid_fields_and_types(self):
        for args in [{}, {"volume": 101}, {"volume": -1}, {"volume": False}, {"playing": 1},
                     {"volume": 3.5}, {"playing": True, "ducked": True}]:
            with self.subTest(args=args):
                with self.assertRaises(DomainError):
                    resolve_tool("media.set", args, self.state, "unknown")
                with self.assertRaises(DomainError):
                    resolve_manual("media", args, self.state)

    def test_public_state_nested_allowlist_and_copy(self):
        expected = initial_state()
        self.state["speaker"] = "driver"
        for field in ("navigation", "feedback", "media", "climate"):
            self.state[field]["diagnostics"] = {"private": True}
        observation = public(self.state)
        self.assertEqual(expected, observation)
        self.assertEqual(({}, expected), resolve_tool("vehicle.observe", {}, self.state, "unknown"))
        observation["climate"]["driver"] = 27
        self.assertEqual(21, self.state["climate"]["driver"])

    def test_adapter_schemas_list_only_public_tools_and_forbid_extra_keys(self):
        self.assertEqual(
            {"vehicle.observe", "nav.search", "nav.start", "nav.cancel", "media.set", "climate.set"},
            set(TOOLS),
        )
        for name, tool in TOOLS.items():
            with self.subTest(name=name):
                schema = tool["inputSchema"]
                self.assertEqual("object", schema["type"])
                self.assertIs(False, schema["additionalProperties"])
                self.assertFalse({"speaker", "seat", "role", "fault"} & schema["properties"].keys())
                with self.assertRaises(DomainError) as error:
                    resolve_tool(name, {"seat": "driver"}, self.state, "driver")
                self.assertEqual("invalid_args", error.exception.code)
        self.assertEqual(list(POIS), TOOLS["nav.start"]["inputSchema"]["properties"]["poi_id"]["enum"])

    def test_session_replays_logical_feedback_timing(self):
        engine = Engine()
        kinds = ["chime", "media_duck", "speech_start", "speech_stop", "media_restore"]
        for kind in kinds:
            engine.apply({"op": "advance", "ticks": 3})
            engine.apply({"op": "feedback", "kind": kind})
        markers = [row for row in engine.events if row["kind"].startswith("feedback.")]
        self.assertEqual(["feedback." + kind for kind in kinds], [row["kind"] for row in markers])
        self.assertEqual([4, 8, 12, 16, 20], [row["tick"] for row in markers])
        for row in markers:
            self.assertEqual("virtual", row["data"]["observation"])
            self.assertIsNone(row["data"]["playback_time_ns"])
            self.assertIsNone(row["data"]["sample_index"])
        self.assertEqual(engine.events, Engine.replay(engine.events).events)


if __name__ == "__main__":
    unittest.main()
