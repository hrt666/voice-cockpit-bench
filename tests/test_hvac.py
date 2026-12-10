"""HVAC domain behavior before gateway commit and after seat resolution."""

import unittest
from copy import deepcopy

from cabin import hvac
from cabin.domain import DomainError, initial_state, resolve_manual


class HvacTests(unittest.TestCase):
    def setUp(self):
        self.state = initial_state()
        self.state["hvac"] = hvac.initial()

    def ask(self, op, args=None, seat="driver", profile="standard"):
        return hvac.resolve("hvac." + op, {} if args is None else args, self.state, seat, profile)

    def assert_rejects(self, code, op, args, **context):
        before = deepcopy(self.state)
        with self.assertRaises(DomainError) as rejected:
            self.ask(op, args, **context)
        self.assertEqual(code, rejected.exception.code)
        self.assertEqual(before, self.state)

    def test_get_detaches_settings_and_only_exposes_public_fields(self):
        self.state["hvac"]["internal"] = "test-only"
        self.state["climate"]["internal"] = "test-only"
        before = deepcopy(self.state)
        changes, observation = self.ask("get", seat="unknown")
        self.assertEqual({}, changes)
        self.assertNotIn("internal", observation["hvac"])
        self.assertNotIn("internal", observation["climate"])
        observation["hvac"]["defog"]["front"] = True
        observation["climate"]["driver"] = 30
        self.assertEqual(before, self.state)

    def test_temperature_uses_the_existing_manual_and_voice_state(self):
        self.state.update(resolve_manual("climate", {"seat": "passenger", "celsius": 24}, self.state))
        changes, response = self.ask("set_temperature", {"celsius": 22.5})
        self.assertEqual({"climate": {"driver": 22.5, "passenger": 24}}, changes)
        self.assertEqual(21, self.state["climate"]["driver"])
        response["climate"]["driver"] = 25
        self.assertEqual(22.5, changes["climate"]["driver"])
        self.state.update(changes)
        self.state.update(self.ask("set_temperature", {"celsius": 19}, seat="passenger")[0])
        _, result = self.ask("get")
        self.assertEqual({"driver": 22.5, "passenger": 19}, result["climate"])

    def test_global_settings_change_only_their_requested_fields(self):
        for op, args in [
            ("set_fan", {"level": 5}),
            ("set_mode", {"mode": "feet"}),
            ("set_recirculation", {"enabled": True}),
            ("set_defog", {"glass": "front", "enabled": True}),
            ("set_defog", {"glass": "rear", "enabled": True}),
            ("set_defog", {"glass": "rear", "enabled": False}),
        ]:
            before = deepcopy(self.state)
            changes, receipt = self.ask(op, args)
            self.assertEqual(before, self.state)
            self.assertEqual(changes, receipt)
            self.state.update(changes)
        _, status = self.ask("get")
        self.assertEqual(
            {"fan_level": 5, "mode": "feet", "recirculation": True,
             "defog": {"front": True, "rear": False}},
            status["hvac"],
        )
        self.assertEqual({"driver": 21, "passenger": 21}, status["climate"])

    def test_identity_is_trusted_and_writes_are_permission_checked(self):
        self.assert_rejects("unknown_speaker", "set_temperature", {"celsius": 22}, seat="unknown")
        self.assert_rejects("invalid_args", "set_temperature", {"celsius": 22, "seat": "driver"})
        for op, args in [
            ("set_fan", {"level": 3}),
            ("set_mode", {"mode": "auto"}),
            ("set_recirculation", {"enabled": True}),
            ("set_defog", {"glass": "rear", "enabled": False}),
        ]:
            with self.subTest(op=op):
                self.assert_rejects("permission_denied", op, args, seat="passenger")
                self.assert_rejects("unknown_speaker", op, args, seat="unknown")

    def test_basic_profile_exposes_absent_rear_defog_and_rejects_it(self):
        self.state["hvac"] = hvac.initial("basic")
        changes, status = self.ask("get", profile="basic")
        self.assertEqual({}, changes)
        self.assertIsNone(status["hvac"]["defog"]["rear"])
        self.assert_rejects("unsupported", "set_defog", {"glass": "rear", "enabled": True}, profile="basic")
        changes, _ = self.ask("set_defog", {"glass": "front", "enabled": True}, profile="basic")
        self.assertEqual({"front": True, "rear": None}, changes["hvac"]["defog"])

    def test_wrong_types_ranges_and_action_fields_are_rejected(self):
        invalid = [
            ("get", {"mode": "auto"}), ("set_temperature", {"celsius": 24.25}),
            ("set_fan", {"level": False}), ("set_fan", {"level": 6}),
            ("set_mode", {"mode": "warm"}), ("set_mode", {"mode": ["face"]}),
            ("set_recirculation", {"enabled": 1}),
            ("set_defog", {"glass": "sunroof", "enabled": True}),
            ("set_defog", {"glass": "rear"}),
            ("set_defog", {"glass": "rear", "enabled": True, "profile": "standard"}),
        ]
        for op, args in invalid:
            with self.subTest(op=op, args=args):
                self.assert_rejects("invalid_args", op, args)
