"""Same-origin routes called by the existing loopback panel handler."""

import re
import sqlite3

from ..tasks.schema import parse
from ..users.runtime import MAX_REQUEST_BYTES
from ..web import STATIC_DIR
from .config import MAX_WAV_BYTES, catalog, register_wav
from .service import run_matrix

ASSETS = {"/experiments": ("experiments.html", "text/html"),
          "/assets/experiments.js": ("experiments.js", "text/javascript"),
          "/assets/experiments.css": ("experiments.css", "text/css")}


def get(handler):
    path = handler.path
    store = handler.server.experiments
    try:
        if path in ASSETS:
            name, mime = ASSETS[path]
            return handler._send(200, (STATIC_DIR / name).read_bytes(),
                                 mime + "; charset=utf-8")
        if path == "/api/experiments/catalog":
            return handler._send(200, catalog(store, handler.server.providers))
        if path == "/api/experiments/runs":
            return handler._send(200, {"runs": store.recent()})
        match = re.fullmatch(r"/api/experiments/runs/([a-f0-9]{32})", path)
        if match:
            report = store.get(match[1])
            if report:
                return handler._send(200, report)
        return handler._send(404, {"error": "找不到该实验资源"})
    except (OSError, sqlite3.Error):
        return handler._send(503, {"error": "本机实验文件或数据库暂时不可用"})


def post(handler):
    upload = handler.path == "/api/experiments/recordings"
    if not upload and handler.path != "/api/experiments/runs":
        return handler._send(404, {"error": "实验接口不存在"})
    types = ("audio/wav", "audio/x-wav") if upload else ("application/json",)
    if handler.headers.get_content_type() not in types:
        return handler._send(415, {"error": "需要 " + " / ".join(types)})
    try:
        length = int(handler.headers.get("Content-Length", ""))
        limit = MAX_WAV_BYTES if upload else MAX_REQUEST_BYTES
        if not 0 < length <= limit:
            return handler._send(413, {"error": f"请求长度须在 1–{limit} 字节内"})
        data = handler.rfile.read(length)
        if len(data) != length:
            raise ValueError("请求数据不完整")
        store = handler.server.experiments
        result = register_wav(store, data) if upload else run_matrix(parse(data, limit), store, handler.server.providers)
        return handler._send(200, result)
    except (ValueError, RecursionError) as err:
        return handler._send(400, {"error": str(err)})
    except (OSError, sqlite3.Error):
        return handler._send(503, {"error": "实验未保存，请使用相同的请求标识重试"})
