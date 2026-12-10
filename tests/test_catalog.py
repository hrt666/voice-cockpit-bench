"""Tool directories and the paired deterministic scenario via both public views."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cabin.catalog import run_scenario
from cabin.engine import Engine
from cabin.registry import OPERATIONS, export_tools


ROOT = Path(__file__).resolve().parents[1]


def cli(*args):
    return subprocess.run([sys.executable, "-B", "-m", *args], cwd=ROOT, capture_output=True,
                          text=True, check=True, timeout=10).stdout


class CatalogTests(unittest.TestCase):
    def test_exported_operations_and_tools_agree_with_actual_wire_catalogs(self):
        operations = json.loads(cli("cabin.catalog", "operations"))
        rows = {op["operation_id"]: op for op in operations}
        self.assertEqual(set(OPERATIONS), set(rows))
        self.assertEqual(len(rows), len(operations))
        for view in ("grouped", "flat"):
            tools = json.loads(cli("cabin.catalog", "tools", "--view", view))
            self.assertEqual(export_tools(view), tools)
            for tool in tools:
                ids = tool["_meta"]["cabin-sim.local/operations"]
                for op in ids:
                    self.assertEqual(OPERATIONS[op]["action"], rows[op]["action"])
                    self.assertEqual(OPERATIONS[op]["mode"], rows[op]["mode"])
                    if view == "grouped":
                        self.assertEqual(tool["name"], rows[op]["group"])
                    else:
                        self.assertEqual(tool["inputSchema"], rows[op]["inputSchema"])

    def test_same_fixture_has_different_wire_names_but_identical_execution(self):
        grouped, group_calls = run_scenario("grouped")
        flat, flat_calls = run_scenario("flat")
        self.assertEqual(grouped.inspect(), flat.inspect())
        self.assertEqual(grouped.events, flat.events)
        self.assertEqual(len(group_calls), len(flat_calls))
        for left, right in zip(group_calls, flat_calls):
            self.assertEqual(left["request_id"], right["request_id"])
            self.assertEqual(left["response"], right["response"])
            op = left["operation"]
            self.assertEqual(op, right["operation"])
            self.assertEqual(OPERATIONS[op]["group"], left["tool"])
            self.assertEqual(op, right["tool"])
        self.assertEqual(grouped.inspect(), Engine.replay(grouped.events).inspect())

    def test_cli_logs_replay_and_retain_one_window_commit_two_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            logs = []
            digests = []
            for view in ("grouped", "flat"):
                path = Path(directory) / f"{view}.jsonl"
                summary = json.loads(cli("cabin.catalog", "scenario", "--view", view, "--log", str(path)))
                log = path.read_bytes()
                events = [json.loads(line) for line in log.splitlines()]
                logs.append(log)
                digests.append(summary["canonical_events_sha256"])
                self.assertIn("重放验证通过", cli("cabin", "replay", str(path)))
                self.assertEqual("passed", summary["checks"])
                self.assertEqual(view, summary["view"])
                self.assertEqual(len(events), summary["events"])
                self.assertEqual(["clinic_west"], summary["trip"]["stops"])
                self.assertEqual("north_station_east_gate", summary["trip"]["destination"])
                self.assertEqual("avoid_tolls", summary["trip"]["preference"])
                self.assertEqual({"driver": 22, "passenger": 24}, summary["climate"])
                kinds = [e["kind"] for e in events if e["data"].get("id") == "window-35"]
                self.assertEqual(2, kinds.count("tool.request"))
                self.assertEqual(1, kinds.count("tool.commit"))
                self.assertEqual(1, kinds.count("tool.deduplicated"))
            self.assertEqual(digests[0], digests[1])
            self.assertEqual(logs[0], logs[1])


if __name__ == "__main__":
    unittest.main()
