"""Trusted initial queue, ordinary media.next semantics and evaluator POI lookup."""

import unittest

from cabin.engine import Engine
from cabin.journey.places import PLACES, place_catalog
from cabin.journey.tools import TOOL_ARGUMENTS, TurnTools
from cabin.journey.world import World


SEED = {"op": "journey_media_queue", "item_id": "tao_simple"}


class FixtureSetupTests(unittest.TestCase):
    def test_paused_queue_advances_only_on_real_next_and_replays(self):
        world = World(seed=7)
        engine = world.engine
        before = engine.inspect()["state"]
        at = engine.sequence
        engine.apply(SEED)
        initial = engine.inspect()["state"]
        self.assertEqual(initial, {**before, "player": {"item_id": "tao_simple"}})
        self.assertFalse(initial["media"]["playing"])
        self.assertEqual([r["kind"] for r in engine.events_since(at)], ["input", "environment.journey_media_queue"])

        gate = TurnTools(engine, "turn")
        gate.call("map.set_view", {"mode": "overview"})
        song = gate.call("media.next", {})["result"]["item"]
        self.assertEqual((song["id"], song["title"]), ("tao_friend", "普通朋友"))
        self.assertEqual([c["name"] for c in gate.commits], ["map.set_view", "media.next"])
        self.assertEqual(gate.commits[1]["before"]["player"], initial["player"])
        self.assertFalse(gate.commits[1]["before"]["media"]["playing"])
        self.assertTrue(gate.commits[1]["changes"]["media"]["playing"])
        self.assertEqual(Engine.replay(engine.events).inspect(), engine.inspect())

    def test_absent_preset_and_reset_still_reject_empty_queue(self):
        engine = World(seed=7).engine
        self.assertEqual(engine.call("old", "media.next", {})["code"], "no_media_queue")
        self.assertNotIn("tool.commit", [r["kind"] for r in engine.events])
        engine.apply({"op": "reset"})
        engine.apply(SEED)
        engine.apply({"op": "reset"})
        self.assertIsNone(engine.inspect()["state"]["player"]["item_id"])
        self.assertFalse(engine.observe()["media"]["playing"])
        self.assertEqual(engine.call("after", "media.next", {})["code"], "no_media_queue")
        self.assertEqual(Engine.replay(engine.events).inspect(), engine.inspect())

    def test_setup_is_early_host_only_and_refuses_unplayable_items(self):
        e = World().engine
        for value in ("missing", "film_tide", "news_chip", None, [], {}):
            at = e.sequence
            with self.subTest(value=value), self.assertRaises(ValueError):
                e.apply({**SEED, "item_id": value})
            self.assertEqual(e.sequence, at)
        self.assertNotIn("journey_media_queue", TOOL_ARGUMENTS)
        self.assertEqual(TurnTools(e, "external").call("journey_media_queue", {"item_id": "tao_simple"})["code"],
                         "unavailable_tool")
        e.apply(SEED)
        at = e.sequence
        with self.assertRaises(ValueError):
            e.apply({**SEED, "item_id": "band_paper"})
        self.assertEqual(e.sequence, at)
        for previously in ({"op": "tool", "id": "q", "name": "cabin.get", "args": {}},
                           {"op": "manual", "domain": "media", "args": {"playing": True}},
                           {"op": "utterance", "source": "human", "text": "开始"}):
            e = World().engine
            e.apply(previously)
            with self.subTest(previously=previously), self.assertRaises(ValueError):
                e.apply(SEED)
        legacy = Engine()
        legacy.apply({"op": "session", "profile": "journey", "seat": "driver"})
        for e in (Engine(), Engine(profile="basic"), legacy):
            with self.assertRaises(ValueError):
                e.apply(SEED)

    def test_place_catalog_matches_every_routable_id_title_and_category(self):
        e = World().engine
        catalog = place_catalog()
        self.assertEqual(catalog.keys(), PLACES.keys())
        for pid, item in catalog.items():
            detail = e.call("lookup-" + pid, "poi.details", {"poi_id": pid})["result"]
            self.assertEqual(item, {"id": detail["id"], "title": detail["name"], "category": detail["category"]})
            self.assertEqual((item["title"], item["category"]), (PLACES[pid][0], PLACES[pid][2]))
        self.assertEqual(catalog["service_coffee"]["category"], "咖啡")
        self.assertEqual(catalog["nb_tide_house"]["title"], "潮汐甬味馆")
        catalog["service_coffee"]["category"] = "变更本地副本"
        self.assertEqual(place_catalog()["service_coffee"]["category"], "咖啡")
