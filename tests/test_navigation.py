import unittest
from copy import deepcopy

from cabin.domain import DomainError, POIS
from cabin.navigation import OPS, initial, legacy_sync, resolve


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.state = {"trip": initial(), "navigation": {"destination": None}}
        self.profile = "standard"

    def call(self, op, **args):
        before = deepcopy(self.state)
        changes, reply = resolve(op, args, self.state, "driver", self.profile)
        self.assertEqual(before, self.state, "pure navigation evaluator mutated input")
        if OPS[op]["mode"] == "read":
            self.assertEqual({}, changes)
        else:
            self.assertEqual(changes["navigation"]["destination"], changes["trip"]["destination"])
        self.state.update(changes)
        return reply

    def rejected(self, op, code, **args):
        before = deepcopy(self.state)
        with self.assertRaises(DomainError) as err:
            self.call(op, **args)
        self.assertEqual(code, err.exception.code)
        self.assertEqual(before, self.state)

    def test_name_ambiguity_address_and_routable_entrance(self):
        clinics = self.call("poi.search", query="云桥诊所")["matches"]
        self.assertEqual({"clinic_east", "clinic_west"}, {place["id"] for place in clinics})
        self.assertEqual(2, len({place["address"] for place in clinics}))
        self.assertEqual("clinic_east", self.call("poi.search", query="临江东路12号")["matches"][0]["id"])
        parking = self.call("poi.search", query="停车场")["matches"]
        self.assertEqual(["station_parking"], [place["id"] for place in parking])
        self.assertEqual("北环路88号", parking[0]["address"])
        north = self.call("poi.details", poi_id="north_station")
        self.assertEqual(["north_station_east_gate", "north_station_west_gate"], north["entrances"])
        entry = north["entrances"][0]
        self.assertEqual("north_station", self.call("poi.details", poi_id=entry)["parent_id"])
        self.assertEqual(entry, self.call("trip.start", destination=entry)["destination"])

    def test_nearby_and_along_route_use_different_reference_geometry(self):
        self.rejected("poi.along_route", "no_active_trip", query="充电站")
        near = self.call("poi.nearby", query="充电站")
        self.assertEqual("vehicle", near["distance_from"])
        self.assertEqual(["garden_charger"], [place["id"] for place in near["matches"]])
        self.call("trip.start", destination="north_station")
        along = self.call("poi.along_route", query="充电站")
        self.assertEqual("route", along["distance_from"])
        self.assertEqual(["willow_charger"], [place["id"] for place in along["matches"]])
        self.assertEqual([], self.call("poi.search", query="没有这个地址")["matches"])

    def test_preview_is_pure_and_committed_estimate_matches_plan(self):
        args = {"destination": "north_station", "stops": ["lake_park"], "preference": "avoid_tolls"}
        plan = self.call("trip.preview", **args)
        self.assertEqual(plan, self.call("trip.preview", **args))
        self.assertEqual(initial(), self.state["trip"])
        self.assertEqual(3, len({alt["preference"] for alt in plan["alternatives"]}))
        self.assertEqual(3, len({alt["distance_m"] for alt in plan["alternatives"]}))
        fastest = next(alt for alt in plan["alternatives"] if alt["preference"] == "fastest")
        self.assertTrue(fastest["tolls"])
        selected = self.call("trip.start", **args)
        self.assertFalse(selected["tolls"])
        self.assertEqual("preview", plan["selected"]["status"])
        self.assertEqual({**plan["selected"], "status": "active"}, selected)
        self.assertGreater(selected["eta_min"], 0)
        selected["stops"].clear()
        self.assertEqual(["lake_park"], self.state["trip"]["stops"])

    def test_only_requested_aspect_of_the_trip_changes_across_edits(self):
        self.call("trip.start", destination="north_station", preference="avoid_tolls", stops=["lake_park"])
        self.call("trip.pause")
        self.call("trip.add_stop", poi_id="tech_plaza", index=0)
        self.call("trip.replace_stop", index=0, poi_id="clinic_east")
        self.call("trip.reorder_stops", stops=["lake_park", "clinic_east"])
        replaced = self.call("trip.replace_destination", destination="south_station")
        self.assertEqual(["lake_park", "clinic_east"], replaced["stops"])
        self.assertEqual("paused", replaced["status"])
        self.assertEqual("avoid_tolls", replaced["preference"])
        trimmed = self.call("trip.remove_stop", index=0)
        self.assertEqual(["clinic_east"], trimmed["stops"])
        self.assertEqual("south_station", trimmed["destination"])
        self.assertNotEqual(trimmed["distance_m"], replaced["distance_m"])
        rerouted = self.call("trip.reroute")
        self.assertGreater(rerouted["distance_m"], trimmed["distance_m"])
        self.assertEqual("paused", rerouted["status"])
        updated = self.call("trip.set_preference", preference="shortest")
        self.assertEqual(("south_station", ["clinic_east"]), (updated["destination"], updated["stops"]))
        self.assertEqual("active", self.call("trip.resume")["status"])
        self.assertEqual(initial(), self.call("trip.cancel"))

    def test_invalid_stop_edits_fail_atomically(self):
        self.call("trip.start", destination="north_station", stops=["tech_plaza"])
        for op, code, args in [
            ("trip.replace_destination", "duplicate_place", {"destination": "tech_plaza"}),
            ("trip.add_stop", "duplicate_place", {"poi_id": "north_station"}),
            ("trip.add_stop", "duplicate_place", {"poi_id": "tech_plaza"}),
            ("trip.add_stop", "invalid_index", {"index": 2, "poi_id": "lake_park"}),
            ("trip.remove_stop", "invalid_index", {"index": True}),
            ("trip.replace_stop", "unknown_poi", {"poi_id": "incorrect", "index": 0}),
            ("trip.reorder_stops", "invalid_order", {"stops": ["lake_park"]}),
            ("trip.reorder_stops", "invalid_order", {"stops": ["tech_plaza", "tech_plaza"]}),
            ("trip.set_preference", "invalid_args", {"preference": "unknown"}),
            ("trip.start", "trip_exists", {"destination": "south_station"}),
            ("trip.resume", "invalid_trip_state", {}),
        ]:
            with self.subTest(op=op, args=args):
                self.rejected(op, code, **args)
        self.rejected("trip.preview", "invalid_args", destination="north_station", stops=["clinic_east"] * 9)

    def test_offline_keeps_cached_trip_lifecycle(self):
        self.call("trip.start", destination="lake_park")
        self.profile = "basic"
        self.rejected("poi.search", "offline", query="公园")
        self.rejected("trip.preview", "offline", destination="south_station")
        self.rejected("trip.replace_destination", "offline", destination="south_station")
        self.assertEqual("lake_park", self.call("trip.status")["destination"])
        self.assertEqual("paused", self.call("trip.pause")["status"])
        self.assertEqual("active", self.call("trip.resume")["status"])
        self.assertEqual(initial(), self.call("trip.cancel"))

    def test_legacy_navigation_mirrors_all_mvp_ids_and_cancel(self):
        for poi_id in POIS:
            with self.subTest(poi_id=poi_id):
                changes = legacy_sync({"navigation": {"destination": poi_id}}, self.state)
                self.assertEqual(poi_id, changes["trip"]["destination"])
                self.assertEqual("active", changes["trip"]["status"])
        self.assertEqual({"trip": initial()}, legacy_sync({"navigation": {"destination": None}}, self.state))
        self.assertEqual({}, legacy_sync({"media": {"playing": False, "volume": 40}}, self.state))

    def test_status_results_do_not_share_nested_references(self):
        self.call("trip.start", destination="lake_park", stops=["clinic_west"])
        reply = self.call("trip.status")
        reply["stops"][0] = "tech_plaza"
        self.assertEqual(["clinic_west"], self.call("trip.status")["stops"])


if __name__ == "__main__":
    unittest.main()
