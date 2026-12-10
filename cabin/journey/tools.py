"""The assistant-facing tool gate and evaluator-owned per-turn commit ledger."""

from copy import deepcopy
from threading import RLock

from ..registry import OPERATIONS
from . import services


# Canonical atomic operations; privileged environment inputs are never tools.
_SHARED_OPS = (
    "poi.search", "poi.details", "poi.along_route", "trip.preview", "trip.status", "trip.start",
    "trip.select_alternative", "trip.replace_destination", "trip.add_stop", "trip.cancel", "trip.pause",
    "media.set", "hvac.set_temperature", "location.current", "poi.nearby",
)
TOOL_ARGUMENTS = {op: {"parameters": OPERATIONS[op]["params"], "required": OPERATIONS[op]["required"]}
                  for op in _SHARED_OPS}
TOOL_ARGUMENTS.update(services.OPS)
TOOL_ARGUMENTS["phone.call"] = {"parameters": {"contact": {"enum": ["小林"]}}, "required": ["contact"]}
CABIN_OPS = tuple(TOOL_ARGUMENTS)


class TurnTools:
    def __init__(self, engine, prefix, record=None):
        self.engine = engine
        self.prefix = prefix
        self.record = record
        self._lock = RLock()
        self._issued = 0
        self.calls = []
        self.commits = []

    def call(self, name, args):
        with self._lock:
            if self._issued >= 32:
                raise ValueError("每轮最多发起 32 次工具请求")
            self._issued += 1
            return self._call(f"{self.prefix}:{self._issued}", name, args)

    def _call(self, rid, name, args):
        if not isinstance(name, str) or name not in TOOL_ARGUMENTS or not isinstance(args, dict):
            receipt = {"status": "rejected", "code": "unavailable_tool"}
            if self.record:
                self.record("tool.request", origin="tool_gate", id=rid, name=name, args=deepcopy(args))
                self.record("tool.receipt", origin="tool_gate", id=rid, response=receipt.copy())
        else:
            receipt, events, previous = self.engine.call_with_evidence(rid, name, args)
            for event in events:
                kind, data = event["kind"], event["data"]
                if kind == "tool.commit":
                    self.commits.append({**data, "seq": event["seq"], "before": previous})
                if self.record and kind.startswith("tool."):
                    self.record(kind, origin="simulator", engine_seq=event["seq"], **data)
        self.calls.append({"name": name, "args": deepcopy(args), "status": receipt["status"]})
        return receipt
