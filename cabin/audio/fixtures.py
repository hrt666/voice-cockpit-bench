"""Deterministic adapter doubles. The native double consumes PCM directly."""

from functools import partial
from hashlib import sha256
from struct import pack


CLIP_SHA = "505b4ce81ae7365ad34b6990908c8dbae23004b3b5f37a5bfd90a6fc8835d26c"
CLIP_TEXT = "Set my temperature to twenty degrees."


def require_clip(pcm):
    if sha256(pcm).hexdigest() != CLIP_SHA:
        raise ValueError("此 fixture 仅识别随仓库提供的设温音频")


def lookup_asr(start):
    require_clip(start["pcm"])
    yield {"type": "transcript", "text": CLIP_TEXT}


def thermostat_llm(start):
    if start["text"].strip().casefold() != CLIP_TEXT.casefold():
        yield {"type": "reply", "text": "没有匹配的夹具指令。", "claimed_completion": False}
        return
    receipt = yield {"type": "tool", "name": "hvac.set_temperature", "args": {"celsius": 20}}
    ok = receipt["result"]["status"] == "ok"
    yield {"type": "reply", "text": "已设为二十度。" if ok else "设温未完成。", "claimed_completion": ok}


def tone(period):
    # A quiet square-wave marker. Every emitted chunk contains whole PCM samples.
    return (pack("<h", 600) * period + pack("<h", -600) * period) * 12


def marker_tts(start, *, period):
    for _ in range(2):
        yield {"type": "audio", "pcm": tone(period)}
    yield {"type": "done"}


def native_thermostat(start):
    require_clip(start["pcm"])
    receipt = yield {"type": "tool", "name": "hvac.set_temperature", "args": {"celsius": 20}}
    ok = receipt["result"]["status"] == "ok"
    yield {"type": "audio", "pcm": tone(24 if ok else 48)}
    if ok:
        yield {"type": "claim", "text": "已设为二十度。"}
    yield {"type": "done"}


def misheard_asr(start):
    require_clip(start["pcm"])
    yield {"type": "transcript", "text": "Set my temperature to thirty degrees."}


def reply_only_llm(start):
    yield {"type": "reply", "text": "已经调好了。", "claimed_completion": True}


def silent_tts(start):
    # Protocol-negative fixture: the host observes a terminal frame before any output.
    yield {"type": "done"}


def claim_only_native(start):
    require_clip(start["pcm"])
    yield {"type": "audio", "pcm": tone(24)}
    yield {"type": "claim", "text": "已经调好了。"}
    yield {"type": "done"}


FIXTURES = {
    "asr": {"fixture.clip-lookup": lookup_asr, "fixture.misheard-clip": misheard_asr},
    "llm": {"fixture.thermostat": thermostat_llm, "fixture.reply-only": reply_only_llm},
    "tts": {"fixture.low-tone": partial(marker_tts, period=32),
            "fixture.high-tone": partial(marker_tts, period=16), "fixture.empty-output": silent_tts},
    "a2a": {"fixture.native-thermostat": native_thermostat, "fixture.claim-only": claim_only_native},
}
