"""Deterministic single-session cabin engine, with separate adapter and harness entry points."""

import json
from copy import deepcopy
from threading import RLock

from .domain import DomainError, initial_state, public, resolve_manual, resolve_tool
from . import registry
from .journey import services as journey_services
from .navigation import legacy_sync
from .route_plans import BATCHES, RoutePlans

ACTION_FIELDS = {
    "tool": ("id", "name", "args"),
    "speaker": ("seat",),
    "manual": ("domain", "args"),
    "fault": ("id", "mode"),
    "advance": ("ticks",),
    "utterance": ("source", "text"),
    "feedback": ("kind",),
    "reset": (),
    "session": ("profile", "seat"),
    "route_candidates": ("batch",),
    "journey_progress": ("battery_pct", "position_m", "visited"),
    "journey_media_queue": ("item_id",),
}
FEEDBACK = {
    "chime": {},
    "media_duck": {"ducked": True},
    "media_restore": {"ducked": False},
    "speech_start": {"speaking": True},
    "speech_stop": {"speaking": False},
}


def canonical(value):
    """Stable serialization also distinguishes false from 0 during replay."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def checked_text(value, label, limit=128):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{label} 需要 1 到 {limit} 个字符")
    return value


class Engine:
    """One serial writer per instance. Adapters receive call and observe only."""

    def __init__(self, profile="standard", seat="unknown"):
        self._lock = RLock()
        self._events = []
        self._tick = 0
        self._log_version = 3
        self._epoch = 0
        self._profile = "standard"
        self._service_pack = None
        self._reset_state()
        if profile != "standard" or seat != "unknown":
            session = {"op": "session", "profile": profile, "seat": seat}
            if profile == "journey":
                session["service_pack"] = journey_services.PACK
            self.apply(session)

    def _reset_state(self):
        self._state = {**initial_state(), **registry.initial_extensions(self._profile, self._service_pack)}
        self._speaker = "unknown"
        self._faults = {}
        self._requests = {}
        self._route_plans = RoutePlans(self._epoch)
        self._media_setup_open = self._service_pack == journey_services.PACK

    @property
    def speaker(self):
        """Trusted seat context for the operator console."""
        return self._speaker

    @property
    def tick(self):
        return self._tick

    def observe(self):
        with self._lock:
            return public(self._state)

    def inspect(self):
        """Harness-only snapshot. Never send this to a model."""
        with self._lock:
            return deepcopy({
                "state": self._state, "speaker": self._speaker, "tick": self._tick,
                "epoch": self._epoch, "profile": self._profile, "faults": self._faults, "requests": self._requests,
            })

    @property
    def events(self):
        return self.events_since(0)

    def events_since(self, seq):
        """Harness-only events strictly after seq (0 means the whole run)."""
        if type(seq) is not int or seq < 0:
            raise ValueError("seq 必须为非负整数")
        with self._lock:
            return deepcopy(self._events[seq:])

    @property
    def sequence(self):
        return len(self._events)

    def _record(self, kind, data):
        self._events.append({
            "v": self._log_version, "seq": self.sequence + 1, "tick": self._tick,
            "epoch": self._epoch, "kind": kind, "data": deepcopy(data),
        })

    def call(self, request_id, name, args):
        """Public adapter gateway. Seat and fault controls belong to the harness."""
        return self.apply({"op": "tool", "id": request_id, "name": name, "args": args})

    def call_with_evidence(self, request_id, name, args):
        """Harness gateway. Capture only this request's rows and preceding field values."""
        with self._lock:
            start = self.sequence
            # Domain proposals replace complete top-level fields at commit time.
            before = self._state.copy()
            receipt = self.call(request_id, name, args)
            rows = self.events_since(start)
            previous = {key: deepcopy(before[key]) for row in rows if row["kind"] == "tool.commit"
                        for key in row["data"]["changes"]}
            return receipt, rows, previous

    def _reply(self, request_id, response):
        self._record("tool.receipt", {"id": request_id, "response": response})
        return deepcopy(response)

    def _reject(self, request_id, code, detail):
        self._record("tool.reject", {"id": request_id, "code": code, "detail": detail})
        return {"status": "rejected", "code": code, "detail": detail}

    def _tool(self, action):
        rid, name, args = action["id"], action["name"], action["args"]
        if self._log_version >= 2:
            args = registry.normalize_arguments(name, args, self._service_pack)
        self._record("tool.request", {"id": rid, "name": name, "args": args})
        # A retry from another resolved seat must never redirect an own-zone command.
        key = canonical([name, args, self._speaker])
        prior = self._requests.get(rid)
        if prior is not None:
            if prior["key"] != key:
                denied = self._reject(rid, "id_conflict", "该请求编号已绑定其他参数、工具或座位。")
                return self._reply(rid, denied)
            if prior["response"] is not None:
                self._record("tool.deduplicated", {"id": rid})
                return self._reply(rid, prior["response"])
        else:
            prior = self._requests[rid] = {"key": key, "response": None}
        fault = self._faults.pop(rid, None)
        try:
            if self._log_version == 1 or (
                self._log_version == 2 and name in ("location.current", "trip.select_alternative")
            ):
                # Those names were unknown when v2 logs were produced.
                changes, result = resolve_tool(name, args, self._state, self._speaker)
            else:
                changes, result = registry.resolve(
                    name, args, self._state, self._speaker, self._profile, plans=self._route_plans
                )
        except DomainError as err:
            prior["response"] = self._reject(rid, err.code, str(err))
            return self._reply(rid, prior["response"])

        if fault == "before_commit":
            self._record("tool.timeout", {"id": rid, "phase": "before_commit"})
            return {"status": "timeout"}
        if self._log_version >= 3 and name == "trip.preview":
            # Issue tickets only after the pre-commit fault gate. This is session
            # bookkeeping for a read; it never starts or edits guidance.
            result = self._route_plans.preview(result)
        if registry.is_query(name, self._service_pack):
            self._record("tool.query", {"id": rid, "name": name})
        if changes:
            self._commit(changes)
            self._record("tool.commit", {"id": rid, "name": name, "changes": changes})
        outcome = "ok"
        if name in registry.windows.OPS:
            outcome = result["outcome"]
            for item in result["items"]:
                self._record("window.result", {"id": rid, **item})
        if changes:
            self._record("cabin.display", {"id": rid, "changes": changes})
        if outcome == "rejected":
            prior["response"] = self._reject(rid, "all_targets_rejected", "所有选定车窗均被拒绝。")
            prior["response"]["result"] = result
        else:
            prior["response"] = {"status": outcome, "result": result}
        if fault == "drop_ack":
            self._record("tool.ack_lost", {"id": rid})
            self._record("tool.timeout", {"id": rid, "phase": "awaiting_receipt"})
            return {"status": "timeout"}
        return self._reply(rid, prior["response"])

    def _commit(self, changes):
        # Derive the richer trip on legacy writes as part of the same commit.
        # Keep the v1 record/receipt shape so historical MVP logs still replay.
        self._state.update(legacy_sync(changes, self._state))
        self._state.update(changes)
        if self._log_version >= 3 and ("navigation" in changes or "trip" in changes):
            # Includes legacy and manual writes, also if a later acknowledgement is lost.
            self._route_plans.changed()

    def _validate(self, action):
        if not isinstance(action, dict) or not isinstance(action.get("op"), str):
            raise ValueError("动作需要字符串 op")
        op = action["op"]
        required = {"op", *ACTION_FIELDS.get(op, ())}
        optional = {"feedback": {"playback_id", "text"}, "session": {"service_pack"}}.get(op, set())
        if op not in ACTION_FIELDS or not required <= action.keys() <= required | optional:
            raise ValueError(f"动作或字段不受支持：{op}")
        if op in ("tool", "fault"):
            checked_text(action["id"], "id")
        if op == "tool":
            checked_text(action["name"], "name")
        elif op == "session":
            if self._log_version == 1 or self.sequence or action["profile"] not in ("standard", "basic", "journey") or action["seat"] not in ("driver", "passenger", "unknown"):
                raise ValueError("session 仅用于第一条环境输入，需给出有效配置与座位")
            if "service_pack" in action and (self._log_version < 3 or action["profile"] != "journey"
                                             or action["service_pack"] != journey_services.PACK):
                raise ValueError("offline-v1 服务包仅可在 journey 会话初始化时选择。")
        elif op == "journey_progress":
            if self._service_pack != journey_services.PACK:
                raise ValueError("旅程观测输入需要 offline-v1 会话。")
            journey_services.validate_progress(action)
        elif op == "journey_media_queue":
            if not self._media_setup_open:
                raise ValueError("仅可在 offline-v1 旅程开始前预置一次媒体队列。")
            return journey_services.initial_media_queue(action["item_id"])
        elif op == "route_candidates":
            batch = action["batch"]
            if self._log_version < 3 or not isinstance(batch, str) or batch not in BATCHES:
                raise ValueError("候选批次需为 v3 的 all、ab 或 ac")
        elif op == "manual":
            return resolve_manual(action["domain"], action["args"], self._state)
        elif op == "speaker" and action["seat"] not in ("driver", "passenger", "unknown"):
            raise ValueError("无效座位")
        elif op == "advance" and (type(action["ticks"]) is not int or action["ticks"] < 1):
            raise ValueError("ticks 必须为正整数")
        elif op == "utterance":
            if action["source"] not in ("script", "human", "agent_user"):
                raise ValueError("无效话语来源")
            checked_text(action["text"], "text", 4096)
        elif op == "feedback":
            if action["kind"] not in tuple(FEEDBACK):
                raise ValueError("无效反馈类型")
            if "playback_id" in action:
                checked_text(action["playback_id"], "playback_id")
            if "text" in action:
                if action["kind"] != "speech_start":
                    raise ValueError("只有 speech_start 可以携带计划播报文本")
                checked_text(action["text"], "text", 4096)
        elif op == "fault":
            if action["mode"] not in ("before_commit", "drop_ack"):
                raise ValueError("无效故障类型")
            if self._requests.get(action["id"], {}).get("response") is not None:
                raise ValueError("请求已完成；请选择新的请求编号")
        return None

    def apply(self, action):
        """Privileged scenario input. Invalid harness commands do not advance time."""
        with self._lock:
            return self._apply(json.loads(canonical(action)))

    def _apply(self, action):
        changes = self._validate(action)
        op = action["op"]
        if op in ("tool", "utterance", "manual", "advance", "feedback", "journey_media_queue"):
            self._media_setup_open = False
        self._tick += action["ticks"] if op == "advance" else 1
        if op == "reset":
            self._epoch += 1
        self._record("input", action)
        if op == "tool":
            return self._tool(action)
        if op == "session":
            self._profile = action["profile"]
            self._service_pack = action.get("service_pack")
            self._reset_state()
            self._speaker = action["seat"]
            self._record("environment.session", {key: value for key, value in action.items() if key != "op"})
        elif op == "journey_progress":
            progress = {key: action[key] for key in ("battery_pct", "position_m", "visited")}
            self._state["journey_progress"] = progress
            self._record("environment.journey_progress", progress)
        elif op == "journey_media_queue":
            self._state.update(changes)
            self._record("environment.journey_media_queue", {"item_id": action["item_id"], "playing": False})
        elif op == "speaker":
            self._speaker = action["seat"]
            self._record("environment.speaker", {"seat": self._speaker})
        elif op == "manual":
            self._commit(changes)
            self._record("manual.commit", {"domain": action["domain"], "changes": changes})
            self._record("cabin.display", {"changes": changes})
        elif op == "route_candidates":
            self._route_plans.refresh(action["batch"])
            self._record("environment.route_candidates", {
                "batch": action["batch"], "route_revision": self._route_plans.revision,
                "candidate_generation": self._route_plans.candidate_generation,
            })
        elif op == "fault":
            self._faults[action["id"]] = action["mode"]
            self._record("environment.fault", {"id": action["id"], "mode": action["mode"]})
        elif op == "utterance":
            self._record("user.utterance", {"source": action["source"], "text": action["text"]})
        elif op == "feedback":
            kind = action["kind"]
            self._state["feedback"].update(FEEDBACK[kind])
            self._record("feedback." + kind, {
                **{k: action[k] for k in ("playback_id", "text") if k in action},
                "observation": "virtual", "playback_time_ns": None, "sample_index": None,
            })
        elif op == "reset":
            self._reset_state()
            self._record("environment.reset", {})
            self._record("cabin.display", {"changes": self.observe()})
        else:
            self._record("clock.advance", {"ticks": action["ticks"]})
        return {"status": "ok"}

    @classmethod
    def replay(cls, events, *, before_commit=None):
        """Re-execute recorded inputs and verify each derived row, including ordering."""
        rows = list(events)
        sim = cls()
        if rows:
            version = rows[0].get("v") if isinstance(rows[0], dict) else None
            if type(version) is not int or version not in (1, 2, 3):
                raise ValueError("日志版本未知")
            sim._log_version = version
        while sim.sequence < len(rows):
            start = sim.sequence
            first = rows[start]
            if not isinstance(first, dict) or first.get("kind") != "input" or "data" not in first:
                raise ValueError(f"事件 {start + 1} 应为输入")
            previous = sim._state.copy() if before_commit else None
            sim.apply(first["data"])
            expected = sim._events[start:]
            for offset, row in enumerate(expected, start):
                if offset >= len(rows) or canonical(rows[offset]) != canonical(row):
                    raise ValueError(f"重放在事件 {offset + 1} 处不一致")
                if before_commit and row["kind"] == "tool.commit":
                    before_commit(row["seq"], {key: deepcopy(previous[key]) for key in row["data"]["changes"]})
        return sim

