"""Select a passenger utterance from authored goals and already observed interaction events.

choose_utterance(intents, timeline, now_ms=..., seed=...) is stateless. The host
owns the clock, executes actions, and records accepted user.utterance events.
No predicted service result, playback queue or evaluator input is consulted.
"""

import hashlib
import re
from copy import deepcopy


def _rank(seed, *keys):
    return hashlib.sha256("\0".join(map(str, (seed, *keys))).encode()).digest()


class _Observed:
    """Passenger-visible facts at this instant, with the journal order as provenance."""

    def __init__(self, intents, timeline, now):
        goals = {goal["id"]: goal for goal in intents}
        self.said = {}
        self.pending = {}
        self.playing = {}
        self.segments = []
        self.feedback = {}
        self.stopped = {}
        self.source = {}
        self.references = {}
        self.prerequisites = {}
        self.start = None
        self.now = now
        for row in timeline:
            data = row["data"]
            if data.get("virtual_ms", 0) > now:
                continue
            kind, order = row["kind"], row["order"]
            source = data.get("step_id") or self.source.get(data.get("cause_order"))
            self.source[order] = source
            if kind in ("interaction.started", "runner.started"):
                self.start = order
                self.prerequisites["media_queue"] = order if data.get("media_queue") else None
            elif kind == "world.media_queue":
                ready = data.get("available") is True and data.get("item_id")
                self.prerequisites["media_queue"] = order if ready else None
            elif kind == "user.utterance" and source:
                self.said[source] = row
                if "reference_orders" in data:
                    anchors = set(data["reference_orders"])
                    self.references[source] = [r for r in self.segments if r["order"] in anchors]
                else:
                    # A text-only history can recover an earlier decision only
                    # when its exact spoken option can be identified.
                    options = goals.get(source, {}).get("options", [])
                    matches = [o for i, o in enumerate(options) if o["text"] == data.get("text")
                               and data.get("option_index", i) == i]
                    if len(matches) == 1:
                        refs = [a["args"]["ref"] for a in matches[0]["actions"] if "ref" in a["args"]]
                        self.references[source] = [r for ref in refs for r in self.reference(ref)]
            elif kind == "task.pending":
                self.pending[data["task_id"]] = row
                self.feedback.pop(data["scope"], None)
            elif kind in ("task.cancelled", "task.completed"):
                current = self.pending.get(data["task_id"])
                if current and current["data"]["revision"] == data["revision"]:
                    del self.pending[data["task_id"]]
            elif kind in ("speech.started", "speech.resumed"):
                self.stopped.pop(data["playback_id"], None)
                self.playing[data["scope"]] = (data["playback_id"], None)
            elif kind in ("speech.segment", "speech.interrupted", "speech.finished"):
                if kind == "speech.finished":
                    self.stopped.pop(data["playback_id"], None)
                scope = data["scope"]
                current = self.playing.get(scope)
                if not current or current[0] != data["playback_id"]:
                    continue
                if kind == "speech.segment":
                    # The playback adapter emits this span only after the sink
                    # accepted the samples. A queued label is not audible evidence.
                    if (data.get("observation") != "sink_acknowledged_pcm"
                            or not 0 <= data.get("start_sample", -1) < data.get("end_sample", -1)):
                        continue
                    self.segments.append(row)
                    self.playing[scope] = (current[0], row)
                    self.feedback[scope] = row
                else:
                    if kind == "speech.interrupted":
                        cursor = data.get("cursor") or {}
                        if (data.get("observation") != "sink_acknowledged_pcm"
                                or cursor.get("playback_id") != current[0]
                                or data.get("remaining_samples", 0) <= 0):
                            continue
                        if current[1] is not None:
                            self.stopped[current[0]] = (self.source[current[1]["order"]], row)
                    del self.playing[scope]

    def window(self, when):
        kind, scope = when["kind"], when.get("thread", when.get("scope"))
        if kind == "any":
            return max((r["order"] for r in self.said.values()), default=self.start)
        if kind == "start":
            return None if self.said else self.start
        if kind in ("task_active", "task.pending"):
            rows = [r for r in self.pending.values() if r["data"]["scope"] == scope]
            row = max(rows, key=lambda r: r["order"], default=None)
        elif kind in ("playback_active", "speech.segment"):
            row = self.playing.get(scope, (None, None))[1]
            if row and row["data"].get("remaining_samples", 0) <= 0:
                return None
        elif kind == "feedback":
            row = self.feedback.get(scope)
        else:
            return None
        if row is None:
            return None
        data = row["data"]
        if "min_items" in when:
            heard = {s["data"]["item_id"] for s in self.segments if s["data"].get("item_id")
                     and s["data"].get("playback_id") == data.get("playback_id")}
            if len(heard) < when["min_items"]:
                return None
        if any(k in when and when[k] != data.get(k) for k in ("ordinal", "revision")):
            return None
        if self.now < data["virtual_ms"] + when.get("delay_ms", 0):
            return None
        return row["order"]

    def reference(self, ref):
        kind, source = ref["kind"], ref["from"]
        visible = [r for r in self.segments if self.source[r["order"]] == source and r["data"].get("item_id")]
        if kind == "heard_current":
            rows = [r for _, r in self.playing.values() if r and r in visible]
            return rows if len(rows) == 1 else []
        if kind == "by_rating":
            rating = ref["rating"]
            # Restrict prose matching to an explicitly spoken rating, never a price.
            token = re.escape(str(rating))
            pattern = rf"(?:评分\s*{token}(?![.\d])|(?<![.\d]){token}\s*分)"
            rows = [r for r in visible if r["data"].get("rating") == rating
                    or re.search(pattern, r["data"].get("text", ""))]
            return rows[-1:] if len({r["data"]["item_id"] for r in rows}) == 1 else []
        if kind in ("presented_choice", "presented_choices"):
            # Let a comparison reach the next item while the list is still
            # playing. A genuinely completed one-item list remains usable.
            current = any(r and r in visible and r["data"].get("remaining_samples", 0) > 0
                          for _, r in self.playing.values())
            if current and len({r["data"]["item_id"] for r in visible}) < 2:
                return []
            return visible[:1] if kind == "presented_choice" else visible
        if kind == "presented_batch":
            return visible
        if kind in ("last_asked", "rejected_batch", "previous_destination"):
            return self.references.get(source, [])
        if kind == "other_presented":
            selected = self.references.get(source, [])
            if not selected:
                return []
            chosen = selected[0]["data"]
            return [r for r in self.segments if r["data"].get("playback_id") == chosen["playback_id"]
                    and r["data"].get("item_id") and r["data"]["item_id"] != chosen["item_id"]]
        if kind == "interrupted_cursor":
            stops = [row for step, row in self.stopped.values() if step == source]
            return stops if len(stops) == 1 else []
        if kind == "current_route":
            # The passenger can ask about a route already requested, even while
            # navigation is pending. This provides no claim of tool completion.
            return [self.said[source]] if source in self.said else []
        return []


