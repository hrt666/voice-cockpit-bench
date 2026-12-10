"""Drive authored goal graphs against an assistant using virtual time and real simulator receipts."""

from copy import deepcopy

from ..tasks.world import TaskWorld
from .assistant import Assistant, PRESETS, public_actions
from .scheduler import Clock, Journal, Tasks
from .speech import Output


VISIBLE = {
    "interaction.started", "user.utterance", "task.pending", "task.completed", "task.cancelled",
    "speech.started", "speech.segment", "speech.interrupted", "speech.resumed", "speech.finished", "world.media_queue",
}
PUBLIC_FIELDS = {
    "virtual_ms", "cause_order", "step_id", "text", "addressee", "option_index", "reference_orders",
    "scope", "task_id", "revision", "playback_id", "ordinal", "item_id", "start_sample", "end_sample",
    "remaining_samples", "cursor", "observation", "available", "media_queue",
}


class Session:
    def __init__(self, script, user, preset, observe, offset, policy=None):
        if preset.startswith("openai:") != (policy is not None) or (policy is None and preset not in PRESETS):
            raise ValueError("交互助手需要已注册的本机预设或显式模型适配器")
        self.policy = policy
        self.model_history = []
        if user.get("mode") != "dynamic" or user.get("provider", "rules") != "rules":
            raise ValueError("交互场景需要本地合成动态乘员和交互助手夹具")
        self.script, self.user = script, user
        self.clock = Clock()
        self.journal = Journal(self.clock, offset=offset, observe=observe)
        self.tasks = Tasks(self.clock, self.journal)
        self.speech = Output(self.clock, self.journal)
        self.engine = TaskWorld(script["environment"], script["events"]).engine
        setup = script["interaction"].get("fixture", {}).get("setup", {})
        if setup.get("media_item"):
            self.engine.apply({"op": "journey_media_queue", "item_id": setup["media_item"]})
        self.initial = self.engine.inspect()["state"]
        self.assistant = Assistant(self.engine, self.tasks, self.speech, self.journal, preset,
                                   company=setup.get("company"))
        self.passenger_timeline = []
        self.goals = script["interaction"]["intents"]
        self.by_id = {g["id"]: g for g in self.goals}
        self.spoken = {}
        self.started_by = {}
        self.probe_due = False
        self.barge_due = None

    def observe(self, row):
        kind, data = row["kind"], row["data"]
        if self.policy is not None:
            if kind == "user.utterance":
                self.model_history.append({"speaker": "driver", "text": data["text"]})
            elif kind == "speech.segment":
                self.model_history.append({"speaker": "assistant", "text": data["text"], "item_id": data.get("item_id")})
            elif kind == "assistant.decision":
                self.model_history.append({"tool_calls": deepcopy(data["decision"]["calls"])})
        if kind in VISIBLE:
            self.passenger_timeline.append({"kind": kind, "order": row["order"],
                                            "data": {k: deepcopy(v) for k, v in data.items() if k in PUBLIC_FIELDS}})
        if kind == "tool.commit" and "player" in data["changes"]:
            item = data["changes"]["player"]["item_id"]
            self.journal.emit("world.media_queue", row["order"], item_id=item, available=item is not None)
        if row["kind"] == "task.pending":
            cause = data["cause_order"]
            parent = self.journal.rows[cause - self.journal.offset - 1]
            self.started_by[row["order"]] = parent["data"]["cause_order"] if parent["kind"] == "assistant.decision" else cause
        if not self.probe_due and len(self.spoken) < self.script["max_turns"]:
            self.probe_due = True
            self.clock.later(1, self.probe, input_event=True)

    def ready(self, goal):
        # For an unqualified turn allow the current reply to settle. An explicitly
        # requested refinement can enter an already pending search right away.
        if goal["when"]["kind"] != "any" or not goal["after"]:
            return True
        acts = [a["act"] for o in goal["options"] for a in o["actions"]]
        if acts and all(a in ("place.refine", "place.sort") for a in acts):
            return True
        parents = set(goal["after"])
        prior_orders = {self.spoken.get(key) for key in parents}
        if any(job.status == "pending" and self.started_by.get(job.started) in prior_orders
               for job in self.tasks.current.values()):
            return False
        return not any(s.step in parents and s.player.state in ("ready", "playing") for s in self.speech.speeches)

    def probe(self):
        from ..users.interaction import choose_utterance

        self.probe_due = False
        if len(self.spoken) >= self.script["max_turns"]:
            return
        eligible = [g for g in self.goals if self.ready(g)]
        seed = self.script["environment"]["seed"]
        move = choose_utterance(eligible, self.passenger_timeline, now_ms=self.clock.now, seed=seed)
        if not move:
            return
        goal = self.by_id[move["step_id"]]
        # Recheck the live window after the passenger's reaction time.
        when = goal["when"]
        if "reaction_ms" in when or when["kind"] == "playback_active":
            source = self.journal.rows[move["trigger_order"] - self.journal.offset - 1]
            due = source["data"]["virtual_ms"] + when.get("reaction_ms", 12)
            if self.clock.now < due:
                if self.barge_due != due:
                    self.barge_due = due
                    self.clock.later(due - self.clock.now, self.probe, input_event=True)
                return
        self.journal.turn += 1
        playing = self.speech.snapshot()
        fields = {k: deepcopy(move[k]) for k in ("step_id", "option_index", "text", "addressee", "trigger_order",
                                                  "reference_orders")}
        actions = public_actions(move["actions"])
        order = self.journal.emit("user.utterance", move["trigger_order"], stage="user",
                                  **fields, actions=actions, intent=move["step_id"], slots={"actions": actions},
                                  seat="driver", source="synthetic_goal_fixture",
                                  pending=self.tasks.pending(), playback=playing)
        self.spoken[move["step_id"]] = order
        # The adapter has acknowledged PCM up to this cursor. Side speech does not control playback.
        if self.policy is not None:
            self.model_turn(move["text"], order, move["step_id"], playing)
            return
        if playing and goal["when"]["kind"] in ("playback_active", "speech.segment") and move["addressee"] == "assistant":
            self.speech.interrupt(order)
        self.assistant.receive(move["text"], actions, move["addressee"], order, move["step_id"], playing)

    def model_turn(self, text, order, step, playing):
        from .model_tools import decode

        state = self.engine.inspect()["state"]
        observation = {
            "dialogue": self.model_history[-80:],
            "vehicle": {k: state[k] for k in ("climate", "media", "seat_comfort", "map_view", "cabin_light", "player")},
            "trip": {k: state["trip"].get(k) for k in ("status", "destination", "stops")},
            "pending": [{"channel": j["scope"], "operation": j["operation"]} for j in self.tasks.pending()],
            "playing": {k: playing[k] for k in ("scope", "last_heard_candidate")} if playing else None,
            "paused_channels": sorted(self.speech.paused),
        }
        decision = self.policy.decide(observation)
        cause = self.journal.emit("assistant.decision", order, stage="assistant", decision=decision)
        calls = decision["calls"]
        actions = []
        if isinstance(calls, list) and 0 < len(calls) <= 12:
            for call in calls:
                try:
                    action = decode(call, self.script["interaction"]["threads"])
                except (TypeError, KeyError, ValueError):
                    self.journal.emit("assistant.invalid_call", cause, stage="assistant", reason="invalid tool or arguments")
                    continue
                if action:
                    actions.append(action)
        else:
            self.journal.emit("assistant.invalid_call", cause, stage="assistant", reason="expected 1–12 tool calls")
        if not actions:
            self.journal.emit("assistant.ignored", cause, stage="assistant", step_id=step)
            return
        if playing:
            self.speech.interrupt(order)
        self.assistant.receive(text, actions, "assistant", cause, step, playing)

    def run(self):
        self.journal.on_event = self.observe
        start = self.journal.emit("interaction.started", mode="model_text" if self.policy is not None else "synthetic_deterministic", clock="virtual_ms",
                                  speech_source="synthetic_marker_pcm", physical_playback_measured=False,
                                  media_queue=self.initial.get("player", {}).get("item_id"),
                                  setup=deepcopy(self.script["interaction"].get("fixture", {}).get("setup", {})))
        item = self.initial.get("player", {}).get("item_id")
        self.journal.emit("world.media_queue", start, available=item is not None, item_id=item)
        self.clock.drain()
        self.journal.on_event = None
        missing = [g["id"] for g in self.goals if g["id"] not in self.spoken and not g["optional"]]
        self.journal.emit("interaction.finished", start, processed=list(self.spoken), unmet_steps=missing,
                          ledger_complete=True, pending=self.tasks.pending(),
                          visible_candidates=self.tasks.candidates)
        return {"timeline": self.journal.rows, "initial_state": self.initial,
                "final_state": self.engine.inspect()["state"], "engine_events": self.engine.events,
                "commits": self.assistant.commits, "unmet_steps": missing}


