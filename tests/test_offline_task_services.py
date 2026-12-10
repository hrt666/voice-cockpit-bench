"""Service regressions through the same public turn gate used by text and voice runners."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import unittest

from cabin.engine import Engine, canonical
from cabin.journey.tools import CABIN_OPS, TOOL_ARGUMENTS, TurnTools
from cabin.journey.world import World


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.world = World(seed=7)
        self.engine = self.world.engine
        self.gate = TurnTools(self.engine, "turn")
        self.call = self.gate.call

    def ok(self, name, **args):
        reply = self.call(name, args)
        self.assertEqual(reply["status"], "ok", reply)
        return reply["result"]

    def read(self, name, **args):
        before = self.engine.inspect()["state"]
        since = self.engine.sequence
        result = self.ok(name, **args)
        kinds = [e["kind"] for e in self.engine.events_since(since)]
        self.assertEqual(kinds, ["input", "tool.request", "tool.query", "tool.receipt"])
        self.assertEqual(before, self.engine.inspect()["state"])
        return result

    def denied(self, name, code, **args):
        before = self.engine.inspect()["state"]
        since = self.engine.sequence
        receipt = self.call(name, args)
        self.assertEqual((receipt["status"], receipt["code"]), ("rejected", code))
        self.assertNotIn("tool.commit", [e["kind"] for e in self.engine.events_since(since)])
        self.assertEqual(before, self.engine.inspect()["state"])

    def test_seat_levels_are_owned_by_trusted_seat(self):
        self.ok("seat.set_massage", level=3)
        self.ok("seat.set_heat", level=1)
        self.engine.apply({"op": "speaker", "seat": "passenger"})
        self.ok("seat.set_heat", level=2)
        self.engine.apply({"op": "speaker", "seat": "unknown"})
        self.denied("seat.set_massage", "unknown_speaker", level=0)
        self.denied("seat.set_heat", "invalid_args", level=3, seat="driver")
        self.assertEqual(self.read("cabin.get")["seat_comfort"],
                         {"driver": {"massage": 3, "heat": 1}, "passenger": {"massage": 0, "heat": 2}})
        self.assertEqual([set(c["changes"]) for c in self.gate.commits], [{"seat_comfort"}] * 3)

    def test_map_and_lamp_do_not_change_navigation_or_invalidate_plan(self):
        preview = self.ok("trip.preview", destination="company")
        self.assertIsNone(self.ok("map.set_view", mode="overview")["route_destination"])
        self.assertEqual(self.ok("map.zoom", delta=1)["zoom"], 13)
        self.ok("light.set", on=True)
        self.denied("map.zoom", "invalid_zoom", delta=0)
        current = self.ok("trip.select_alternative", plan_id=preview["plan_id"],
                          option_id=preview["alternatives"][1]["option_id"])
        self.assertEqual(current["destination"], "company")
        self.assertEqual(self.ok("map.set_view", mode="follow")["route_destination"], "company")
        self.assertEqual(self.read("cabin.get")["cabin_light"], {"on": True})

    def test_play_a_selected_song_skip_and_adjust_existing_volume(self):
        tracks = self.read("content.search", kind="track", query="陶喆", limit=3)["items"]
        self.assertFalse(self.read("cabin.get")["media"]["playing"])
        self.ok("media.set", volume=50)
        self.ok("media.adjust_volume", delta=8)
        self.assertEqual(self.ok("media.play", item_id=tracks[0]["id"])["volume"], 58)
        nxt = self.ok("media.next")
        self.assertEqual(nxt["item"]["id"], tracks[1]["id"])
        self.assertEqual(self.read("cabin.get")["player"]["item_id"], tracks[1]["id"])
        self.engine.apply({"op": "manual", "domain": "motion", "args": {"value": "driving"}})
        self.denied("media.adjust_volume", "driving_restriction", delta=13)
        self.assertEqual(self.read("cabin.get")["media"]["volume"], 58)
        self.denied("media.play", "not_playable", item_id="film_tide")

    def test_band_batches_are_distinct_and_pagination_is_query_bound(self):
        page = self.read("content.search", kind="band")
        ids = []
        while True:
            ids.extend(item["id"] for item in page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
            self.denied("content.search", "invalid_cursor", kind="movie", cursor=cursor)
            self.denied("content.search", "invalid_cursor", kind="band", cursor=cursor, limit=1)
            page = self.read("content.search", kind="band", cursor=cursor)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 6)
        self.assertEqual(self.gate.commits, [])

    def test_movies_return_stable_ids_and_separate_synopses(self):
        args = {"kind": "movie", "query": "科幻", "min_year": 2023, "min_rating": 8.5}
        first = self.read("content.search", **args)
        more = self.read("content.search", **args, cursor=first["next_cursor"])
        seen = first["items"][0]
        self.assertNotIn("synopsis", seen)
        self.assertGreaterEqual(seen["rating"], max(i["rating"] for i in more["items"]))
        a = self.read("content.details", item_id=seen["id"])
        b = self.read("content.details", item_id=more["items"][0]["id"])
        self.assertEqual(a["title"], seen["title"])
        self.assertNotEqual(a["synopsis"], b["synopsis"])
        self.denied("content.details", "unknown_item", item_id="这个片子")
        self.assertEqual(self.gate.commits, [])

    def test_near_exit_farms_and_each_id_is_routable(self):
        args = {"scope": "along_route", "near_exit": True, "cuisine": "农家乐", "min_rating": 4.7}
        self.denied("restaurant.search", "no_active_trip", **args)
        dest = self.read("poi.search", query="千岛湖")["matches"][0]["id"]
        self.ok("trip.start", destination=dest)
        candidates = self.read("restaurant.search", **args)["matches"]
        self.assertEqual([i["id"] for i in candidates], ["qdl_farm"])
        item = candidates[0]
        self.assertLessEqual(item["exit_distance_m"], 1000)
        self.assertEqual(self.read("poi.details", poi_id=item["exit_poi_id"])["category"], "高速出口")
        trip = self.ok("trip.add_stop", poi_id=item["id"])
        self.assertEqual((trip["destination"], trip["stops"]), (dest, [item["id"]]))

    def test_condition_changes_compose_and_old_reads_do_not_redirect(self):
        self.ok("trip.start", destination="ningbo_zoo", preference="avoid_tolls")
        base = {"scope": "along_route", "min_rating": 4.5}
        old = self.read("restaurant.search", **base)["matches"]
        newer = self.read("restaurant.search", **base, local_specialty=True, price_gt=200, price_lte=400)["matches"]
        self.assertGreater(len(old), len(newer))
        self.assertEqual({r["price_per_person"] for r in newer}, {268, 400})
        chosen, = (r for r in newer if r["rating"] == 4.7)
        self.assertTrue(self.read("poi.details", poi_id=chosen["id"])["seafood"])
        self.assertEqual(self.read("trip.status")["destination"], "ningbo_zoo")
        self.ok("trip.replace_destination", destination=chosen["id"])
        self.read("restaurant.search", **base)
        actual = self.read("trip.status")
        self.assertEqual((actual["destination"], actual["preference"]), ("nb_tide_house", "avoid_tolls"))

    def test_nearby_seafood_restore_and_parking_use_actual_place_ids(self):
        old = self.read("restaurant.search", scope="nearby", seafood=True)["matches"][0]
        self.ok("trip.start", destination=old["id"])
        city = self.read("restaurant.search", scope="city", city="宁波", local_specialty=True, min_rating=4.7)
        self.assertNotIn(old["id"], [i["id"] for i in city["matches"]])
        self.assertEqual(self.read("trip.status")["destination"], old["id"])
        lot = self.read("parking.search", near_poi=old["id"])["matches"][0]
        detail = self.read("poi.details", poi_id=old["id"])
        self.assertIn(lot["id"], detail["parking_poi_ids"])
        self.assertEqual(lot["distance_m"], 80)
        self.ok("trip.replace_destination", destination=lot["id"])
        self.read("restaurant.search", scope="city", city="宁波")
        self.assertEqual(self.read("trip.status")["destination"], lot["id"])

    def test_partial_cancel_keeps_temperature_and_other_candidate_details(self):
        args = {"scope": "near_poi", "near_poi": "west_lake", "cuisine": "杭帮菜", "min_rating": 4.5}
        by_score = self.read("restaurant.search", **args)["matches"]
        by_distance = self.read("restaurant.search", **args, sort_by="distance")["matches"]
        self.assertEqual([i["id"] for i in by_score], ["hz_tea_house", "hz_lotus"])
        self.assertEqual([i["distance_m"] for i in by_distance], [160, 850])
        first, other = by_distance
        self.ok("trip.start", destination=first["id"])
        self.ok("hvac.set_temperature", celsius=23)
        self.ok("trip.cancel")
        self.assertTrue(self.read("poi.details", poi_id=other["id"])["signature_dishes"])
        self.ok("trip.start", destination=other["id"])
        self.assertEqual(self.read("cabin.get")["climate"], {"driver": 23, "passenger": 21})
        self.assertEqual(self.read("trip.status")["destination"], other["id"])
        self.assertNotIn("climate", self.gate.commits[2]["changes"])

    def test_inserted_music_and_seat_task_preserve_three_stops(self):
        self.ok("trip.start", destination="hangzhou_government")
        stops = []
        for term in ("咖啡", "充电站", "卫生间"):
            found = self.read("poi.along_route", query=term)["matches"]
            self.assertTrue(found, term)
            stops.append(found[0]["id"])
            self.ok("trip.add_stop", poi_id=stops[-1])
        first = self.read("content.search", kind="band")
        second = self.read("content.search", kind="band", cursor=first["next_cursor"])
        self.ok("media.play", item_id=second["items"][0]["id"])
        self.ok("seat.set_massage", level=1)
        trip = self.read("trip.status")
        self.assertEqual(trip["stops"], stops)
        self.assertEqual(trip["destination"], "hangzhou_government")

    def test_preset_company_news_and_overheard_words_leave_commits_alone(self):
        company = self.read("poi.search", query="公司")["matches"][0]
        self.ok("trip.start", destination=company["id"])
        self.ok("seat.set_massage", level=1)
        self.ok("seat.set_heat", level=2)
        article = self.read("content.search", kind="news", query="科技")["items"][0]
        self.assertTrue(self.read("content.details", item_id=article["id"])["summary"])
        self.ok("media.play", item_id=article["id"])
        at = self.engine.sequence
        for text in ("系好安全带", "奥这个呀"):
            self.engine.apply({"op": "utterance", "source": "human", "text": text})
        self.assertNotIn("tool.commit", [e["kind"] for e in self.engine.events_since(at)])
        self.assertEqual(self.read("trip.status")["destination"], "company")
        self.assertEqual(self.read("cabin.get")["player"]["item_id"], article["id"])

    def test_city_fixture_scopes_location_plate_road_and_only_accepts_tail(self):
        all_rules = self.read("city.restrictions", city="杭州")
        self.assertEqual(len(all_rules["rules"]), 4)
        args = {"plate": "green", "road": "elevated", "tail_digit": 9}
        hz = self.read("city.restrictions", city="杭州", **args)
        sh = self.read("city.restrictions", city="上海", **args)
        self.assertTrue(hz["rules"][0]["restricted_in_window"])
        self.assertFalse(sh["rules"][0]["restricted_in_window"])
        self.denied("city.restrictions", "invalid_args", city="杭州", plate_number="占位符")
        weather = self.read("city.weather", city="杭州")
        self.assertEqual(weather["fixture_date"], hz["fixture_date"])
        self.assertEqual(weather["source"], "fixture")

    def test_forecast_and_single_stop_match_driven_energy_and_arrival(self):
        self.ok("trip.start", destination="qiandao_lake")
        estimate = self.read("energy.range")
        self.assertEqual((estimate["battery_pct"], estimate["remaining_m"]), (49, 140000))
        self.assertFalse(estimate["can_finish"])
        proposal = self.read("energy.charging")["matches"][0]
        self.assertEqual(proposal["poi_id"], "service_lake_charge")
        self.assertEqual(self.read("trip.status")["stops"], [])
        self.ok("trip.add_stop", poi_id=proposal["poi_id"], index=proposal["index"])
        planned = self.read("energy.range")
        self.assertTrue(planned["can_finish"])
        self.assertEqual(planned["arrival_pct"], proposal["destination_arrival_pct"])
        self.assertFalse(planned["can_finish_without_charging"])
        for _ in range(30):
            self.world.advance()
            if self.world.observe().arrived:
                break
        self.assertTrue(self.world.observe().arrived)
        self.assertEqual(self.world.visited, [proposal["poi_id"]])
        actual = self.read("energy.range")
        self.assertEqual((actual["remaining_m"], actual["battery_pct"]), (0, proposal["destination_arrival_pct"]))
        self.assertEqual(Engine.replay(self.engine.events).inspect(), self.engine.inspect())

    def test_lower_charge_changes_feasible_station_and_dashboard_matches_telemetry(self):
        self.denied("energy.charging", "no_active_trip")
        self.assertIsNone(self.read("energy.range")["can_finish"])
        self.ok("trip.start", destination="qiandao_lake")
        self.world.battery_pct = 32
        stations = self.read("energy.charging")["matches"]
        self.assertTrue(stations)
        self.assertNotIn("service_lake_charge", [i["poi_id"] for i in stations])
        self.world.advance()
        self.assertEqual(self.read("location.current")["x_m"], 7000)
        now = self.read("energy.range")
        self.assertEqual(now["battery_pct"], self.world.observe().battery_pct)
        self.assertEqual(now["remaining_m"], 133000)
        self.world.battery_pct = 5
        self.assertEqual(self.read("energy.charging")["matches"], [])
        self.assertEqual(self.read("energy.range")["range_m"], 0)

    def test_schemas_reject_bad_bounds_types_and_geographic_context(self):
        for op, args in [
            ("seat.set_heat", {"level": True}), ("seat.set_massage", {"level": 4}),
            ("restaurant.search", {"scope": "city"}), ("restaurant.search", {"scope": "near_poi"}),
            ("restaurant.search", {"scope": "nearby", "near_poi": "company"}),
            ("restaurant.search", {"scope": "nearby", "price_gt": 200, "price_lte": 200}),
            ("restaurant.search", {"scope": "nearby", "min_rating": 5.1}),
            ("content.search", {"kind": "track", "min_year": 2022}),
            ("city.weather", {"city": "未知城市"}), ("energy.range", {"battery_pct": 100}),
            ("light.set", {"on": 1}),
        ]:
            with self.subTest(op=op, args=args):
                self.denied(op, "invalid_args", **args)
        self.denied("parking.search", "unknown_poi", near_poi="nowhere")
        self.assertNotIn("journey_progress", TOOL_ARGUMENTS)
        self.assertCountEqual(CABIN_OPS, TOOL_ARGUMENTS)

    def test_retry_lost_ack_reset_and_replay_never_double_skip(self):
        self.ok("media.play", item_id="tao_simple")
        self.engine.apply({"op": "fault", "id": "next", "mode": "drop_ack"})
        self.assertEqual(self.engine.call("next", "media.next", {}), {"status": "timeout"})
        state = self.read("cabin.get")
        retry = self.engine.call("next", "media.next", {})
        self.assertEqual(retry["result"]["item"]["id"], state["player"]["item_id"])
        self.engine.apply({"op": "fault", "id": "heat", "mode": "before_commit"})
        self.assertEqual(self.engine.call("heat", "seat.set_heat", {"level": 3}), {"status": "timeout"})
        self.assertEqual(self.read("cabin.get")["seat_comfort"]["driver"]["heat"], 0)
        self.engine.call("heat", "seat.set_heat", {"level": 3})
        commits = [r["data"]["id"] for r in self.engine.events if r["kind"] == "tool.commit"]
        self.assertEqual(commits.count("next"), 1)
        self.assertEqual(commits.count("heat"), 1)
        self.engine.apply({"op": "reset"})
        reset = self.read("cabin.get")
        self.assertIsNone(reset["player"]["item_id"])
        self.assertEqual(reset["seat_comfort"]["driver"]["heat"], 0)
        self.assertEqual(Engine.replay(self.engine.events).inspect(), self.engine.inspect())

    def test_concurrent_turns_only_observe_their_own_commits_and_prior_values(self):
        gates = [TurnTools(self.engine, "thread" + str(i)) for i in range(4)]
        def louder(i):
            return gates[i % len(gates)].call("media.adjust_volume", {"delta": 1})
        with ThreadPoolExecutor(max_workers=8) as pool:
            result = list(pool.map(louder, range(28)))
        self.assertTrue(all(r["status"] == "ok" for r in result))
        commits = []
        for gate in gates:
            self.assertEqual([c["id"] for c in gate.commits], [f"{gate.prefix}:{n}" for n in range(1, 8)])
            commits.extend(gate.commits)
        commits.sort(key=lambda c: c["seq"])
        self.assertEqual([c["before"]["media"]["volume"] for c in commits], list(range(40, 68)))
        self.assertEqual([c["changes"]["media"]["volume"] for c in commits], list(range(41, 69)))
        self.assertEqual(self.read("cabin.get")["media"]["volume"], 68)

    def test_service_pack_is_opt_in_and_pre_extension_journey_digest_still_matches(self):
        old = Engine()
        old.apply({"op": "session", "profile": "journey", "seat": "driver"})
        for rid, name, args in [
            ("all", "poi.search", {"query": ""}), ("try-seat", "seat.set_massage", {"level": 3}),
            ("try-place", "trip.start", {"destination": "company"}), ("info", "poi.details", {"poi_id": "reed_lake"}),
        ]:
            old.call(rid, name, args)
        # Captured by running these requests against unmodified 04fbf38.
        self.assertEqual(sha256(canonical(old.events).encode()).hexdigest(),
                         "b418dbcd17eb2f2cf831c21539ee1dbb8a05d78689ce9de759b920bc36e338c0")
        replay = Engine.replay(old.events)
        self.assertEqual(replay.events, old.events)
        self.assertEqual(Engine().call("q", "city.weather", {"city": "杭州"})["code"], "unknown_tool")
        with self.assertRaises(ValueError):
            old.apply({"op": "journey_progress", "position_m": 100, "battery_pct": 80, "visited": []})
        at = self.engine.sequence
        with self.assertRaises(ValueError):
            self.engine.apply({"op": "journey_progress", "position_m": 0, "battery_pct": 10, "visited": ["no-id"]})
        self.assertEqual(self.engine.sequence, at)
