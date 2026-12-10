"""TASK-08 playback probe with fictional films and deterministic PCM markers."""

from .fixtures import tone
from .pcm import describe, encode
from .playback import Segment, SegmentedPlayback

FILMS = (
    ("film-orbit", "折光轨道", "一名领航员从折射星光中重建失落的航线。"),
    ("film-tide", "潮汐来信", "潮汐观测员发现海岸电台每天收到一封来自明天的信。"),
    ("film-beacon", "雾港信标", "两名工程师在雾中的星港修复一座古老的信标。"),
)


class FixturePcmSink:
    """A synchronous in-memory consumer of S16LE samples."""

    def __init__(self):
        self.pcm = bytearray()
        self.active = False

    def start(self):
        self.active = True
        return True

    def consume(self, pcm):
        if not self.active:
            raise ValueError("已暂停的接收端收到了 PCM")
        self.pcm.extend(pcm)
        return len(pcm) // 2

    def interrupt(self):
        self.active = False
        return True

    def resume(self):
        self.active = True
        return True


def fixture_segments():
    segments = []
    for i, (candidate, _, _) in enumerate(FILMS):
        for role, samples, period in (("title", 320, 15 + i), ("intro", 640, 24 + i)):
            marker = tone(period)
            pcm = (marker * (2 * samples // len(marker) + 1))[:2 * samples]
            segments.append(Segment(f"{i + 1}-{role}", pcm, candidate if role == "title" else None))
    return tuple(segments)


def run_fixture(interrupt_after=1440):
    segments = fixture_segments()
    planned = b"".join(s.pcm for s in segments)
    if type(interrupt_after) is not int or not 0 < interrupt_after < len(planned) // 2:
        raise ValueError(f"夹具打断位置须在第 1 至 {len(planned) // 2 - 1} 个已消费样本之间")
    timeline = []

    def record(kind, **data):
        timeline.append({"order": len(timeline) + 1, "kind": kind, **data})

    sink = FixturePcmSink()
    playback = SegmentedPlayback("task-08-list", segments, sink, observe=record)
    playback.start()
    while playback.cursor.consumed_samples < interrupt_after:
        playback.consume(interrupt_after - playback.cursor.consumed_samples)
    cursor = playback.interrupt()
    prefix = bytes(sink.pcm)
    candidate = playback.last_heard_candidate
    film = next((f for f in FILMS if f[0] == candidate), None)
    reference = {"text": "这个片子大概讲了啥？", "candidate_id": candidate,
                 "title": film[1] if film else None, "answer": film[2] if film else "还没说完片名。"}
    record("fixture.reference", source="scripted_text", **reference)
    record("fixture.continue", source="scripted_text", text="你继续说")
    playback.resume(cursor)
    while playback.state == "playing":
        playback.consume(320)
    received = bytes(sink.pcm)
    if prefix != planned[:2 * interrupt_after] or received != planned:
        raise ValueError("夹具消费的暂停前缀或续播拼接与原 PCM 不一致")
    return {"schema": "cabin.audio.playback-fixture.v1", "source": "synthetic_marker_pcm",
            "clock": "acknowledged_samples", "physical_playback_measured": False,
            "segments": [{"segment_id": s.segment_id, "candidate_id": s.candidate_id,
                          **describe(s.pcm)} for s in segments],
            "planned_pcm": describe(planned), "at_interrupt": describe(prefix),
            "after_resume": describe(received[len(prefix):]),
            "consumed_pcm": {**describe(received), "pcm_b64": encode(received)},
            "reference": reference, "timeline": timeline}
