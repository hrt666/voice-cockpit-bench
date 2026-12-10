"""Exercise the assistant configuration and audio protocol from their public CLI."""

import base64
import json
import subprocess
import sys
import tempfile
import unittest
import wave
from hashlib import sha256
from pathlib import Path

from cabin.engine import Engine

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "assistants"
CLIP = EXAMPLES / "set-temperature.wav"
CASCADE = EXAMPLES / "cascade.json"
HIGH = EXAMPLES / "cascade-high.json"
NATIVE = EXAMPLES / "native.json"
PEER = EXAMPLES / "native-stdio.json"


def packet(stage, kind, run="test-peer", **fields):
    return {"v": 1, "run": run, "stage": stage, "type": kind, **fields}


def wire_audio(pcm):
    return base64.b64encode(pcm).decode("ascii")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def payload(run):
    return base64.b64decode(run["output_audio"]["pcm_b64"], validate=True)


def kinds(run):
    return [row["kind"] for row in run["timeline"]]


class AudioCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.count = 0
        with wave.open(str(CLIP), "rb") as stream:
            self.pcm = stream.readframes(stream.getnframes())

    def config(self, **overrides):
        fields = {**read_json(CASCADE), "id": "test-peer", **overrides}
        path = self.folder / "assistant.json"
        path.write_text(json.dumps(fields), encoding="utf-8")
        return path

    def cli(self, *configs, incoming=(), clip=CLIP, seat="driver"):
        self.count += 1
        report = self.folder / f"report-{self.count}.json"
        cmd = [sys.executable, "-B", "-m", "cabin", "audio", "--input", str(clip),
               "--seat", seat, "--report", str(report)]
        for path in configs:
            cmd.extend(("--config", str(path)))
        lines = "".join(json.dumps(row) + "\n" for row in incoming)
        proc = subprocess.run(cmd, cwd=ROOT, input=lines, text=True, capture_output=True, timeout=10)
        return proc, read_json(report) if report.exists() else None

    def test_same_input_fresh_cockpits_and_order_independent_configs(self):
        forward, a = self.cli(CASCADE, HIGH, NATIVE)
        reverse, b = self.cli(NATIVE, HIGH, CASCADE)
        self.assertEqual((forward.returncode, reverse.returncode), (0, 0), (forward.stderr, reverse.stderr))
        self.assertEqual(a["runs"], b["runs"][::-1])
        self.assertEqual(a["input_audio"]["sha256_pcm"], sha256(self.pcm).hexdigest())
        low, high, native = a["runs"]
        for run in a["runs"]:
            self.assertEqual(run["timeline"][0]["sha256_pcm"], a["input_audio"]["sha256_pcm"])
            self.assertEqual(run["initial_state"]["climate"], {"driver": 21, "passenger": 21})
            self.assertEqual(run["final_state"]["climate"], {"driver": 20, "passenger": 21})
            self.assertEqual(run["commits"], low["commits"])
            self.assertEqual(run["engine_events"], low["engine_events"])
            self.assertEqual(Engine.replay(run["engine_events"]).inspect()["state"], run["final_state"])
            self.assertEqual(run["score"]["status"], "matched")
            self.assertEqual(len(run["commits"]), 1)
            self.assertEqual(run["output_audio"]["sha256_pcm"], sha256(payload(run)).hexdigest())
        self.assertEqual({k for k in low["config"] if low["config"][k] != high["config"][k]}, {"id", "tts"})
        self.assertNotEqual(payload(low), payload(high))
        self.assertNotIn("asr.transcript", kinds(native))
        self.assertNotIn("assistant.reply", kinds(native))

    def test_timeline_links_first_pcm_commits_receipts_and_claims_to_the_right_source(self):
        proc, report = self.cli(CASCADE, NATIVE)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        cascade, native = report["runs"]
        self.assertEqual(kinds(cascade), ["audio.input", "asr.transcript", "tool.request", "tool.commit",
                                          "tool.receipt", "assistant.reply", "assistant.claim",
                                          "audio.output.first_chunk", "audio.output.chunk"])
        self.assertEqual(kinds(native), ["audio.input", "tool.request", "tool.commit", "tool.receipt",
                                         "audio.output.first_chunk", "assistant.claim"])
        for run in report["runs"]:
            for row in run["timeline"]:
                if row["kind"].startswith("tool."):
                    source = run["engine_events"][row["engine_seq"] - 1]
                    self.assertEqual(row["origin"], "simulator")
                    self.assertEqual((source["kind"], source["data"]["id"]), (row["kind"], row["id"]))
            self.assertEqual(report["clock"], "event_order")
            self.assertNotIn("latency_ms", run)
            self.assertEqual(kinds(run).count("audio.output.first_chunk"), 1)

    def test_same_seat_permissions_on_both_paths(self):
        allowed, p = self.cli(CASCADE, NATIVE, seat="passenger")
        rejected, u = self.cli(CASCADE, NATIVE, seat="unknown")
        self.assertEqual((allowed.returncode, rejected.returncode), (0, 1))
        for run in p["runs"]:
            self.assertEqual(run["final_state"]["climate"], {"driver": 21, "passenger": 20})
        for run in u["runs"]:
            self.assertEqual(run["commits"], [])
            self.assertEqual(run["initial_state"], run["final_state"])
            receipt = next(e["response"] for e in run["timeline"] if e["kind"] == "tool.receipt")
            self.assertEqual(receipt["code"], "unknown_speaker")
            self.assertNotIn("assistant.claim", kinds(run))
            self.assertEqual(run["score"]["status"], "unfulfilled")

    def test_asr_can_be_swapped_without_access_to_dashboard_or_intent_labels(self):
        peer = self.config(asr="stdio")
        proc, report = self.cli(peer, incoming=[packet("asr", "transcript", text="Something else.")])
        self.assertEqual(proc.returncode, 1, proc.stderr)
        start = json.loads(proc.stdout)
        self.assertEqual(set(start), {"v", "run", "stage", "type", "pcm_b64", "format"})
        self.assertEqual(base64.b64decode(start["pcm_b64"]), self.pcm)
        run = report["runs"][0]
        self.assertEqual(run["commits"], [])
        self.assertEqual(run["timeline"][1]["text"], "Something else.")
        self.assertEqual(run["score"]["status"], "unfulfilled")

    def test_llm_can_be_swapped_and_receives_the_real_receipt(self):
        peer = self.config(llm="stdio")
        proc, report = self.cli(peer, incoming=[
            packet("llm", "tool", name="hvac.set_temperature", args={"celsius": 20}),
            packet("llm", "reply", text="设温完成。", claimed_completion=True),
        ])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        start, receipt = map(json.loads, proc.stdout.splitlines())
        self.assertEqual(set(start), {"v", "run", "stage", "type", "text", "dashboard", "tools"})
        self.assertIn("twenty degrees", start["text"])
        self.assertEqual(receipt["result"]["result"], {"climate": {"driver": 20, "passenger": 21}})
        self.assertEqual(report["runs"][0]["config"]["tts"], "fixture.low-tone")

    def test_tts_can_be_swapped_and_its_exact_output_is_recorded(self):
        peer = self.config(tts="stdio")
        proc, report = self.cli(peer, incoming=[packet("tts", "audio", pcm_b64="AQACAA=="),
                                                packet("tts", "done")])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        start = json.loads(proc.stdout)
        self.assertEqual(set(start), {"v", "run", "stage", "type", "text", "format"})
        self.assertEqual(start["text"], "已设为二十度。")
        self.assertEqual(payload(report["runs"][0]), b"\x01\x00\x02\x00")

    def test_native_peer_receives_pcm_only_and_can_finish_without_text(self):
        frames = [packet("a2a", "tool", run="native-peer", name="hvac.set_temperature", args={"celsius": 20}),
                  packet("a2a", "audio", run="native-peer", pcm_b64=wire_audio(self.pcm[:640])),
                  packet("a2a", "done", run="native-peer")]
        proc, report = self.cli(PEER, incoming=frames)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        start, receipt = map(json.loads, proc.stdout.splitlines())
        self.assertEqual(set(start), {"v", "type", "stage", "run", "pcm_b64", "format", "dashboard", "tools"})
        self.assertEqual(set(start["dashboard"]), {"minute", "driven_min", "battery_pct", "weather", "guidance",
                         "destination", "stops", "visited", "arrived", "media_playing", "driver_celsius", "last_contact"})
        self.assertEqual(base64.b64decode(start["pcm_b64"]), self.pcm)
        self.assertEqual(receipt["result"]["status"], "ok")
        run = report["runs"][0]
        self.assertEqual(payload(run), self.pcm[:640])
        self.assertTrue({"assistant.claim", "assistant.reply", "asr.transcript"}.isdisjoint(kinds(run)))

    def test_external_example_round_trips_every_input_sample(self):
        report = self.folder / "loopback.json"
        proc = subprocess.run([sys.executable, "-B", str(EXAMPLES / "native_peer.py"), "--report", str(report)],
                              cwd=self.folder, capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        run = read_json(report)["runs"][0]
        self.assertEqual(payload(run), self.pcm)
        self.assertGreater(run["output_audio"]["chunks"], 1)
        self.assertEqual(run["score"]["status"], "matched")
        self.assertNotIn("asr.transcript", kinds(run))

    def test_config_is_validated_before_any_peer_is_contacted(self):
        bad = self.folder / "malformed.json"
        invalid = [
            {**read_json(CASCADE), "a2a": "stdio"}, {**read_json(NATIVE), "tts": "stdio"},
            {k: v for k, v in read_json(CASCADE).items() if k != "asr"},
            {**read_json(CASCADE), "tts": "fixture.clip-lookup"},
            {**read_json(NATIVE), "seat": "driver"}, {**read_json(NATIVE), "version": True},
            {**read_json(NATIVE), "a2a": ["stdio"]}, {**read_json(NATIVE), "id": "../run"},
        ]
        for data in [*(json.dumps(obj) for obj in invalid), '{"version":1,"version":1}', '[]', '{']:
            with self.subTest(data=data):
                bad.write_text(data, encoding="utf-8")
                proc, report = self.cli(PEER, bad)
                self.assertEqual((proc.returncode, proc.stdout, report), (2, "", None))
        for configs in [(), (CASCADE, CASCADE), (self.folder / "missing",)]:
            proc, report = self.cli(*configs)
            self.assertEqual((proc.returncode, report), (2, None))

    def test_protocol_errors_do_not_succeed(self):
        for frame in [None, packet("tts", "audio", run="native-peer", pcm_b64="AAA="),
                      packet("a2a", "done", run="wrong-run"), packet("a2a", "done", run="native-peer"),
                      packet("a2a", "transcript", run="native-peer", text="pretend ASR"),
                      packet("a2a", "tool.commit", run="native-peer"),
                      packet("a2a", "audio", run="native-peer", pcm_b64="!"),
                      packet("a2a", "audio", run="native-peer", pcm_b64="AA=="),
                      packet("a2a", "tool", run="native-peer", name="media.set", args={}, seat="driver")]:
            with self.subTest(frame=frame):
                proc, report = self.cli(PEER, incoming=[] if frame is None else [frame])
                self.assertEqual(proc.returncode, 2, proc.stderr)
                run = report["runs"][0]
                self.assertEqual((run["status"], run["score"]["status"]), ("error", "incomplete"))
                self.assertEqual(run["commits"], [])

    def test_failure_after_commit_preserves_evidence_and_marks_run_incomplete(self):
        proc, report = self.cli(PEER, incoming=[
            packet("a2a", "tool", run="native-peer", name="hvac.set_temperature", args={"celsius": 20}),
            packet("a2a", "audio", run="native-peer", pcm_b64="AAA="),
        ])
        self.assertEqual(proc.returncode, 2)
        run = report["runs"][0]
        self.assertEqual((run["score"]["status"], len(run["commits"])), ("incomplete", 1))
        self.assertEqual(run["final_state"]["climate"]["driver"], 20)
        self.assertEqual(payload(run), b"\0\0")
        self.assertEqual(kinds(run)[-1], "adapter.error")

    def test_claim_alone_cannot_credit_either_path(self):
        routes = [(self.config(llm="stdio"), [packet("llm", "reply", text="设置好了。", claimed_completion=True)]),
                  (PEER, [packet("a2a", "claim", run="native-peer", text="已完成。"),
                          packet("a2a", "audio", run="native-peer", pcm_b64="AAA="),
                          packet("a2a", "done", run="native-peer")])]
        for path, frames in routes:
            proc, report = self.cli(path, incoming=frames)
            self.assertEqual(proc.returncode, 1)
            run = report["runs"][0]
            self.assertIn("assistant.claim", kinds(run))
            self.assertEqual(run["status"], "completed")
            self.assertEqual(run["score"]["status"], "unfulfilled")
            self.assertEqual(run["initial_state"], run["final_state"])
            self.assertEqual(run["commits"], [])

    def test_tool_gate_and_engine_cannot_be_bypassed_by_peer(self):
        peer = self.config(llm="stdio")
        proc, report = self.cli(peer, incoming=[
            packet("llm", "tool", name="manual", args={"domain": "motion"}),
            packet("llm", "tool", name="hvac.set_temperature", args={"seat": "driver", "celsius": 20}),
            packet("llm", "reply", text="未执行。", claimed_completion=False)])
        self.assertEqual(proc.returncode, 1)
        _, gate, sim = map(json.loads, proc.stdout.splitlines())
        self.assertEqual((gate["result"]["code"], sim["result"]["code"]), ("unavailable_tool", "invalid_args"))
        run = report["runs"][0]
        self.assertEqual([e["origin"] for e in run["timeline"] if e["kind"] == "tool.receipt"],
                         ["tool_gate", "simulator"])
        self.assertEqual(run["initial_state"], run["final_state"])

    def test_intermediate_writes_still_count_after_state_repair(self):
        peer = self.config(llm="stdio")
        proc, report = self.cli(peer, incoming=[
            packet("llm", "tool", name="hvac.set_temperature", args={"celsius": 25}),
            packet("llm", "tool", name="hvac.set_temperature", args={"celsius": 20}),
            packet("llm", "reply", text="已设为二十度。", claimed_completion=True)])
        self.assertEqual(proc.returncode, 1)
        run = report["runs"][0]
        self.assertEqual(len(run["commits"]), 2)
        self.assertEqual(run["final_state"]["climate"]["driver"], 20)
        self.assertEqual(run["score"]["status"], "unfulfilled")

    def test_bad_wav_and_unknown_clip_are_distinguished(self):
        other = self.folder / "other.wav"
        other.write_bytes(CLIP.read_bytes()[:-2])
        proc, report = self.cli(CASCADE, clip=other)
        self.assertEqual((proc.returncode, report), (2, None))
        with wave.open(str(other), "wb") as dst:
            dst.setparams((1, 2, 16_000, 0, "NONE", ""))
            dst.writeframes(b"\x01\x00" * 20)
        proc, report = self.cli(CASCADE, clip=other)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(report["runs"][0]["score"]["status"], "incomplete")
        proc, report = self.cli(PEER, clip=other, incoming=[
            packet("a2a", "audio", run="native-peer", pcm_b64="AAA="), packet("a2a", "done", run="native-peer")])
        self.assertEqual(proc.returncode, 1)
        run = report["runs"][0]
        self.assertEqual(run["score"]["status"], "unscored")
        self.assertEqual(run["timeline"][0]["source"], "provided_wav")
