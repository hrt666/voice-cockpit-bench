"""Exercise issued route choices across engine, view translation, retries and replay."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from cabin.engine import Engine
from cabin.registry import dispatch


class RouteFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.sim = Engine()

    def preview(self, request_id="see", sim=None):
        engine = self.sim if sim is None else sim
        args = {"destination": "north_station", "stops": ["lake_park"]}
        reply = engine.call(request_id, "trip.preview", args)
        self.assertEqual("ok", reply["status"], reply)
        return reply["result"]

    def choose(self, plan, ordinal, request_id, view="flat", sim=None):
        engine = self.sim if sim is None else sim
        option = next(item for item in plan["alternatives"] if item["ordinal"] == ordinal)
        args = {"request_id": request_id, "plan_id": plan["plan_id"], "option_id": option["option_id"]}
        if view == "grouped":
            return dispatch(engine, view, "navigation_control", {**args, "action": "select_alternative"})
        return dispatch(engine, view, "trip.select_alternative", args)

    def rows(self, request_id, kind):
        return [row for row in self.sim.events
                if row["kind"] == kind and row["data"].get("id") == request_id]

    def manual_destination(self, poi_id):
        self.sim.apply({"op": "manual", "domain": "navigation", "args": {"poi_id": poi_id}})

    def assert_rejected(self, response, code, request_id):
        self.assertEqual(("rejected", code), (response["status"], response.get("code")), response)
        self.assertTrue(self.rows(request_id, "tool.reject"))
        self.assertEqual([], self.rows(request_id, "tool.commit"))
        self.assertEqual([], self.rows(request_id, "cabin.display"))

    def test_same_revision_replaces_second_alternative_and_rejects_old_selection(self):
        self.sim.apply({"op": "route_candidates", "batch": "ab"})
        old = self.preview("ab")
        before = self.sim.inspect()["state"]["trip"]
        self.sim.apply({"op": "route_candidates", "batch": "ac"})
        new = self.preview("ac")
        self.assertEqual(old["route_revision"], new["route_revision"])
        self.assertNotEqual(old["candidate_generation"], new["candidate_generation"])
        self.assertNotEqual(old["plan_id"], new["plan_id"])
        self.assertEqual([1, 2], [o["ordinal"] for o in old["alternatives"]])
        self.assertEqual([1, 2], [o["ordinal"] for o in new["alternatives"]])
        a, b = old["alternatives"]
        new_a, c = new["alternatives"]
        self.assertEqual(a["preference"], new_a["preference"])
        self.assertNotEqual(b["preference"], c["preference"])
        self.assertNotEqual(b["option_id"], c["option_id"])
        self.assert_rejected(self.choose(old, 2, "old-second"), "stale_candidates", "old-second")
        self.assertEqual(before, self.sim.inspect()["state"]["trip"])
        mixed = self.sim.call("mixed", "trip.select_alternative",
                              {"plan_id": new["plan_id"], "option_id": b["option_id"]})
        self.assert_rejected(mixed, "stale_candidates", "mixed")
        other = self.sim.call("other-preview", "trip.preview", {"destination": "tech_plaza"})["result"]
        current_mismatch = self.sim.call("different-plan", "trip.select_alternative", {
            "plan_id": new["plan_id"], "option_id": other["alternatives"][1]["option_id"],
        })
        self.assert_rejected(current_mismatch, "unknown_option", "different-plan")
        self.assertEqual([], [e for e in self.sim.events if e["kind"] == "tool.commit"])
        self.assertEqual("ok", self.choose(new, 2, "fresh-second")["status"])
        trip = self.sim.call("read", "trip.status", {})["result"]
        self.assertEqual(("north_station", ["lake_park"], c["preference"]),
                         (trip["destination"], trip["stops"], trip["preference"]))
        self.assertEqual(1, len(self.rows("fresh-second", "tool.commit")))

    def test_trusted_manual_route_invalidates_old_plan_before_any_selection_commit(self):
        plan = self.preview()
        self.manual_destination("south_station")
        self.assert_rejected(self.choose(plan, 1, "stale"), "stale_plan", "stale")
        self.assertEqual("south_station", self.sim.observe()["navigation"]["destination"])
        self.assertFalse(any(row["kind"] == "tool.commit" for row in self.sim.events))
        self.assertEqual(1, sum(row["kind"] == "manual.commit" for row in self.sim.events))

    def test_returning_to_identical_idle_state_does_not_revive_old_plan(self):
        before = self.sim.inspect()["state"]["trip"]
        old = self.preview()
        self.manual_destination("south_station")
        self.manual_destination(None)
        self.assertEqual(before, self.sim.inspect()["state"]["trip"])
        self.assert_rejected(self.choose(old, 1, "stale"), "stale_plan", "stale")
        fresh = self.preview("new")
        self.assertGreater(fresh["route_revision"], old["route_revision"])
        self.assertEqual("ok", self.choose(fresh, 1, "apply")["status"])

    def test_unrelated_cabin_changes_do_not_expire_route_choice(self):
        plan = self.preview()
        self.sim.apply({"op": "manual", "domain": "climate", "args": {"seat": "passenger", "celsius": 24}})
        self.sim.apply({"op": "advance", "ticks": 3})
        self.sim.call("media", "media.set", {"volume": 35})
        self.assertEqual("ok", self.choose(plan, 1, "choose")["status"])
        snapshot = self.sim.observe()
        self.assertEqual("north_station", snapshot["navigation"]["destination"])
        self.assertEqual(24, snapshot["climate"]["passenger"])
        self.assertEqual(35, snapshot["media"]["volume"])

    def test_lost_receipt_retry_across_views_does_not_overwrite_later_manual_route(self):
        plan = self.preview()
        self.sim.apply({"op": "fault", "id": "pick", "mode": "drop_ack"})
        self.assertEqual({"status": "timeout"}, self.choose(plan, 2, "pick", view="grouped"))
        self.assertEqual("north_station", self.sim.observe()["navigation"]["destination"])
        self.manual_destination("south_station")
        self.assertEqual("ok", self.choose(plan, 2, "pick", view="flat")["status"])
        self.assertEqual("south_station", self.sim.observe()["navigation"]["destination"])
        self.assertEqual(1, len(self.rows("pick", "tool.commit")))
        self.assertEqual(1, len(self.rows("pick", "tool.deduplicated")))
        self.assertLess(self.rows("pick", "tool.commit")[0]["seq"], self.rows("pick", "tool.timeout")[0]["seq"])

    def test_precommit_timeout_revalidates_after_background_refresh(self):
        self.sim.apply({"op": "route_candidates", "batch": "ab"})
        plan = self.preview()
        self.sim.apply({"op": "fault", "id": "pick", "mode": "before_commit"})
        self.assertEqual({"status": "timeout"}, self.choose(plan, 2, "pick"))
        self.assertIsNone(self.sim.observe()["navigation"]["destination"])
        self.sim.apply({"op": "route_candidates", "batch": "ac"})
        self.assert_rejected(self.choose(plan, 2, "pick", view="grouped"), "stale_candidates", "pick")
        self.assertIsNone(self.sim.observe()["navigation"]["destination"])
        self.assertEqual([], self.rows("pick", "tool.deduplicated"))

    def test_two_competing_options_only_commit_one_route(self):
        plan = self.preview()
        ready = Barrier(2)

        def compete(ordinal):
            ready.wait(timeout=4)
            return self.choose(plan, ordinal, f"choice-{ordinal}")

        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(compete, ordinal) for ordinal in (1, 2)]
            replies = [f.result(timeout=5) for f in futures]
        self.assertCountEqual(["ok", "rejected"], [r["status"] for r in replies])
        winner = next(i for i, result in enumerate(replies, 1) if result["status"] == "ok")
        commits = [e["data"]["id"] for e in self.sim.events if e["kind"] == "tool.commit"]
        self.assertEqual([f"choice-{winner}"], commits)
        winner_option = next(o for o in plan["alternatives"] if o["ordinal"] == winner)
        self.assertEqual(winner_option["preference"], self.sim.inspect()["state"]["trip"]["preference"])
        self.assertEqual(self.sim.events, Engine.replay(self.sim.events).events)

    def test_reset_and_replay_do_not_rebind_previous_epoch_ids(self):
        old = self.preview("same-preview")
        self.sim.apply({"op": "reset"})
        fresh = self.preview("same-preview")
        self.assertNotEqual(old["plan_id"], fresh["plan_id"])
        rows = self.sim.events
        self.assertEqual({3}, {row["v"] for row in rows})
        rebuilt = Engine.replay(rows)
        self.assertEqual(rows, rebuilt.events)
        for engine in (self.sim, rebuilt):
            rejected = self.choose(old, 2, "old", sim=engine)
            self.assertEqual("rejected", rejected["status"])
            self.assertIsNone(engine.observe()["navigation"]["destination"])
            self.assertEqual("ok", self.choose(fresh, 2, "current", sim=engine)["status"])
        self.assertEqual(self.sim.events, rebuilt.events)
        self.assertEqual(self.sim.inspect(), rebuilt.inspect())
