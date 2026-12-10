"""Pure window-service tests; the gateway owns commit, receipts and replay."""

import unittest
from copy import deepcopy

from cabin.domain import DomainError
from cabin.windows import OPS, WINDOW_IDS, initial, resolve


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.state = {"windows": initial(), "motion": "parked"}

    def run_op(self, action, targets, *, seat="driver", profile="standard", **params):
        return resolve("window." + action, {"targets": targets, **params}, self.state, seat, profile)

    def test_actions_expose_fixed_service_contract_with_distinct_effects(self):
        self.assertEqual({"window." + x for x in ("get", "open", "close", "set_position", "vent")}, set(OPS))
        for op, spec in OPS.items():
            self.assertEqual("window_control", spec["group"])
            self.assertEqual("window." + spec["action"], op)
            self.assertEqual("read" if op == "window.get" else "write", spec["mode"])
            self.assertEqual({"targets", "percent"} if op == "window.set_position" else {"targets"}, set(spec["required"]))
        for action, params, expected in [("open", {}, 100), ("vent", {}, 10),
                                         ("set_position", {"percent": 42}, 42), ("close", {}, 0)]:
            changes, result = self.run_op(action, ["rear_left"], **params)
            self.assertEqual("ok", result["outcome"])
            self.assertEqual([{"window": "rear_left", "actual": expected, "target": expected,
                               "status": "applied", "reason": None}], result["items"])
            self.state.update(changes)
            self.assertEqual({"actual": expected, "target": expected}, self.state["windows"]["rear_left"])
            for other in ("front_left", "front_right", "rear_right"):
                self.assertEqual({"actual": 0, "target": 0}, self.state["windows"][other])

    def test_groups_expand_once_in_vehicle_order_and_reads_do_not_change_state(self):
        self.state["windows"]["front_left"] = {"actual": 25, "target": 60}
        original = deepcopy(self.state)
        cases = [
            (["all"], WINDOW_IDS),
            (["front"], ("front_left", "front_right")),
            (["rear"], ("rear_left", "rear_right")),
            (["left"], ("front_left", "rear_left")),
            (["right"], ("front_right", "rear_right")),
            (["rear_right", "left"], ("front_left", "rear_left", "rear_right")),
        ]
        for targets, expanded in cases:
            with self.subTest(targets=targets):
                changes, result = self.run_op("get", targets, seat="unknown")
                self.assertEqual({}, changes)
                self.assertEqual("ok", result["outcome"])
                self.assertEqual(list(expanded), [item["window"] for item in result["items"]])
                for item in result["items"]:
                    self.assertEqual("observed", item["status"])
                    self.assertEqual(original["windows"][item["window"]],
                                     {"actual": item["actual"], "target": item["target"]})
        self.assertEqual(original, self.state)

    def test_selector_conflicts_deny_even_otherwise_authorized_targets(self):
        original = deepcopy(self.state)
        for targets in [["all", "front"], ["left", "front"], ["rear_right", "rear_right"], ["front", "front_right"]]:
            with self.subTest(targets=targets), self.assertRaises(DomainError) as error:
                self.run_op("open", targets)
            self.assertEqual("selector_conflict", error.exception.code)
        self.assertEqual(original, self.state)

    def test_passenger_can_only_move_front_right_and_unknown_cannot_move_any(self):
        changes, result = self.run_op("set_position", ["all"], seat="passenger", percent=36)
        self.assertEqual("partial", result["outcome"])
        for item in result["items"]:
            if item["window"] == "front_right":
                self.assertEqual(("applied", None, 36, 36),
                                 (item["status"], item["reason"], item["actual"], item["target"]))
            else:
                self.assertEqual(("rejected", "seat_restriction", 0, 0),
                                 (item["status"], item["reason"], item["actual"], item["target"]))
        self.assertEqual(initial(), self.state["windows"])
        self.state.update(changes)
        denied, result = self.run_op("close", ["all"], seat="unknown")
        self.assertEqual({}, denied)
        self.assertEqual("rejected", result["outcome"])
        self.assertTrue(all(item["reason"] == "unknown_speaker" for item in result["items"]))
        self.assertEqual({"actual": 36, "target": 36}, self.state["windows"]["front_right"])

    def test_unsupported_features_make_read_and_write_outcomes_explicit(self):
        changes, result = self.run_op("open", ["all"], profile="basic")
        self.assertEqual("partial", result["outcome"])
        self.state.update(changes)
        for item in result["items"]:
            front = item["window"].startswith("front_")
            self.assertEqual("applied" if front else "rejected", item["status"])
            self.assertEqual(None if front else "unsupported_window", item["reason"])
            self.assertEqual(100 if front else 0, item["actual"])
        read_changes, read = self.run_op("get", ["left"], profile="basic")
        self.assertEqual({}, read_changes)
        self.assertEqual("partial", read["outcome"])
        forbidden, result = self.run_op("vent", ["all"], profile="basic")
        self.assertEqual({}, forbidden)
        self.assertEqual("rejected", result["outcome"])
        self.assertEqual(["unsupported_vent", "unsupported_vent", "unsupported_window", "unsupported_window"],
                         [item["reason"] for item in result["items"]])

    def test_driving_allows_reductions_and_small_openings_independently(self):
        self.state["motion"] = "driving"
        self.state["windows"]["front_right"] = {"actual": 80, "target": 80}
        changes, result = self.run_op("set_position", ["front"], percent=50)
        self.assertEqual("partial", result["outcome"])
        left, right = result["items"]
        self.assertEqual(("rejected", "driving_restriction", 0), (left["status"], left["reason"], left["actual"]))
        self.assertEqual(("applied", 50, 50), (right["status"], right["actual"], right["target"]))
        self.state.update(changes)
        self.assertEqual("ok", self.run_op("set_position", ["all"], percent=20)[1]["outcome"])
        self.assertEqual("ok", self.run_op("close", ["all"])[1]["outcome"])

    def test_invalid_parameters_cannot_bypass_profile_seat_or_action(self):
        original = deepcopy(self.state)
        for action, args in [
            ("window.open", {"targets": ["all"], "seat": "driver"}),
            ("window.vent", {"targets": ["front"], "profile": "standard"}),
            ("window.close", {"targets": ["front"], "percent": 10}),
            ("window.open", {"targets": []}),
            ("window.open", {"targets": "all"}),
            ("window.open", {"targets": ["sunroof"]}),
            ("window.set_position", {"targets": ["front"]}),
            *(("window.set_position", {"targets": ["all"], "percent": n}) for n in (-1, 101, False, 2.5, "20")),
        ]:
            with self.subTest(action=action, args=args), self.assertRaises(DomainError):
                resolve(action, args, self.state, "unknown", "basic")
        self.assertEqual(original, self.state)


if __name__ == "__main__":
    unittest.main()
