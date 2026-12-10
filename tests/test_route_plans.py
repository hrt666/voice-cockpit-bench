import unittest
from copy import deepcopy

from cabin import navigation
from cabin.domain import DomainError
from cabin.route_plans import RoutePlans


class RoutePlanTests(unittest.TestCase):
    def setUp(self):
        self.plans = RoutePlans(epoch=4)
        self.idle = navigation.initial()

    def raw_preview(self, **args):
        changes, result = navigation.resolve(
            "trip.preview", {"destination": "north_station", **args}, {"trip": self.idle}, "driver", "standard"
        )
        self.assertEqual({}, changes)
        return result

    def reject(self, code, args, *, trip=None, profile="standard"):
        before = deepcopy(self.idle if trip is None else trip)
        with self.assertRaises(DomainError) as caught:
            self.plans.choose(args, self.idle if trip is None else trip, profile)
        self.assertEqual(code, caught.exception.code)
        self.assertEqual(before, self.idle if trip is None else trip)
        return str(caught.exception)

    @staticmethod
    def ticket(preview, index=0):
        return {"plan_id": preview["plan_id"], "option_id": preview["alternatives"][index]["option_id"]}

    def test_current_location_is_fixed_read_even_without_map_service(self):
        for profile in ("standard", "basic"):
            state = {"trip": self.idle}
            changes, location = navigation.resolve("location.current", {}, state, "unknown", profile)
            self.assertEqual({}, changes)
            self.assertEqual({"source": "fixture", "label": "云桥模拟起点", "x_m": 0, "y_m": 0}, location)
            location["x_m"] = 2
            self.assertEqual(0, navigation.resolve("location.current", {}, state, "driver", profile)[1]["x_m"])
        with self.assertRaises(DomainError) as error:
            navigation.resolve("location.current", {"x_m": 8}, {"trip": self.idle}, "driver", "standard")
        self.assertEqual("invalid_args", error.exception.code)

    def test_default_preview_is_stable_detached_and_preserves_v2_result(self):
        raw = self.raw_preview(stops=["lake_park"])
        pristine = deepcopy(raw)
        plan = self.plans.preview(raw)
        self.assertEqual(plan, self.plans.preview(self.raw_preview(preference="fastest", stops=["lake_park"])))
        self.assertEqual(plan, RoutePlans(4).preview(raw))
        self.assertEqual((0, 0), (plan["route_revision"], plan["candidate_generation"]))
        self.assertEqual(plan["alternatives"][0], plan["selected"])
        self.assertEqual([1, 2, 3], [candidate["ordinal"] for candidate in plan["alternatives"]])
        self.assertEqual(3, len({candidate["option_id"] for candidate in plan["alternatives"]}))
        self.assertEqual(pristine, raw)
        ticket = self.ticket(plan, 1)
        raw["alternatives"][1]["stops"].clear()
        plan["alternatives"][1]["destination"] = "south_station"
        plan["alternatives"][1]["stops"].clear()
        changes, reply = self.plans.choose(ticket, self.idle, "standard")
        self.assertEqual({**pristine["alternatives"][1], "status": "active"}, reply)
        self.assertEqual({"trip": reply, "navigation": {"destination": "north_station"}}, changes)
        reply["stops"].clear()
        self.assertEqual(["lake_park"], changes["trip"]["stops"])
        self.assertEqual(["lake_park"], self.plans.choose(ticket, self.idle, "standard")[1]["stops"])

    def test_refresh_invalidates_every_old_ticket_including_shared_first_option(self):
        self.plans.refresh("ab")
        old = self.plans.preview(self.raw_preview())
        a, b = old["alternatives"]
        self.assertEqual(["fastest", "shortest"], [a["preference"], b["preference"]])
        self.plans.refresh("ac")
        fresh = self.plans.preview(self.raw_preview(preference="shortest"))
        a2, c = fresh["alternatives"]
        self.assertIsNone(fresh["selected"])
        self.assertEqual(["fastest", "avoid_tolls"], [a2["preference"], c["preference"]])
        self.assertEqual((2, 2), (b["ordinal"], c["ordinal"]))
        self.assertEqual(a["route_id"], a2["route_id"])
        self.assertNotEqual(b["route_id"], c["route_id"])
        self.assertNotEqual(a["option_id"], a2["option_id"])
        self.assertNotEqual(b["option_id"], c["option_id"])
        self.assertEqual((0, 1, 2), (fresh["route_revision"], old["candidate_generation"], fresh["candidate_generation"]))
        for ticket in (self.ticket(old, 0), self.ticket(old, 1),
                       {"plan_id": fresh["plan_id"], "option_id": b["option_id"]}):
            self.assertIn("展示", self.reject("stale_candidates", ticket))
        chosen = self.plans.choose(self.ticket(fresh, 1), self.idle, "standard")[1]
        self.assertEqual("avoid_tolls", chosen["preference"])
        self.assertEqual(set(self.idle), set(chosen))
        self.reject("invalid_args", {"plan_id": fresh["plan_id"], "route_id": c["route_id"]})
        self.assertEqual(navigation.initial(), self.idle)

    def test_each_real_refresh_advances_generation_even_with_same_set(self):
        first = self.plans.preview(self.raw_preview())
        self.plans.refresh("all")
        second = self.plans.preview(self.raw_preview())
        self.assertEqual(first["route_revision"], second["route_revision"])
        self.assertNotEqual(first["plan_id"], second["plan_id"])
        self.reject("stale_candidates", self.ticket(first))
        generation = self.plans.candidate_generation
        for invalid in ("unknown", None, ["ab"]):
            with self.assertRaises(DomainError):
                self.plans.refresh(invalid)
        self.assertEqual(generation, self.plans.candidate_generation)
        self.assertEqual(second, self.plans.preview(self.raw_preview()))

    def test_route_commit_and_reset_invalidate_tokens(self):
        early = self.plans.preview(self.raw_preview())
        self.plans.changed()
        current = self.plans.preview(self.raw_preview())
        self.assertEqual((1, 0), (current["route_revision"], current["candidate_generation"]))
        self.assertNotEqual(early["plan_id"], current["plan_id"])
        self.reject("stale_plan", self.ticket(early))
        self.plans = RoutePlans(5)
        self.reject("stale_plan", self.ticket(current))
        self.assertNotEqual(early["plan_id"], self.plans.preview(self.raw_preview())["plan_id"])

    def test_no_cross_plan_tokens_or_fabricated_selection(self):
        first = self.plans.preview(self.raw_preview())
        second = self.plans.preview(self.raw_preview(destination="south_station"))
        self.reject("unknown_option", {"plan_id": first["plan_id"], "option_id": second["selected"]["option_id"]})
        self.reject("unknown_option", {"plan_id": first["plan_id"], "option_id": "shortest"})
        self.reject("unknown_plan", {"plan_id": "made-up", "option_id": first["selected"]["option_id"]})
        from_other_cache = RoutePlans(4).preview(self.raw_preview(destination="tech_plaza"))
        self.reject("unknown_plan", self.ticket(from_other_cache))
        valid = self.ticket(first)
        for args in ({}, [], {**valid, "ordinal": 2}, {**valid, "plan_id": ""}, {**valid, "option_id": "  "},
                     {**valid, "option_id": 2}, {"plan_id": valid["plan_id"], "ordinal": 2}):
            self.reject("invalid_args", args)

    def test_offline_busy_and_direct_domain_call_cannot_start_route(self):
        valid = self.ticket(self.plans.preview(self.raw_preview()))
        self.reject("offline", valid, profile="basic")
        for status in ("active", "paused"):
            self.reject("trip_exists", valid, trip={**self.idle, "status": status, "destination": "lake_park"})
        with self.assertRaises(DomainError) as error:
            navigation.resolve("trip.select_alternative", valid, {"trip": self.idle}, "driver", "standard")
        self.assertEqual("unknown_plan", error.exception.code)
