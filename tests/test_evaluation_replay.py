"""Serve the exact WAV used by an archived run through the local workbench."""

import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, patch

from cabin import replay
from cabin.audio.config import read_config
from cabin.experiments.config import FIXTURE, register_wav
from cabin.experiments.service import run_matrix
from cabin.preview import PanelServer


class ReplayMediaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.server = PanelServer(0, runs_dir=self.folder)
        self.addCleanup(self.server.server_close)
        worker = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.server.shutdown)
        store = self.server.experiments
        uploaded = register_wav(store, FIXTURE.read_bytes())
        result = run_matrix({"request_id": "1" * 32, "scenario": {"kind": "audio", "id": "own_zone_20c"},
                             "assistants": [read_config(FIXTURE.with_name("native.json"))],
                             "inputs": [{"mode": "fixed_wav", "seat": "driver", "recording_id": key}
                                        for key in ("set-temperature", uploaded["id"])]}, store)
        self.builtin, self.uploaded = (row["run_id"] for row in result["runs"])

    def get(self, run_id, headers=None):
        conn = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            conn.request("GET", "/api/replay/runs/" + run_id + "/input.wav", headers=headers or {})
            response = conn.getresponse()
            return response.status, response.headers.get_content_type(), response.read()
        finally:
            conn.close()

    def test_frozen_input_is_read_only_and_verifies_both_sources(self):
        initial = self.server.experiments.recent()
        expected = FIXTURE.read_bytes()
        for run_id in (self.builtin, self.uploaded):
            self.assertEqual((200, "audio/wav", expected), self.get(run_id))
        changed = self.folder / "replaced.wav"
        changed.write_bytes(b"changed after capture")
        with patch("cabin.experiments.config.FIXTURE", changed):
            self.assertEqual(409, self.get(self.builtin)[0])
            self.assertEqual(expected, self.get(self.uploaded)[2])
        self.assertEqual(initial, self.server.experiments.recent())
        self.assertEqual(0, self.server.engine.sequence)

    def test_cancelled_playback_does_not_retry_as_a_storage_error(self):
        handler = Mock(server=self.server, path="/api/replay/runs/" + self.builtin + "/input.wav")
        handler._send.side_effect = BrokenPipeError()
        self.assertTrue(replay.get(handler))
        handler._send.assert_called_once_with(200, FIXTURE.read_bytes(), "audio/wav")
        with patch.object(self.server.experiments, "get", side_effect=OSError("storage unavailable")):
            self.assertEqual(503, self.get(self.builtin)[0])

    def test_unknown_run_and_foreign_origin(self):
        self.assertEqual(404, self.get("0" * 32)[0])
        self.assertEqual(403, self.get(self.builtin, {"Origin": "https://example.invalid"})[0])
