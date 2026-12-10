"""A historical digest checks v2 query/rejection semantics on replay."""

import hashlib
import unittest

from cabin.engine import Engine, canonical


class NavigationHistoryTests(unittest.TestCase):
    def test_replay_keeps_v2_preview_and_unknown_future_operations(self):
        request = {
            "op": "tool", "id": "old-choice", "name": "trip.select_alternative",
            "args": {"plan_id": "not-real", "option_id": "candidate"},
        }
        reason = {"code": "unknown_tool", "detail": "没有这个公开工具。"}
        events = [
            ("input", request),
            ("tool.request", {"id": request["id"], "name": request["name"], "args": request["args"]}),
            ("tool.reject", {"id": request["id"], **reason}),
            ("tool.receipt", {"id": request["id"], "response": {"status": "rejected", **reason}}),
        ]
        prefix = [{"v": 2, "seq": seq, "tick": 1, "epoch": 0, "kind": kind, "data": data}
                  for seq, (kind, data) in enumerate(events, 1)]
        old = Engine.replay(prefix)
        preview = old.call("old-preview", "trip.preview", {
            "destination": "north_station", "stops": ["lake_park"], "preference": "avoid_tolls",
        })
        self.assertEqual({"selected", "alternatives"}, set(preview["result"]))
        self.assertEqual("unknown_tool", old.call("old-location", "location.current", {})["code"])
        # Computed from the 12 rows emitted by the untouched ae37b24 baseline.
        self.assertEqual("8a6c4c58a563d4a061b925f909af1e4acd8cfc8dbba509cb979d9f50ecdbfbab",
                         hashlib.sha256(canonical(old.events).encode()).hexdigest())
        self.assertEqual(old.events, Engine.replay(old.events).events)