def choose_utterance(intents, timeline, *, now_ms, seed=0):
    """Return one eligible spoken option, or None if the host should wait.

    Pass the module 3 interaction.intents (or a subset of possible goals) and
    the module 5 journal prefix. The returned reference_orders are passenger
    evidence for the host ledger, not resolved tool arguments for the assistant.
    """
    seen = _Observed(intents, timeline, now_ms)
    choices = []
    for goal in intents:
        key = goal["id"]
        if key in seen.said or not all(parent in seen.said for parent in goal["after"]):
            continue
        when = goal["when"]
        trigger = seen.window(when)
        if trigger is None and not (when["kind"] in ("start", "any") and not seen.said):
            continue
        if when.get("source_step"):
            frontier = max((seen.said[k]["order"] for k in goal["after"]), default=0)
            if not trigger or trigger <= frontier or seen.source.get(trigger) != when["source_step"]:
                continue
        audience = goal["addressee"]
        if audience not in ("assistant", "passenger", "backchannel"):
            continue
        for index, option in enumerate(goal["options"]):
            requirement = option.get("requires")
            observed = seen.prerequisites.get(requirement)
            if requirement is not None and observed is None:
                continue
            actions = option["actions"]
            if audience != "assistant" and actions:
                continue
            references = [seen.reference(a["args"]["ref"]) for a in actions if "ref" in a["args"]]
            if not all(references):
                continue
            anchors = sorted({r["order"] for group in references for r in group})
            cause = trigger
            if when["kind"] == "any":
                cause = max((o for o in (trigger, observed, *anchors) if o is not None), default=None)
            # Opportunity-specific requests take precedence over flexible ones;
            # independent goals and alternative phrasings vary reproducibly.
            priority = (goal.get("optional", False), when["kind"] == "any",
                        _rank(seed, key), _rank(seed, key, index))
            decision = {"step_id": key, "option_index": index, "text": option["text"], "addressee": audience,
                        "actions": deepcopy(actions), "trigger_order": cause, "reference_orders": anchors}
            choices.append((priority, decision))
    return min(choices, key=lambda x: x[0])[1] if choices else None
