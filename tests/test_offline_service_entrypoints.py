"""Exercise the shipped CLI/stdio entry points without models, network, or hardware."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
AUDIO = ROOT / "examples" / "assistants"


def jsonl(rows):
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def cli(*args, rows=()):
    proc = subprocess.run([sys.executable, "-B", "-S", "-m", "cabin", *map(str, args)],
                          cwd=ROOT, input=jsonl(rows), capture_output=True, text=True, timeout=15)
    if proc.returncode:
        raise AssertionError(f"exit {proc.returncode}: {proc.stderr} {proc.stdout[-500:]}")
    return proc.stdout


class ServiceEntryTests(unittest.TestCase):
    def test_text_journey_peer_receives_tool_catalog_and_real_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "events.jsonl"
            rows = [
                {"type": "tool", "name": "restaurant.search", "args": {"scope": "nearby", "seafood": True}},
                {"type": "tool", "name": "energy.range", "args": {}},
                {"type": "tool", "name": "content.search", "args": {"kind": "movie", "min_year": 2023}},
                {"type": "tool", "name": "seat.set_heat", "args": {"level": 2, "seat": "driver"}},
                {"type": "reply", "text": "推荐芦光湖，单程110分钟，户外，可以住一晚。"},
                {"type": "reply", "text": "【芦光湖】栈桥有观鸟屋，附近有民宿。"},
            ]
            wire = cli("journey", "--assistant", "stdio", "--persona", "只做功课", "--log", log, rows=rows)
            packets = [json.loads(r) for r in wire.splitlines()]
            tools = packets[0]["tools"]
            self.assertIn("price_gt", tools["restaurant.search"]["parameters"])
            self.assertNotIn("journey_progress", tools)
            receipts = [r["result"] for r in packets if r["type"] == "receipt"]
            self.assertEqual(receipts[0]["result"]["matches"][0]["id"], "hz_sea_pot")
            self.assertEqual(receipts[1]["result"]["battery_pct"], packets[0]["dashboard"]["battery_pct"])
            self.assertIn("next_cursor", receipts[2]["result"])
            self.assertEqual(receipts[3]["code"], "invalid_args")
            self.assertEqual(packets[-1]["type"], "finished")
            self.assertIn("重放验证通过", cli("replay", log))

    def test_operator_jsonl_writes_use_one_ledger_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            script, log = (Path(tmp) / s for s in ("input.jsonl", "events.jsonl"))
            script.write_text(jsonl([
                {"op": "session", "profile": "journey", "seat": "driver", "service_pack": "offline-v1"},
                {"op": "tool", "id": "start", "name": "trip.start", "args": {"destination": "ningbo_zoo"}},
                {"op": "tool", "id": "filter", "name": "restaurant.search", "args": {
                    "scope": "along_route", "local_specialty": True, "min_rating": 4.5, "price_gt": 200, "price_lte": 400}},
                {"op": "tool", "id": "song", "name": "media.play", "args": {"item_id": "tao_simple"}},
                {"op": "fault", "id": "next", "mode": "drop_ack"},
                {"op": "tool", "id": "next", "name": "media.next", "args": {}},
                {"op": "tool", "id": "next", "name": "media.next", "args": {}},
                {"op": "tool", "id": "mass", "name": "seat.set_massage", "args": {"level": 3}},
                {"op": "tool", "id": "check", "name": "cabin.get", "args": {}},
            ]), encoding="utf-8")
            cli("run", script, "--log", log)
            rows = [json.loads(s) for s in log.read_text(encoding="utf-8").splitlines()]
            commits = [r["data"]["id"] for r in rows if r["kind"] == "tool.commit"]
            self.assertEqual(commits, ["start", "song", "next", "mass"])
            self.assertEqual(rows[-1]["data"]["response"]["result"]["player"]["item_id"], "tao_friend")
            self.assertIn("tool.deduplicated", [r["kind"] for r in rows])
            self.assertIn("重放验证通过", cli("replay", log))

    def test_cascade_and_native_stdio_clients_receive_same_service_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            results = []
            for mode, stage in (("cascade", "llm"), ("native", "a2a")):
                cfg = json.loads((AUDIO / (mode + ".json")).read_text())
                cfg[stage] = "stdio"
                cfg_path, report = Path(tmp) / (mode + ".json"), Path(tmp) / (mode + "-run.json")
                cfg_path.write_text(json.dumps(cfg))
                messages = [
                    {"type": "tool", "name": "city.weather", "args": {"city": "杭州"}},
                    {"type": "tool", "name": "content.search", "args": {"kind": "band"}},
                    {"type": "tool", "name": "hvac.set_temperature", "args": {"celsius": 20}},
                ]
                if mode == "cascade":
                    messages.append({"type": "reply", "text": "温度已设好。", "claimed_completion": True})
                else:
                    messages.extend([{"type": "audio", "pcm_b64": "AQACAA=="}, {"type": "done"}])
                frames = [{"v": 1, "run": cfg["id"], "stage": stage, **msg} for msg in messages]
                out = cli("audio", "--input", AUDIO / "set-temperature.wav", "--config", cfg_path,
                          "--report", report, rows=frames)
                packets = [json.loads(s) for s in out.splitlines()]
                self.assertIn("energy.charging", packets[0]["tools"])
                receipts = [r["result"] for r in packets if r["type"] == "receipt"]
                self.assertEqual(receipts[0]["result"]["source"], "fixture")
                self.assertTrue(receipts[1]["result"]["items"])
                results.append(receipts)
                run = json.loads(report.read_text())["runs"][0]
                self.assertEqual(run["score"]["status"], "matched")
                self.assertEqual([c["name"] for c in run["commits"]], ["hvac.set_temperature"])
            self.assertEqual(*results)
