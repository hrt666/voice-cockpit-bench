"""Cross-layer contracts for the historical log, shared state and two wire views."""

import json
import unittest

from cabin.engine import Engine
from cabin.registry import dispatch, export_tools

try:
    from jsonschema import Draft202012Validator
except ImportError:  # The simulator and its core regression suite are stdlib-only.
    Draft202012Validator = None


# Recorded by the unmodified MVP at c7c851e, before window.open existed.
V1_REJECTION = """
{"v":1,"seq":1,"tick":1,"epoch":0,"kind":"input","data":{"args":{"targets":["front_left"]},"id":"probe","name":"window.open","op":"tool"}}
{"v":1,"seq":2,"tick":1,"epoch":0,"kind":"tool.request","data":{"id":"probe","name":"window.open","args":{"targets":["front_left"]}}}
{"v":1,"seq":3,"tick":1,"epoch":0,"kind":"tool.reject","data":{"id":"probe","code":"unknown_tool","detail":"没有这个公开工具。"}}
{"v":1,"seq":4,"tick":1,"epoch":0,"kind":"tool.receipt","data":{"id":"probe","response":{"status":"rejected","code":"unknown_tool","detail":"没有这个公开工具。"}}}
"""


class CrossLayerTests(unittest.TestCase):
    def test_old_unknown_tool_stays_unknown_during_replay(self):
        original = [json.loads(line) for line in V1_REJECTION.strip().splitlines()]
        replay = Engine.replay(original)
        self.assertEqual(original, replay.events)
        self.assertEqual("unknown_tool", replay.events[-1]["data"]["response"]["code"])
        fresh = Engine(seat="driver")
        reply = fresh.call("probe", "window.open", {"targets": ["front_left"]})
        self.assertEqual("ok", reply["status"])
        self.assertEqual(100, reply["result"]["items"][0]["actual"])
        self.assertEqual({3}, {e["v"] for e in fresh.events})
        mixed = [*original[:-1], {**original[-1], "v": 2}]
        with self.assertRaises(ValueError):
            Engine.replay(mixed)

    def test_legacy_and_new_navigation_observe_the_same_committed_route(self):
        e = Engine()
        self.assertEqual("ok", e.call("old", "nav.start", {"poi_id": "north_station"})["status"])
        trip = e.call("read-old", "trip.status", {})["result"]
        self.assertEqual(("active", "north_station", []), (trip["status"], trip["destination"], trip["stops"]))
        self.assertEqual("ok", e.call("old-cancel", "nav.cancel", {})["status"])
        self.assertEqual("idle", e.call("read-cancel", "trip.status", {})["result"]["status"])
        e.call("new", "trip.start", {"destination": "south_station", "stops": ["lake_park"],
                                     "preference": "avoid_tolls"})
        self.assertEqual("south_station", e.call("legacy-read", "vehicle.observe", {})["result"]["navigation"]["destination"])
        e.apply({"op": "manual", "domain": "navigation", "args": {"poi_id": "tech_plaza"}})
        replacement = e.call("read-manual", "trip.status", {})["result"]
        self.assertEqual(("tech_plaza", [], "fastest"),
                         (replacement["destination"], replacement["stops"], replacement["preference"]))
        e.call("new-cancel", "trip.cancel", {})
        self.assertIsNone(e.observe()["navigation"]["destination"])
        self.assertEqual(e.inspect(), Engine.replay(e.events).inspect())

    def test_offline_legacy_requests_cannot_bypass_the_navigation_service(self):
        e = Engine(profile="basic")
        for name, args in (("nav.search", {"query": "站"}), ("nav.start", {"poi_id": "south_station"}),
                           ("trip.preview", {"destination": "south_station"})):
            with self.subTest(name=name):
                self.assertEqual("offline", e.call(name, name, args)["code"])
        self.assertIsNone(e.observe()["navigation"]["destination"])
        self.assertFalse(any(row["kind"] == "tool.commit" for row in e.events))
        e.apply({"op": "manual", "domain": "navigation", "args": {"poi_id": "north_station"}})
        self.assertEqual("north_station", e.call("cached", "trip.status", {})["result"]["destination"])
        self.assertEqual("paused", e.call("pause-cached", "trip.pause", {})["result"]["status"])
        self.assertEqual("active", e.call("resume-cached", "trip.resume", {})["result"]["status"])

    def test_session_replay_and_reset_preserve_profile_and_clear_identity(self):
        e = Engine(profile="basic", seat="passenger")
        own = e.call("warm", "hvac.set_temperature", {"celsius": 25})
        self.assertEqual({"driver": 21, "passenger": 25}, own["result"]["climate"])
        self.assertEqual(e.inspect(), Engine.replay(e.events).inspect())
        e.apply({"op": "reset"})
        for sim in (e, Engine.replay(e.events)):
            self.assertEqual(("basic", "unknown"), (sim.inspect()["profile"], sim.speaker))
            self.assertEqual({"driver": 21, "passenger": 21}, sim.observe()["climate"])
            self.assertEqual("unknown_speaker", sim.call("warm", "hvac.set_temperature", {"celsius": 25})["code"])
            self.assertIsNone(sim.call("hvac", "hvac.get", {})["result"]["hvac"]["defog"]["rear"])
        self.assertEqual({3}, {row["v"] for row in e.events})

    def test_grouped_action_names_and_payload_cannot_select_private_context(self):
        e = Engine()
        state = e.inspect()["state"]
        requests = [
            {"action": "window.open", "targets": ["all"]},
            {"action": "open", "targets": ["all"], "seat": "driver"},
            {"action": "open", "targets": ["all"], "profile": "standard"},
            {"action": "get", "targets": ["front"], "percent": 80},
            {"action": "open", "targets": ["front_left"]},
        ]
        for i, args in enumerate(requests):
            with self.subTest(args=args):
                reply = dispatch(e, "grouped", "window_control", dict(args, request_id=str(i)))
                self.assertEqual("rejected", reply["status"])
        self.assertEqual("unknown_speaker", reply["result"]["items"][0]["reason"])
        self.assertEqual(state, e.inspect()["state"])
        self.assertFalse(any(row["kind"] == "tool.commit" for row in e.events))
        self.assertEqual(len(requests), sum(row["kind"] == "tool.reject" for row in e.events))

    def test_partial_write_with_lost_receipt_retries_once_across_wire_views(self):
        e = Engine(profile="basic", seat="driver")
        e.apply({"op": "fault", "id": "all", "mode": "drop_ack"})
        args = {"request_id": "all", "targets": ["all"]}
        self.assertEqual({"status": "timeout"}, dispatch(e, "grouped", "window_control", dict(args, action="open")))
        first = [row for row in e.events if row["data"].get("id") == "all"]
        commit = next(row["seq"] for row in first if row["kind"] == "tool.commit")
        lost = next(row["seq"] for row in first if row["kind"] == "tool.ack_lost")
        timeout = next(row["seq"] for row in first if row["kind"] == "tool.timeout")
        outcomes = [row for row in first if row["kind"] == "window.result"]
        self.assertEqual(4, len(outcomes))
        self.assertTrue(all(commit < row["seq"] < lost < timeout for row in outcomes))
        self.assertFalse(any(row["kind"] == "tool.receipt" for row in first))
        e.call("intervening", "window.close", {"targets": ["front_left"]})
        reply = dispatch(e, "flat", "window.open", args)
        self.assertEqual("partial", reply["status"])
        self.assertEqual(
            [(i["data"]["window"], i["data"]["status"], i["data"]["actual"]) for i in outcomes],
            [(i["window"], i["status"], i["actual"]) for i in reply["result"]["items"]],
        )
        self.assertEqual(
            [("front_left", "applied", 100, None), ("front_right", "applied", 100, None),
             ("rear_left", "rejected", 0, "unsupported_window"), ("rear_right", "rejected", 0, "unsupported_window")],
            [(i["window"], i["status"], i["target"], i["reason"]) for i in reply["result"]["items"]],
        )
        self.assertEqual(0, e.inspect()["state"]["windows"]["front_left"]["actual"])
        kinds = [row["kind"] for row in e.events if row["data"].get("id") == "all"]
        self.assertEqual((1, 4, 1, 1), tuple(kinds.count(kind) for kind in
                         ("tool.commit", "window.result", "tool.deduplicated", "tool.receipt")))
        self.assertEqual(e.events, Engine.replay(e.events).events)

    def test_json_integer_normalization_precedes_the_idempotency_key(self):
        e = Engine(seat="driver")
        args = {"request_id": "fractional-spelling", "action": "set_position",
                "targets": ["rear_left"], "percent": 25.0}
        first = dispatch(e, "grouped", "window_control", args)
        self.assertEqual("ok", first["status"])
        self.assertEqual(25, first["result"]["items"][0]["actual"])
        retry = dispatch(e, "grouped", "window_control", dict(args, percent=25))
        self.assertEqual(first, retry)
        kinds = [row["kind"] for row in e.events if row["data"].get("id") == args["request_id"]]
        self.assertEqual(1, kinds.count("tool.commit"))
        self.assertEqual(1, kinds.count("tool.deduplicated"))
        self.assertEqual(e.events, Engine.replay(e.events).events)

    @unittest.skipUnless(Draft202012Validator, "optional jsonschema package unavailable")
    def test_exported_schemas_validate_action_specific_arguments(self):
        grouped = {tool["name"]: tool["inputSchema"] for tool in export_tools("grouped")}
        flat = {tool["name"]: tool["inputSchema"] for tool in export_tools("flat")}
        for schema in [*grouped.values(), *flat.values()]:
            Draft202012Validator.check_schema(schema)
        examples = [
            (grouped["window_control"], {"action": "get", "targets": ["front_left"]}, True),
            (grouped["window_control"], {"action": "get", "targets": ["front_left"], "percent": 40}, False),
            (grouped["window_control"], {"action": "set_position", "targets": ["left"]}, False),
            (grouped["window_control"], {"action": "set_position", "targets": ["left"], "percent": 101}, False),
            (grouped["hvac_control"], {"action": "set_temperature", "celsius": 22.5}, True),
            (grouped["hvac_control"], {"action": "set_temperature", "celsius": 22.5, "seat": "driver"}, False),
            (flat["window.set_position"], {"targets": ["left"], "percent": 30}, True),
            (flat["window.set_position"], {"targets": ["left"], "percent": "30"}, False),
            (flat["trip.add_stop"], {"poi_id": "lake_park", "destination": "south_station"}, False),
            (flat["trip.preview"], {"destination": "north_station", "stops": ["lake_park", "lake_park"]}, False),
        ]
        for schema, params, valid in examples:
            with self.subTest(params=params):
                self.assertEqual(valid, Draft202012Validator(schema).is_valid(dict(params, request_id="r")))
