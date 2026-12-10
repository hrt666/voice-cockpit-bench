"""Cooperative PCM playback with sink-acknowledged sample and candidate boundaries."""

from dataclasses import asdict, dataclass
from typing import Iterable, Protocol

from ..engine import checked_text


@dataclass(frozen=True)
class Segment:
    """PCM16 mono at 16 kHz. An optional candidate becomes referable at the segment end."""

    segment_id: str
    pcm: bytes
    candidate_id: str | None = None

    def __post_init__(self):
        checked_text(self.segment_id, "segment_id")
        if self.candidate_id is not None:
            checked_text(self.candidate_id, "candidate_id")
        if not isinstance(self.pcm, bytes) or not self.pcm or len(self.pcm) % 2:
            raise ValueError("分段须含非空且样本完整的 PCM16 字节")

    @property
    def samples(self):
        return len(self.pcm) // 2


class PlaybackSink(Protocol):
    """Synchronous. Only the consumed prefix can be retained. Control operations must acknowledge with True."""

    def start(self) -> bool: ...
    def consume(self, pcm: bytes) -> int: ...
    def interrupt(self) -> bool: ...
    def resume(self) -> bool: ...


@dataclass(frozen=True)
class PlaybackCursor:
    playback_id: str
    pause_id: int
    segment_index: int
    sample_offset: int
    consumed_samples: int


class SegmentedPlayback:
    """One serial owner. Each consume call offers at most the current segment's suffix."""

    def __init__(self, playback_id: str, segments: Iterable[Segment], sink: PlaybackSink, *, observe=None):
        self.playback_id = checked_text(playback_id, "playback_id")
        self._segments = tuple(segments)
        if not self._segments or not all(isinstance(s, Segment) for s in self._segments):
            raise ValueError("播放至少需要一个有效分段")
        if len({s.segment_id for s in self._segments}) != len(self._segments):
            raise ValueError("同一播报的 segment_id 须唯一")
        self._sink = sink
        self._observe = observe
        self._state = "ready"
        self._index = self._offset = self._consumed = self._pause_id = 0
        self._total = sum(s.samples for s in self._segments)
        self._last_candidate = None

    @property
    def state(self):
        return self._state

    @property
    def last_heard_candidate(self):
        return self._last_candidate

    @property
    def cursor(self):
        return PlaybackCursor(self.playback_id, self._pause_id, self._index, self._offset, self._consumed)

    def _event(self, kind, **data):
        if self._observe:
            self._observe(kind, playback_id=self.playback_id, observation="sink_acknowledged_pcm",
                          cursor=asdict(self.cursor), remaining_samples=self._total - self._consumed,
                          last_heard_candidate=self._last_candidate, **data)

    def _require(self, state):
        if self._state != state:
            raise ValueError(f"播放状态为 {self._state}，操作需要 {state}")

    def _sink_call(self, method, pcm=None):
        previous = self._state
        self._state = "awaiting_ack"
        try:
            if pcm is None:
                result = method()
                if result is not True:
                    raise ValueError("接收端没有确认播放控制请求")
            else:
                result = method(pcm)
                if type(result) is not int or not 0 <= result <= len(pcm) // 2:
                    raise ValueError("接收端须返回本次确认消费的 PCM 样本数")
        except Exception as err:
            # Delivery may already have happened. Retrying an uncertain cursor can duplicate PCM.
            self._state = "failed"
            self._event("playback.sink_error", operation=getattr(method, "__name__", "callback"))
            raise ValueError(f"播放接收端失败：{err}") from err
        self._state = previous
        return result

    def start(self):
        self._require("ready")
        self._sink_call(self._sink.start)
        self._state = "playing"
        self._event("playback.start")

    def consume(self, max_samples: int) -> int:
        if type(max_samples) is not int or max_samples <= 0:
            raise ValueError("消费预算须为正整数样本数")
        if self._state in ("paused", "complete"):
            return 0
        self._require("playing")
        index = self._index
        segment = self._segments[index]
        start = self._offset
        pcm = segment.pcm[2 * start:2 * (start + max_samples)]
        count = self._sink_call(self._sink.consume, pcm)
        if not count:
            return 0
        self._offset += count
        self._consumed += count
        span = {"segment_index": index, "start_sample": start, "end_sample": self._offset}
        if self._offset < segment.samples:
            self._event("playback.pcm_consumed", **span)
        else:
            self._index += 1
            self._offset = 0
            if segment.candidate_id is not None:
                self._last_candidate = segment.candidate_id
            last_segment = self._index == len(self._segments)
            if last_segment:
                self._state = "complete"
            self._event("playback.segment_heard", segment_id=segment.segment_id,
                        candidate_id=segment.candidate_id, **span)
            if last_segment:
                self._event("playback.complete")
        return count

    def interrupt(self) -> PlaybackCursor:
        self._require("playing")
        self._sink_call(self._sink.interrupt)
        self._pause_id += 1
        self._state = "paused"
        cursor = self.cursor
        self._event("playback.interrupt_ack", remaining_cursor=asdict(cursor))
        return cursor

    def resume(self, cursor: PlaybackCursor):
        self._require("paused")
        if not isinstance(cursor, PlaybackCursor) or cursor != self.cursor:
            raise ValueError("续播游标与本次暂停不匹配")
        self._sink_call(self._sink.resume)
        self._state = "playing"
        self._event("playback.resume", remaining_cursor=asdict(cursor))
