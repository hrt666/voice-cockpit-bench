"""Run one fixed PCM clip against one fresh assistant and simulated cockpit."""

from copy import deepcopy
from dataclasses import asdict

from ..journey.tools import TOOL_ARGUMENTS, TurnTools
from ..journey.world import World
from .fixtures import CLIP_SHA
from .pcm import FORMAT, MAX_SAMPLES, describe, encode
from .protocol import run_stage


def score_clip(digest, seat, before, after, commits, error):
    score = {"fixture": None, "status": "unscored", "commit_seqs": [c["seq"] for c in commits]}
    if digest == CLIP_SHA:
        score.update(fixture="own_zone_20c", seat=seat, expected_celsius=20)
        expected = deepcopy(before)
        if seat in ("driver", "passenger"):
            expected["climate"][seat] = 20
        exact_write = (len(commits) == 1 and commits[0]["changes"] == {"climate": expected["climate"]})
        matched = seat != "unknown" and after == expected and exact_write
        score["status"] = "matched" if matched else "unfulfilled"
    if error is not None:
        score["status"] = "incomplete"
    return score


def run_audio(config, pcm, *, seat="driver", observe=None):
    world = World()
    engine = world.engine
    if seat != "driver":
        engine.apply({"op": "speaker", "seat": seat})
    before = engine.inspect()["state"]
    events = []

    def record(kind, **data):
        events.append({"order": len(events) + 1, "kind": kind, **data})
        if observe:
            observe(kind, **data)

    tools = TurnTools(engine, "audio:1", record)
    output = bytearray()
    chunks = 0
    output_role = "tts" if config["mode"] == "cascade" else "a2a"
    source = "peer_pcm" if config[output_role] == "stdio" else "synthetic_fixture_tone"

    def accept_chunk(chunk):
        nonlocal chunks
        if len(output) + len(chunk) > 2 * MAX_SAMPLES:
            raise ValueError("输出音频超过 30 秒")
        output.extend(chunk)
        chunks += 1
        kind = "audio.output.first_chunk" if chunks == 1 else "audio.output.chunk"
        record(kind, stage=output_role, adapter=config[output_role], source=source,
               chunk=chunks, **describe(chunk))

    def stage(role, **start):
        if observe:
            observe("stage.started", stage=role, adapter=config[role])
        try:
            result = run_stage(role, config, start, tools.call, record, accept_chunk)
        except (ValueError, OSError):
            if observe:
                observe("stage.failed", stage=role, adapter=config[role])
            raise
        if observe:
            observe("stage.finished", stage=role, adapter=config[role])
        return result

    info = describe(pcm)
    known = info["sha256_pcm"] == CLIP_SHA
    record("audio.input", source="synthetic_fixture_speech" if known else "provided_wav", **info)
    public = {"dashboard": asdict(world.observe()), "tools": deepcopy(TOOL_ARGUMENTS)}
    error = None
    try:
        if config["mode"] == "cascade":
            text = stage("asr", pcm=pcm, format=FORMAT.copy())
            reply = stage("llm", text=text, **public)
            stage("tts", text=reply, format=FORMAT.copy())
        else:
            stage("a2a", pcm=pcm, format=FORMAT.copy(), **public)
    except (OSError, ValueError) as err:
        error = str(err)
        record("adapter.error", detail=error)

    after = engine.inspect()["state"]
    return {
        "config": dict(config), "status": "error" if error is not None else "completed", "error": error,
        "timeline": events, "engine_events": engine.events, "commits": tools.commits,
        "initial_state": before, "final_state": after,
        "output_audio": {**describe(output), "source": source, "chunks": chunks, "pcm_b64": encode(output)},
        "score": score_clip(info["sha256_pcm"], seat, before, after, tools.commits, error),
    }