def run_interaction(script, *, user, assistant="outdoors", observe=None, offset=0, collect=None, policy=None):
    """Execute a validated module-3 script. An observer receives only events actually emitted."""
    session = Session(script, user, assistant, observe, offset, policy)
    try:
        return session.run()
    finally:
        if collect:
            collect(initial_state=session.initial, final_state=session.engine.inspect()["state"],
                    engine_events=session.engine.events, commits=session.assistant.commits)


def verify_replay(report):
    """Re-execute the saved configuration, including service receipts and acknowledged PCM."""
    rows = [r for r in report["timeline"] if "virtual_ms" in r["data"]]
    if not rows:
        return {"matches": False, "reason": "缺少交互事件"}
    config = report["config"]
    if "config_sha256" in report:
        from ..tasks.service import fingerprint
        if fingerprint(config) != report["config_sha256"]:
            return {"matches": False, "field": "config_sha256"}
    assistant = config["assistant"]["id"]
    policy = None
    if assistant.startswith("openai:"):
        from .openai_agent import RecordedPolicy
        policy = RecordedPolicy(rows)
    try:
        replay = run_interaction(config["scenario"]["script"], user=config["user"]["spec"],
                                 assistant=assistant, offset=rows[0]["order"] - 1, policy=policy)
    except (ValueError, KeyError, TypeError, IndexError):
        return {"matches": False, "field": "decision_or_configuration"}
    for actual, expected in zip(replay["timeline"], rows):
        if any(actual[k] != expected.get(k) for k in actual):
            return {"matches": False, "first_difference": expected["order"]}
    for field in ("initial_state", "final_state", "engine_events", "commits"):
        if replay[field] != report[field]:
            return {"matches": False, "field": field}
    return {"matches": len(rows) == len(replay["timeline"]), "events": len(rows)}
