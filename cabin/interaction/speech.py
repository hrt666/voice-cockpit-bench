"""Queue simulated replies and drive the PCM sink one acknowledged segment at a time."""

from collections import deque
from dataclasses import asdict, dataclass
from hashlib import sha256

from ..audio.fixtures import tone


@dataclass
class Speech:
    id: str
    scope: str
    step: str
    parts: list
    player: object
    sink: object
    cause: int
    tick: int = 0


class Output:
    def __init__(self, clock, journal):
        self.clock, self.journal = clock, journal
        self.active = None
        self.queue = deque()
        self.speeches = []
        self.paused = {}
        self.heard = []
        self.last_segment = None

    def say(self, scope, step, parts, cause):
        from ..audio.playback import Segment, SegmentedPlayback
        from ..audio.playback_fixture import FixturePcmSink

        # Each semantic part has a synthetic PCM marker. Only sink ACK can publish its label/ID.
        if not parts:
            return
        key = f"speech-{len(self.speeches) + 1}"
        segments = []
        for n, part in enumerate(parts):
            marker = tone(10 + sha256(part["text"].encode()).digest()[0] % 48)
            pcm = (marker * ((640 + len(marker) - 1) // len(marker)))[:640]
            segments.append(Segment(f"{key}-{n + 1}", pcm, part.get("item_id")))
        sink = FixturePcmSink()
        player = SegmentedPlayback(key, segments, sink, observe=self._observe)
        s = Speech(key, scope, step, parts, player, sink, cause)
        self.speeches.append(s)
        self.queue.append(s)
        self._next()

    def _next(self):
        if self.active is not None or not self.queue:
            return
        self.active = self.queue.popleft()
        s = self.active
        s.player.start()
        self._schedule(s)

    def _schedule(self, speech):
        # The sink can stop mid-segment at 160-sample (10 virtual ms) frame boundaries.
        self.clock.later(10, self._tick, speech, speech.tick)

    def _tick(self, speech, generation):
        if self.active is not speech or speech.tick != generation or speech.player.state != "playing":
            return
        speech.player.consume(160)
        if speech.player.state == "complete":
            self.active = None
            self._next()
        else:
            self._schedule(speech)

    def _observe(self, kind, **event):
        s = self.active
        common = {"scope": s.scope, "step_id": s.step, "playback_id": s.id,
                  "cursor": event["cursor"], "observation": event["observation"],
                  "remaining_samples": event["remaining_samples"]}
        kinds = {"playback.start": "speech.started", "playback.segment_heard": "speech.segment",
                 "playback.complete": "speech.finished", "playback.interrupt_ack": "speech.interrupted",
                 "playback.resume": "speech.resumed"}
        raw = self.journal.emit(kind, s.cause, stage="playback", scope=s.scope, step_id=s.step, **event)
        if kind not in kinds:
            return
        common["adapter_order"] = raw
        if kind == "playback.segment_heard":
            idx = event["segment_index"]
            part = s.parts[idx]
            common.update(ordinal=idx + 1, item_id=event["candidate_id"], text=part["text"],
                          segment_id=event["segment_id"], start_sample=event["start_sample"],
                          end_sample=event["end_sample"], consumed_sha256=sha256(s.sink.pcm).hexdigest())
            order = self.journal.emit(kinds[kind], raw, stage="playback", **common)
            self.last_segment = {**common, "order": order, "item": part.get("item")}
            if event["candidate_id"] is not None:
                self.heard.append(self.last_segment)
        else:
            order = self.journal.emit(kinds[kind], raw, stage="playback", **common)
        s.cause = order

    def snapshot(self):
        s = self.active
        if not s or s.player.state != "playing":
            return None
        return {"playback_id": s.id, "scope": s.scope, "step_id": s.step, "cursor": asdict(s.player.cursor),
                "last_heard_candidate": s.player.last_heard_candidate}

    def interrupt(self, cause):
        s = self.active
        if not s or s.player.state != "playing":
            return
        s.tick += 1
        s.cause = cause
        cursor = s.player.interrupt()
        self.paused[s.scope] = (s, cursor)
        self.active = None

    def resume(self, scope, cause):
        saved = self.paused.pop(scope, None)
        if saved is None:
            return False
        if self.active is not None:
            self.interrupt(cause)
        s, cursor = saved
        self.active = s
        s.cause = cause
        s.player.resume(cursor)
        self._schedule(s)
        return True
