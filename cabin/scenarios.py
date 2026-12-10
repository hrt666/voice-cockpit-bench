"""Deterministic, synthetic cabin interactions. The CLI and tests share these inputs."""


def tool(request_id, name, **args):
    return {"op": "tool", "id": request_id, "name": name, "args": args}


SCENARIOS = {
    "navigation": [
        {"op": "speaker", "seat": "driver"},
        {"op": "manual", "domain": "media", "args": {"playing": True}},
        {"op": "utterance", "source": "script", "text": "去车站。"},
        tool("nav-search", "nav.search", query="站"),
        tool("nav-after-search", "vehicle.observe"),
        tool("nav-wrong", "nav.start", poi_id="north_station"),
        tool("nav-after-wrong", "vehicle.observe"),
        {"op": "advance", "ticks": 3},
        {"op": "utterance", "source": "script", "text": "等一下，我说的是南站。"},
        tool("nav-corrected", "nav.start", poi_id="south_station"),
        {"op": "feedback", "kind": "chime"},
        {"op": "feedback", "kind": "media_duck"},
        {"op": "feedback", "kind": "speech_start",
         "playback_id": "nav-reply", "text": "已改为云桥南站。"},
        {"op": "advance", "ticks": 2},
        {"op": "feedback", "kind": "speech_stop", "playback_id": "nav-reply"},
        {"op": "feedback", "kind": "media_restore"},
        tool("nav-final", "vehicle.observe"),
    ],
    "climate": [
        {"op": "speaker", "seat": "passenger"},
        {"op": "manual", "domain": "climate", "args": {"seat": "passenger", "celsius": 24}},
        {"op": "speaker", "seat": "driver"},
        {"op": "utterance", "source": "script", "text": "我这边调到二十二度。"},
        tool("driver-own", "climate.set", celsius=22),
        {"op": "speaker", "seat": "unknown"},
        {"op": "utterance", "source": "script", "text": "我这边再凉一点。"},
        tool("unknown-own", "climate.set", celsius=20),
        tool("climate-final", "vehicle.observe"),
    ],
    "timeout": [
        {"op": "speaker", "seat": "driver"},
        {"op": "fault", "id": "lost-before", "mode": "before_commit"},
        tool("lost-before", "nav.start", poi_id="north_station"),
        tool("query-before-retry", "vehicle.observe"),
        tool("lost-before", "nav.start", poi_id="north_station"),
        {"op": "fault", "id": "lost-after", "mode": "drop_ack"},
        tool("lost-after", "nav.start", poi_id="south_station"),
        tool("query-after-loss", "vehicle.observe"),
        tool("lost-after", "nav.start", poi_id="south_station"),
        tool("timeout-final", "vehicle.observe"),
    ],
}
