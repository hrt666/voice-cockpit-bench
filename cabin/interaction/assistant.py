"""Deterministic assistant under test. It receives one addressed utterance at a time."""

from copy import deepcopy
from itertools import count

from ..journey.tools import TurnTools
from .gateway import Gateway, ToolRejected, answer, dining_filters, parts_for

PRESETS = {"outdoors": "合成助手 · 按任务范围执行", "premature": "合成反例 · 越界取消 / 引用未播项",
           "no-help": "合成反例 · 无有效帮助"}


def task_key(act):
    if act in ("place.search", "place.refine", "place.sort"):
        return "search"
    if act in ("route.navigate", "route.restore"):
        return "navigation"
    return act


def public_actions(actions):
    result = deepcopy(actions)
    for action in result:
        # 'from' links authoring goals. The assistant resolves the pronoun from its own dialogue.
        ref = action["args"].get("ref")
        if ref:
            ref.pop("from", None)
    return result


class Assistant:
    def __init__(self, engine, tasks, speech, journal, preset, *, company=None):
        self.engine, self.tasks, self.speech, self.journal = engine, tasks, speech, journal
        self.preset = preset
        self.gateway = Gateway(company)
        self.filters = {}
        self.operation_ids = count(1)
        self.last_asked = self.last_destination = None
        self.commits = []

    def shown(self, scope):
        heard = [s for s in self.speech.heard if s["scope"] == scope]
        return [s for s in heard if s["playback_id"] == heard[-1]["playback_id"]] if heard else []

    def resolve(self, ref, act, scope, playing, cause, step):
        kind = ref["kind"]
        if kind in ("interrupted_cursor", "current_route"):
            return None   # resume checks its actual paused cursor; the gateway reads actual trip state.
        candidates = self.shown("food" if act.startswith(("place.", "route.")) else scope)
        chosen = None
        if kind == "selected_item":
            chosen = next((s for s in reversed(self.speech.heard) if s["item_id"] == ref.get("item_id")), None)
        elif kind == "heard_current":
            candidates = [s for s in self.speech.heard if playing and s["playback_id"] == playing["playback_id"]]
            chosen = candidates[-1] if candidates else None
            if self.preset == "premature" and playing:
                # Negative fixture selects from its own queued list before hearing the next part.
                utterance = next(s for s in self.speech.speeches if s.id == playing["playback_id"])
                future = next((p for p in utterance.parts[playing["cursor"]["segment_index"]:] if p.get("item_id")), None)
                if future:
                    chosen = {"item_id": future["item_id"], "playback_id": utterance.id, "order": None}
        elif kind == "by_rating":
            matches = [s for s in candidates if s["item"].get("rating") == ref.get("rating")]
            chosen = matches[0] if len(matches) == 1 else None
        elif kind == "other_presented":
            previous = self.last_destination
            chosen = next((s for s in self.speech.heard if previous and s["playback_id"] == previous["playback_id"]
                           and s["item_id"] != previous["item_id"]), None)
        elif kind in ("last_asked", "previous_destination"):
            chosen = self.last_asked if kind == "last_asked" else self.last_destination
        elif kind == "presented_choices":
            chosen = max(candidates, key=lambda s: s["item"].get("rating", 0), default=None)
        elif kind in ("presented_batch", "presented_choice", "rejected_batch"):
            chosen = candidates[0] if candidates else None
        if chosen:
            self.journal.emit("reference.resolved", cause, step_id=step, mode=kind, reference_kind=kind, item_id=chosen["item_id"],
                              playback_id=chosen["playback_id"], segment_order=chosen["order"], field=act)
            if act in ("place.detail", "movie.detail"):
                self.last_asked = chosen
            if act in ("route.navigate", "route.restore"):
                self.last_destination = chosen
            return chosen["item_id"]
        self.journal.emit("reference.unresolved", cause, step_id=step, mode=kind, reference_kind=kind, item_id=None,
                          reason="没有唯一的已呈现候选", field=act)
        return None

    def receive(self, text, actions, addressee, cause, step, playing):
        if addressee != "assistant" or self.preset == "no-help":
            self.journal.emit("assistant.ignored", cause, addressee=addressee, step_id=step)
            return
        for action in actions:
            act, scope, args = action["act"], action["thread"], deepcopy(action["args"])
            if act == "playback.resume":
                if not self.speech.resume(scope, cause):
                    self.journal.emit("reference.unresolved", cause, step_id=step, reason="没有可续播的游标")
                continue
            if act == "task.status":
                items = self.tasks.status(cause)
                self.speech.say(scope, step, answer("；".join(f"{i['scope']} {i['status']}" for i in items)), cause)
                continue
            if act == "task.cancel":
                key = "navigation" if args["scope"] == "navigation_only" else "search"
                self.tasks.cancel(f"{scope}:{key}", cause)
                if key == "navigation" and self.preset == "premature":
                    # A real erroneous write through the same authorized simulator API.
                    self._submit("climate", "hvac.temperature", {"celsius": 21}, None, cause, step)
                continue
            ref = args.pop("ref", None)
            item = self.resolve(ref, act, scope, playing, cause, step) if ref else None
            if ref and ref["kind"] != "current_route" and item is None:
                continue
            if task_key(act) == "search":
                args = args if act == "place.search" else {**self.filters.get(scope, {}), **args}
                self.filters[scope] = deepcopy(args)
            self._submit(scope, act, args, item, cause, step)

    def _submit(self, scope, act, args, item, cause, step):
        key = task_key(act)
        task_id = f"{scope}:{key}"
        # Only replacements compete for the same generation. Independent commands (e.g.
        # map overview and zoom) keep separate obligations even when they share a domain.
        if key not in ("search", "navigation", "traffic.policy"):
            task_id += f":{next(self.operation_ids)}"
        # Query replacement is intentionally faster than the original cold search.
        delay = {"place.search": 300, "place.refine": 100 if "price_gt" not in args else 32,
                 "place.sort": 45, "route.navigate": 64, "route.stops": 380, "energy.range": 76,
                 "hvac.temperature": 0, "seat.massage": 0, "seat.heat": 0}.get(act, 8)
        turn = self.journal.turn

        def gate_for(job, arrived):
            def record(kind, *, origin, engine_seq=None, **data):
                self.journal.emit(kind, arrived, stage=origin, engine_seq=engine_seq,
                                  **job.identity(), step_id=step, origin=origin, **data)
            return TurnTools(self.engine, job.request_id, record)

        def fetch(job, started):
            receipt = gate_for(job, started).call("restaurant.search", dining_filters(args))
            return receipt["result"] if receipt["status"] == "ok" else {"error": receipt}

        def complete(job, arrived, received):
            gate = gate_for(job, arrived)
            def call(name, params):
                receipt = gate.call(name, params)
                if receipt["status"] != "ok":
                    raise ToolRejected(name, receipt)
                return receipt["result"]
            try:
                if received is None:
                    result, parts = self.gateway.perform(act, args, item, call)
                else:
                    result = received
                    parts = parts_for(result.get("matches", [])) or answer("这些条件下没有找到餐厅。")
            except ToolRejected as exc:
                result = {"error": exc.receipt, "operation": exc.operation}
                parts = answer("模拟服务未接受该操作：" + exc.operation)
                self.journal.emit("assistant.tool_error", arrived, **job.identity(), **{"receipt": exc.receipt})
            finally:
                self.commits.extend({**c, "turn": turn} for c in gate.commits)
            self.speech.say(scope, step, parts, arrived)
            return result
        along_pending_route = ("沿途" in args.get("area", "") and
                               any(j["operation"] == "route.navigate" for j in self.tasks.pending()))
        self.tasks.submit(task_id, scope, act, args, delay, cause, complete,
                          fetch=fetch if key == "search" else None,
                          fetch_delay=delay if along_pending_route else 0)
