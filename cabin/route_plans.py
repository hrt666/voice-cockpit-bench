"""Deterministic, session-local tickets for options actually shown by a preview."""

import hashlib
import json
import re
from copy import deepcopy

from .domain import DomainError
from .navigation import PREFERENCES


BATCHES = {
    "all": PREFERENCES,
    "ab": ("fastest", "shortest"),
    "ac": ("fastest", "avoid_tolls"),
}
PLAN_PATTERN = re.compile(r"plan-([0-9]+)-([0-9]+)-([0-9]+)-[0-9a-f]{32}")


def _digest(value):
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.blake2b(canonical.encode("utf-8"), digest_size=16).hexdigest()


class RoutePlans:
    """Only the trusted engine may issue, refresh, or invalidate route suggestions."""

    def __init__(self, epoch):
        self.epoch = epoch
        self.revision = 0
        self.candidate_generation = 0
        self.batch = "all"
        # Persist issuance stamps for precise rejections. Only the current
        # route and display revision retain complete option payloads.
        self._issued = {}
        self._option_stamps = {}
        self._options = {}

    def changed(self):
        self.revision += 1
        self._options.clear()

    def refresh(self, batch="all"):
        if not isinstance(batch, str) or batch not in BATCHES:
            raise DomainError("invalid_args", "候选批次必须是 all、ab 或 ac。")
        self.batch = batch
        self.candidate_generation += 1
        self._options.clear()

    def preview(self, result):
        """Register the visible options of an engine-generated v2 preview."""
        alternatives = [
            deepcopy(option) for option in result["alternatives"]
            if option["preference"] in BATCHES[self.batch]
        ]
        preferred = result["selected"]["preference"]
        generation = self.candidate_generation
        fingerprint = _digest([preferred, alternatives])
        plan_id = f"plan-{self.epoch}-{self.revision}-{generation}-{fingerprint}"
        self._issued[plan_id] = (self.revision, generation)

        options = {}
        visible = []
        selected = None
        for ordinal, option in enumerate(alternatives, 1):
            option_id = "option-" + _digest([plan_id, option])
            self._option_stamps[option_id] = (self.revision, generation)
            options[option_id] = option
            # The route fingerprint can explain continuity across presentations;
            # only the batch-scoped option_id is accepted for a selection.
            route_id = "route-" + _digest(option)
            item = {**deepcopy(option), "route_id": route_id, "option_id": option_id, "ordinal": ordinal}
            visible.append(item)
            if option["preference"] == preferred:
                selected = deepcopy(item)
        self._options[plan_id] = options
        return {
            "plan_id": plan_id, "route_revision": self.revision,
            "candidate_generation": generation, "selected": selected, "alternatives": visible,
        }

    def _require_current(self, stamp):
        revision, generation = stamp
        if revision != self.revision:
            raise DomainError("stale_plan", "行程已改变，请重新预览。")
        if generation != self.candidate_generation:
            raise DomainError("stale_candidates", "候选列表已刷新，请重新获取并向用户展示后再选择。")

    def choose(self, args, current_trip, profile):
        """Return a commit proposal for one issued plan/option pair. No side effects."""
        if not isinstance(args, dict) or set(args) != {"plan_id", "option_id"}:
            raise DomainError("invalid_args", "选择必须且只能提供计划编号和候选编号。")
        if any(not isinstance(value, str) or not value.strip() for value in args.values()):
            raise DomainError("invalid_args", "计划编号和候选编号必须是非空字符串。")
        if profile == "basic":
            raise DomainError("offline", "基础配置模拟地图服务离线。")
        plan_id, option_id = args["plan_id"], args["option_id"]
        stamp = self._issued.get(plan_id)
        if stamp is None:
            # A reset destroys all issued payloads. Recognize the epoch tag for
            # an explanatory rejection only; it never authorizes a selection.
            marker = PLAN_PATTERN.fullmatch(plan_id)
            if marker and marker.group(1) != str(self.epoch):
                raise DomainError("stale_plan", "会话已改变，请重新预览。")
            raise DomainError("unknown_plan", "当前会话没有签发此计划，请先预览。")
        self._require_current(stamp)
        option = self._options[plan_id].get(option_id)
        if option is None:
            # A fresh plan ID paired with a prior display's option is stale too.
            if option_id in self._option_stamps:
                self._require_current(self._option_stamps[option_id])
            raise DomainError("unknown_option", "该候选编号不属于此计划当前展示的列表。")
        if current_trip["status"] != "idle":
            raise DomainError("trip_exists", "请先结束当前行程。")
        trip = {**deepcopy(option), "status": "active"}
        return {"trip": trip, "navigation": {"destination": trip["destination"]}}, deepcopy(trip)
