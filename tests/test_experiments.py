"""Exercise matrix validation, evidence, restart and retry through the workbench HTTP API."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
from threading import Thread
from uuid import uuid4
import wave

from cabin.engine import Engine
from cabin.experiments.config import FIXTURE
from cabin.preview import PanelServer
from cabin.tasks.service import fingerprint


def cascade(name="cascade-a"):
    return {"version": 1, "id": name, "mode": "cascade", "asr": "fixture.clip-lookup",
            "llm": "fixture.thermostat", "tts": "fixture.low-tone"}


def native(name="native-b"):
    return {"version": 1, "id": name, "mode": "native", "a2a": "fixture.native-thermostat"}


def audio_request():
    return {"request_id": uuid4().hex, "scenario": {"kind": "audio", "id": "own_zone_20c"},
            "inputs": [{"mode": "fixed_wav", "recording_id": "set-temperature", "seat": "driver"}],
            "assistants": [cascade(), native()]}


def silent_wav():
    buffer = BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(bytes(320))
    return buffer.getvalue()


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.start()
        self.addCleanup(self.stop)

    def start(self):
        self.server = PanelServer(0, runs_dir=self.tmp.name)
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.thread.join(3)
        self.server.server_close()

    def http(self, endpoint, payload=None, *, origin=None):
        client = HTTPConnection(*self.server.server_address, timeout=12)
        path = "/api/experiments/" + endpoint
        headers = {"Origin": origin} if origin else {}
        try:
            if payload is None:
                client.request("GET", path, headers=headers)
            else:
                wav = isinstance(payload, bytes)
                headers["Content-Type"] = "audio/wav" if wav else "application/json"
                client.request("POST", path, payload if wav else json.dumps(payload).encode(), headers)
            response = client.getresponse()
            return response.status, json.load(response)
        finally:
            client.close()

    def reports(self, request):
        status, batch = self.http("runs", request)
        self.assertEqual(status, 200, batch)
        return [self.http("runs/" + summary["run_id"])[1] for summary in batch["runs"]]

    def test_strict_ab_replay_fingerprints_and_restart(self):
        low, high, a2a = self.reports({**audio_request(), "assistants": [
            cascade(), {**cascade("cascade-high"), "tts": "fixture.high-tone"}, native()]})
        self.assertEqual(len({r["run_id"] for r in (low, high, a2a)}), 3)
        for r in (low, high, a2a):
            self.assertEqual(r["execution"]["status"], "completed")
            self.assertEqual(r["task"]["status"], "passed")
            self.assertEqual(r["recording"]["input"], low["recording"]["input"])
            self.assertEqual(r["comparison"], low["comparison"])
            self.assertTrue(r["comparison"]["strict_audio"])
            self.assertEqual(r["config_sha256"], fingerprint(r["config"]))
            self.assertEqual(Engine.replay(r["engine_events"]).inspect()["state"], r["final_state"])
            self.assertEqual(r["commits"][0]["seq"], next(e["engine_seq"] for e in r["timeline"] if e["kind"] == "tool.commit"))
            times = [e["elapsed_ms"] for e in r["timeline"]]
            self.assertEqual(times, sorted(times))
        self.assertNotEqual(low["recording"]["output"]["sha256_pcm"], high["recording"]["output"]["sha256_pcm"])
        self.assertNotIn("asr.transcript", {e["kind"] for e in a2a["timeline"]})
        self.stop()
        self.start()
        self.assertEqual((200, low), self.http("runs/" + low["run_id"]))
        self.assertEqual(len(self.http("runs")[1]["runs"]), 3)
        self.assertEqual(self.http("runs/" + "a"*32)[0], 404)

    def test_invalid_last_arm_writes_nothing_and_foreign_origin_is_rejected(self):
        for invalid in ({"mode": "text", "id": "outdoors"}, {**native(), "a2a": "stdio"},
                        {**native(), "api_key": "secret-test-value"}):
            req = audio_request()
            req["assistants"].append(invalid)
            self.assertEqual(self.http("runs", req)[0], 400)
        req = audio_request()
        req["assistants"][0]["id"] = "sk-" + "x" * 28
        self.assertEqual(self.http("runs", req)[0], 400)
        self.assertNotIn(("sk-" + "x" * 28).encode(), Path(self.tmp.name, "experiments.sqlite3").read_bytes()
                         if Path(self.tmp.name, "experiments.sqlite3").exists() else b"")
        req = audio_request()
        req["inputs"] = req["inputs"] * 5
        self.assertEqual(self.http("runs", req)[0], 400)
        self.assertEqual(self.http("runs", audio_request(), origin="https://unrelated.invalid")[0], 403)
        self.assertFalse(self.http("runs")[1]["runs"])
        self.assertNotIn(b"secret-test-value", Path(self.tmp.name, "experiments.sqlite3").read_bytes())

    def test_assistant_id_rules_in_catalog_match_run_api(self):
        rules = self.http("catalog")[1]["assistant_ids"]
        req = audio_request()
        for invalid in ("", "Invalid", "-bad", "a" * 65):
            with self.subTest(invalid=invalid):
                self.assertNotRegex(invalid, "^(?:" + rules["pattern"] + ")$")
                req["assistants"][0]["id"] = invalid
                self.assertEqual(self.http("runs", req), (400, {"error": rules["format_error"]}))
        for arm in req["assistants"]:
            arm["id"] = "voice-tone-ab"
        self.assertEqual(self.http("runs", req), (400, {"error": rules["duplicate_error"]}))
        self.assertEqual(self.http("runs")[1]["runs"], [])
        req["assistants"][1]["id"] = "7_" + "a" * 62
        self.assertEqual(len(self.reports(req)), 2)

    def test_request_retry_is_idempotent_and_conflicting_reuse_is_rejected(self):
        req = audio_request()
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda _: self.http("runs", req), range(4)))
        self.assertTrue(all(r == responses[0] and r[0] == 200 for r in responses))
        self.assertEqual(len(self.http("runs")[1]["runs"]), 2)
        req["inputs"][0]["seat"] = "passenger"
        self.assertEqual(self.http("runs", req)[0], 400)
        self.assertEqual(len(self.http("runs")[1]["runs"]), 2)

    def test_unfulfilled_commits_protocol_failure_and_missing_measurements(self):
        bad_asr = {**cascade("bad-asr"), "asr": "fixture.misheard-clip"}
        claim = {**native("claim"), "a2a": "fixture.claim-only"}
        bad_llm = {**cascade("bad-llm"), "llm": "fixture.reply-only"}
        req = {**audio_request(), "assistants": [bad_asr, bad_llm, claim]}
        for report in self.reports(req):
            self.assertEqual((report["execution"]["status"], report["task"]["status"]), ("completed", "unfulfilled"))
            self.assertFalse(report["commits"])
            self.assertTrue(report["recording"]["output"]["samples"] > 0)
        self.assertEqual(self.http("recordings", b"broken")[0], 400)
        status, info = self.http("recordings", silent_wav())
        self.assertEqual(status, 200)
        self.assertEqual(self.http("recordings", silent_wav())[1]["id"], info["id"])
        self.assertEqual(len(self.http("catalog")[1]["recordings"]), 2)
        req = audio_request()
        req["inputs"].append({**req["inputs"][0], "recording_id": info["id"]})
        status, problem = self.http("runs", req)
        self.assertEqual(status, 400)
        self.assertIn("未注册", problem["error"])
        req = audio_request()
        req["assistants"] = [{**cascade(), "tts": "fixture.empty-output"}, native()]
        failed, success = self.reports(req)
        self.assertEqual((failed["execution"]["status"], success["execution"]["status"]), ("failed", "completed"))
        self.assertEqual(failed["commits"][0]["name"], "hvac.set_temperature")
        self.assertEqual(Engine.replay(failed["engine_events"]).inspect()["state"], failed["final_state"])
        self.assertEqual(failed["task"]["status"], "unscored")
        self.assertEqual(failed["errors"][0]["stage"], "tts")
        self.assertNotEqual(failed["recording"]["input"]["sha256_pcm"], info["sha256_pcm"])
        self.assertIsNone(failed["recording"]["output"])
        self.assertIn("recording.output", [m["field"] for m in failed["missing_data"]])
        self.assertEqual(success["comparison"]["key"], failed["comparison"]["key"])

    def test_dynamic_matrix_snapshot_uses_original_task_evaluator(self):
        catalog = self.http("catalog")[1]
        script = next(s for s in catalog["tasks"] if s["id"] == "weekend-open")
        req = {"request_id": uuid4().hex, "scenario": {"kind": "task", "script": deepcopy(script)},
               "assistants": [{"mode": "text", "id": x} for x in ("outdoors", "indoors")],
               "inputs": [{"mode": "dynamic", "seed": seed, "persona": catalog["default_persona"]} for seed in (7, 11)]}
        left, right, next_seed, _ = self.reports(req)
        self.assertFalse(left["comparison"]["strict_audio"])
        self.assertEqual(left["comparison"], right["comparison"])
        self.assertNotEqual(left["comparison"], next_seed["comparison"])
        self.assertNotEqual([t["user"]["text"] for t in left["turns"]], [t["user"]["text"] for t in right["turns"]])
        self.assertEqual(next_seed["config"]["scenario"]["script"]["environment"]["seed"], 11)
        self.assertEqual(left["task"]["score"]["verdict"], "passed")
        self.assertIsNone(left["recording"]["input"])
        self.assertEqual(Engine.replay(left["engine_events"]).inspect()["state"], left["final_state"])
        req["scenario"]["script"]["title"] = "后续编辑"
        self.assertEqual(self.http("runs/" + left["run_id"])[1]["config"]["scenario"]["title"], script["title"])

    def test_user_provider_failure_preserves_partial_turns_and_actual_commits(self):
        from cabin.users.providers import Provider
        script = next(s for s in self.http("catalog")[1]["tasks"] if s["id"] == "parked-wait")

        def reply(context):
            if context["turn"] == 2:
                return {"text": "播放音乐"}
            raise ValueError("provider-private-diagnostic")

        self.server.providers["local-test"] = Provider("本地测试", reply, "a" * 64)
        spec = {"mode": "dynamic", "channel": "text", "version": "cabin.user.v1", "provider": "local-test"}
        req = {"request_id": uuid4().hex, "scenario": {"kind": "task", "script": script},
               "inputs": [{"mode": "dynamic", "seed": 11, "spec": spec}],
               "assistants": [{"mode": "text", "id": "outdoors"}]}
        report, = self.reports(req)
        self.assertEqual(report["execution"]["status"], "failed")
        self.assertEqual(report["task"]["status"], "unscored")
        self.assertEqual(report["errors"][0]["stage"], "user")
        self.assertNotIn("provider-private-diagnostic", json.dumps(report))
        self.assertEqual(report["config"]["user"]["provider_config_sha256"], "a" * 64)
        self.assertEqual(report["commits"][0]["name"], "media.set")
        self.assertEqual(len(report["turns"]), 2)
        del self.server.providers["local-test"]
        self.assertEqual(self.reports(req)[0], report)
        self.assertEqual(Engine.replay(report["engine_events"]).inspect()["state"], report["final_state"])

    def test_human_prefix_uses_module_four_and_requires_an_ended_conversation(self):
        script = next(s for s in self.http("catalog")[1]["tasks"] if s["id"] == "parked-wait")
        spec = {"version": "cabin.user.v1", "mode": "human", "channel": "text"}
        user = {"mode": "human", "spec": spec, "inputs": [{"text": "播放音乐"}]}
        req = {"request_id": uuid4().hex, "scenario": {"kind": "task", "script": script},
               "inputs": [user], "assistants": [{"mode": "text", "id": "outdoors"}]}
        self.assertEqual(self.http("runs", req)[0], 400)
        user["inputs"].append({"end": "settled"})
        report, = self.reports(req)
        self.assertEqual(report["comparison"]["kind"], "human_input")
        self.assertFalse(report["comparison"]["strict_audio"])
        self.assertEqual(report["task"]["status"], "passed")
        self.assertEqual(report["config"]["user"]["inputs"], user["inputs"])
        self.assertEqual(report["turns"][0]["user"]["text"], "播放音乐")
        self.assertEqual(report["execution"]["runner"], "cabin.users.runtime.run_user")

    def test_wav_container_hash_and_seat_are_strict_comparison_controls(self):
        fixture = FIXTURE.read_bytes()
        with_tag = bytearray(fixture)
        with_tag += b"JUNK\x04\x00\x00\x00test"
        with_tag[4:8] = (len(with_tag) - 8).to_bytes(4, "little")
        tag = self.http("recordings", bytes(with_tag))[1]
        req = audio_request()
        req["assistants"] = [native()]
        original = req["inputs"][0]
        req["inputs"].extend([{**original, "seat": "unknown"}, {**original, "recording_id": tag["id"]}])
        ref, unknown, repacked = self.reports(req)
        self.assertEqual(ref["recording"]["input"]["sha256_pcm"], repacked["recording"]["input"]["sha256_pcm"])
        self.assertNotEqual(ref["recording"]["input"]["sha256_wav"], repacked["recording"]["input"]["sha256_wav"])
        self.assertEqual(len({r["comparison"]["key"] for r in (ref, unknown, repacked)}), 3)
        self.assertEqual(unknown["task"]["status"], "unfulfilled")
