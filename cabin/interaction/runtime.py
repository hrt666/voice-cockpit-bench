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
    def __init__(self, script, user, preset, observe, offset):
        if preset not in PRESETS or user.get("mode") != "dynamic" or user.get("provider", "rules") != "rules":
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
        if kind in VISIBLE:
            self.passenger_timeline.append({"kind": kind, "order": row["order"],
                                            "data": {k: deepcopy(v) for k, v in data.items() if k in PUBLIC_FIELDS}})
        if kind == "tool.commit" and "player" in data["changes"]:
            item = data["changes"]["player"]["item_id"]
            self.journal.emit("world.media_queue", row["order"], item_id=item, available=item is not None)
        if row["kind"] == "task.pending":
            self.started_by[row["order"]] = row["data"]["cause_order"]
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
        # The fixture passenger reacts 12 ms after hearing an entire semantic segment.
        # Recheck the live window on wake. This allows partial consumption of the next PCM segment.
        if goal["when"]["kind"] == "playback_active":
            source = self.journal.rows[move["trigger_order"] - self.journal.offset - 1]
            due = source["data"]["virtual_ms"] + 12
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
        if playing and goal["when"]["kind"] in ("playback_active", "speech.segment") and move["addressee"] == "assistant":
            self.speech.interrupt(order)
        self.assistant.receive(move["text"], actions, move["addressee"], order, move["step_id"], playing)

    def run(self):
        self.journal.on_event = self.observe
        start = self.journal.emit("interaction.started", mode="synthetic_deterministic", clock="virtual_ms",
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


def run_interaction(script, *, user, assistant="outdoors", observe=None, offset=0, collect=None):
    """Execute a validated module-3 script. An observer receives only events actually emitted."""
    session = Session(script, user, assistant, observe, offset)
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
    replay = run_interaction(config["scenario"]["script"], user=config["user"]["spec"],
                             assistant=config["assistant"]["id"], offset=rows[0]["order"] - 1)
    for actual, expected in zip(replay["timeline"], rows):
        if any(actual[k] != expected.get(k) for k in actual):
            return {"matches": False, "first_difference": expected["order"]}
    for field in ("initial_state", "final_state", "engine_events", "commits"):
        if replay[field] != report[field]:
            return {"matches": False, "field": field}
    return {"matches": len(rows) == len(replay["timeline"]), "events": len(rows)}
