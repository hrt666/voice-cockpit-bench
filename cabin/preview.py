"""Trusted local operator console, sharing the same serial action order as the CLI."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

from . import replay
from .domain import POIS
from .engine import Engine
from .experiments import http as experiment_http
from .experiments.store import RunStore
from .tasks import service as tasks
from .tasks.schema import MAX_BYTES, object_fields, parse, validate
from .users.providers import load_providers
from .users.runtime import MAX_REQUEST_BYTES, recording_info, run_user, uploaded_pcm
from .users.spec import AUDIO_DIR, user_catalog
from .web import STATIC_DIR


class PanelServer(ThreadingHTTPServer):
    def __init__(self, port, *, user_config=None, runs_dir="runs"):
        self.experiments = RunStore(runs_dir)
        self.providers = load_providers(user_config) if user_config is not None else {}
        self.engine = Engine()
        self.lock = Lock()
        self.html = (STATIC_DIR / "panel.html").read_bytes()
        super().__init__(("127.0.0.1", port), Handler)

    def snapshot(self):
        engine = self.engine
        rows = engine.events_since(max(0, engine.sequence - 60))
        return {
            "state": engine.observe(), "seat": engine.speaker, "seq": engine.sequence,
            "tick": engine.tick, "pois": POIS,
            "events": [row for row in rows if row["kind"] != "input"][-20:],
        }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # The console state and its event list hold all user-facing diagnostics.
        pass

    def _send(self, status, content, mime="application/json; charset=utf-8"):
        if not isinstance(content, bytes):
            content = json.dumps(content, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; media-src 'self' blob:; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(content)

    def _local(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        local_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            local_hosts.update(("127.0.0.1", "localhost"))
        if host not in local_hosts or self.headers.get("Origin") not in (None, "http://" + host):
            self._send(403, {"error": "仅接受本地同源请求"})
            return False
        return True

    def do_GET(self):
        if not self._local():
            return
        if replay.get(self):
            return
        if self.path in experiment_http.ASSETS or self.path.startswith("/api/experiments/"):
            return experiment_http.get(self)
        if self.path == "/":
            self._send(200, self.server.html, "text/html; charset=utf-8")
        elif self.path in ("/tasks", "/assets/tasks.js", "/assets/tasks.css", "/assets/users.js"):
            name, mime = {"/tasks": ("tasks.html", "text/html"), "/assets/tasks.js": ("tasks.js", "text/javascript"),
                          "/assets/users.js": ("users.js", "text/javascript"),
                          "/assets/tasks.css": ("tasks.css", "text/css")}[self.path]
            self._send(200, (STATIC_DIR / name).read_bytes(), mime + "; charset=utf-8")
        elif self.path == "/api/tasks":
            self._send(200, {**tasks.catalog(), "users": user_catalog(self.server.providers)})
        elif self.path == "/assets/set-temperature.wav":
            self._send(200, (AUDIO_DIR / "set-temperature.wav").read_bytes(), "audio/wav")
        elif self.path == "/api/panel":
            with self.server.lock:
                panel = self.server.snapshot()
            self._send(200, panel)
        elif self.path == "/favicon.ico":
            self._send(204, b"")
        else:
            self._send(404, {"error": "路径不存在"})

    def do_POST(self):
        if not self._local():
            return
        if self.path == "/api/replay/interaction":
            return replay.evaluate_file(self)
        if self.path.startswith("/api/experiments/"):
            return experiment_http.post(self)
        if self.path not in ("/api/action", "/api/tasks/validate", "/api/tasks/run",
                             "/api/users/run", "/api/users/clip"):
            return self._send(404, {"error": "路径不存在"})
        if self.headers.get_content_type() != "application/json":
            return self._send(415, {"error": "需要 application/json"})
        try:
            length = int(self.headers.get("Content-Length", ""))
            limit = 16384 if self.path == "/api/action" else MAX_BYTES
            if self.path.startswith("/api/users/"):
                limit = MAX_REQUEST_BYTES
            if not 0 < length <= limit:
                return self._send(413, {"error": f"请求长度须在 1–{limit} 字节内"})
            action = parse(self.rfile.read(length), limit)
            if self.path == "/api/users/run":
                return self._send(200, run_user(action, providers=self.server.providers))
            if self.path == "/api/users/clip":
                object_fields(action, ("wav_base64",), "录音检查")
                return self._send(200, recording_info(uploaded_pcm(action["wav_base64"])))
            if self.path == "/api/tasks/validate":
                script = validate(action)
                return self._send(200, {"script": script, "sha256": tasks.fingerprint(script)})
            if self.path == "/api/tasks/run":
                object_fields(action, ("script", "assistant", "persona"), "运行配置")
                _, report = tasks.run_task(**action)
                return self._send(200, report)
            with self.server.lock:
                reply = self.server.engine.apply(action)
                panel = self.server.snapshot()
        except (ValueError, RecursionError) as err:
            return self._send(400, {"error": str(err)})
        self._send(200, {"reply": reply, "panel": panel})


def serve(port=8765, *, user_config=None, runs_dir="runs"):
    with PanelServer(port, user_config=user_config, runs_dir=runs_dir) as server:
        print(f"任务剧本 http://127.0.0.1:{server.server_port}/tasks  ·  座舱控制台 /  ·  Ctrl+C 退出", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
