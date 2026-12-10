"""Read-only workbench views over archived experiment evidence."""

import re
import sqlite3
from hashlib import sha256

from .interaction_evaluation import evaluate_interaction
from .tasks.schema import parse
from .users.runtime import MAX_REQUEST_BYTES
from .web import STATIC_DIR

ASSETS = {
    "/replay": ("replay.html", "text/html"),
    "/assets/replay.js": ("replay.js", "text/javascript"),
    "/assets/replay-model.js": ("replay-model.js", "text/javascript"),
    "/assets/interaction-replay.js": ("interaction-replay.js", "text/javascript"),
    "/assets/pcm-playback.js": ("pcm-playback.js", "text/javascript"),
    "/assets/replay.css": ("replay.css", "text/css"),
}


def _input_response(store, run_id):
    from .experiments.config import FIXTURE

    try:
        report = store.get(run_id)
        audio = report and report.get("recording", {}).get("input")
        if not audio:
            return 404, {"error": "此运行没有保存输入录音"}
        wav = FIXTURE.read_bytes() if audio["id"] == "set-temperature" else store.wav(audio["id"])
        if sha256(wav).hexdigest() != audio.get("sha256_wav"):
            return 409, {"error": "源 WAV 与运行时摘要不一致"}
        return 200, wav, "audio/wav"
    except (FileNotFoundError, ValueError, KeyError):
        return 404, {"error": "找不到运行时使用的原始 WAV"}
    except (OSError, sqlite3.Error):
        return 503, {"error": "录音存储暂时不可用"}


def evaluate_file(handler):
    """Evaluate an imported report in memory on the local workbench."""
    if handler.headers.get_content_type() != "application/json":
        return handler._send(415, {"error": "需要 JSON 报告"})
    try:
        size = int(handler.headers.get("Content-Length", ""))
        if not 0 < size <= MAX_REQUEST_BYTES:
            return handler._send(413, {"error": "报告大小超出本地评测限制"})
        data = handler.rfile.read(size)
        if len(data) != size:
            raise ValueError("报告数据不完整")
        report = parse(data, MAX_REQUEST_BYTES)
        if not isinstance(report, dict):
            raise ValueError("需要报告对象")
        result = evaluate_interaction(report)
    except (ValueError, RecursionError) as err:
        return handler._send(400, {"error": str(err)})
    return handler._send(200, {"evaluation": result})


def get(handler):
    """Serve a replay route after the caller checks same-origin access."""
    path = handler.path
    if path in ASSETS:
        name, mime = ASSETS[path]
        response = 200, (STATIC_DIR / name).read_bytes(), mime + "; charset=utf-8"
    else:
        match = re.fullmatch(r"/api/replay/runs/([0-9a-f]{32})/(input\.wav|interaction)", path)
        if not match:
            return False
        if match[2] == "input.wav":
            response = _input_response(handler.server.experiments, match[1])
        else:
            try:
                report = handler.server.experiments.get(match[1])
                response = ((200, {"evaluation": evaluate_interaction(report)}) if report else
                            (404, {"error": "找不到运行报告"}))
            except (OSError, sqlite3.Error):
                response = 503, {"error": "实验存储暂时不可用"}
    try:
        handler._send(*response)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        # Chromium cancels outstanding media requests when switching runs.
        pass
    return True
