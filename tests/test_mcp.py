"""Black-box checks: every exchange uses the shipped stdio entry point."""

import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REVISION = "2025-11-25"
READY = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def request(rpc_id, method, **params):
    return {"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params}


def init(version=REVISION):
    return request(1, "initialize", protocolVersion=version, capabilities={},
                   clientInfo={"name": "smoke", "version": "1"})


def window(view, action, request_id, targets, **params):
    args = {"request_id": request_id, "targets": targets, **params}
    if view == "grouped":
        args["action"] = action
        return {"name": "window_control", "arguments": args}
    return {"name": "window." + action, "arguments": args}


def exchange(messages, *, view="grouped", seat="driver", profile="standard", log=None):
    lines = [m if isinstance(m, str) else json.dumps(m) for m in messages]
    command = [sys.executable, "-B", "-m", "cabin.mcp", "--view", view,
               "--seat", seat, "--profile", profile]
    if log is not None:
        command.extend(["--log", str(log)])
    proc = subprocess.run(
        command,
        cwd=ROOT, input="\n".join(lines) + "\n", encoding="utf-8",
        capture_output=True, check=True, timeout=15,
    )
    return [json.loads(line) for line in proc.stdout.splitlines()]


def public(frame):
    result = frame["result"]
    if json.loads(result["content"][0]["text"]) != result["structuredContent"]:
        raise AssertionError("text and structured results differ")
    return result["structuredContent"]


class StdioTests(unittest.TestCase):
    def test_list_call_retry_and_observe_through_both_views(self):
        for view in ("grouped", "flat"):
            with self.subTest(view=view):
                change = window(view, "set_position", "virtual-1", ["front_right"], percent=35)
                observe = window(view, "get", "virtual-2", ["front_right"])
                responses = exchange([
                    init(), READY, request(2, "tools/list"), request(3, "tools/call", **change),
                    request(4, "tools/call", **change), request(5, "tools/call", **observe),
                ], view=view)
                self.assertEqual([r["id"] for r in responses], [1, 2, 3, 4, 5])
                self.assertEqual(responses[0]["result"]["protocolVersion"], REVISION)
                tools = {t["name"]: t for t in responses[1]["result"]["tools"]}
                self.assertIn(change["name"], tools)
                self.assertNotIn("window.set_position" if view == "grouped" else "window_control", tools)
                self.assertFalse(responses[2]["result"]["isError"])
                self.assertEqual(public(responses[2]), public(responses[3]))
                self.assertEqual(public(responses[4])["result"]["items"][0]["actual"], 35)

    def test_permissions_partial_outcome_and_public_boundary(self):
        responses = exchange([
            init(), READY,
            request(2, "tools/call", **window("grouped", "open", "batch", ["front"])),
            request(3, "tools/call", **window("grouped", "open", "spoof", ["front_left"], seat="driver")),
            request(4, "tools/call", **window("grouped", "get", "check", ["front"])),
            request(5, "tools/call", **window("grouped", "open", "rear", ["rear_left"])),
        ], seat="passenger", profile="basic")
        self.assertTrue(responses[1]["result"]["isError"])
        items = public(responses[1])["result"]["items"]
        self.assertEqual([i["status"] for i in items], ["rejected", "applied"])
        self.assertTrue(responses[2]["result"]["isError"])
        state = public(responses[3])["result"]["items"]
        self.assertEqual([i["actual"] for i in state], [0, 100])
        self.assertTrue(responses[4]["result"]["isError"])
        self.assertIn("unsupported_window", str(public(responses[4])))
        for frame in responses[1:]:
            self.assertNotIn('"faults"', json.dumps(frame))
            self.assertNotIn('"requests"', json.dumps(frame))

    def test_negotiation_notification_silence_and_protocol_errors(self):
        calls = [
            "not JSON", "[]", request(0, "ping"), request(7, "tools/list"),
            request(8, "initialize"), init("unrecognized-client-revision"), request(9, "tools/list"),
            READY, request(10, "tools/call", name="internal.inspect"),
            {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 99}},
            {"jsonrpc": "2.0", "method": "tools/call", "params": window("flat", "open", "bad", ["all"])},
            request(11, "tools/call", **window("flat", "get", "ok", ["all"])),
            request(12, "tools/list", cursor="invalid"), request(13, "nonexistent"),
            request(14, "tools/call", name="window.open", arguments=[]),
            request(15, "tools/call", name="window.open", arguments={"targets": ["all"]}),
            request("pong", "ping"),
        ]
        replies = exchange(calls, view="flat")
        ids = [r["id"] for r in replies]
        self.assertEqual(ids, [None, None, 0, 7, 8, 1, 9, 10, 11, 12, 13, 14, 15, "pong"])
        self.assertEqual([r["error"]["code"] for r in replies if "error" in r],
                         [-32700, -32600, -32002, -32602, -32002, -32602, -32602, -32601, -32602])
        self.assertEqual(replies[5]["result"]["protocolVersion"], REVISION)
        self.assertTrue(all(i["actual"] == 0 for i in public(replies[8])["result"]["items"]))
        self.assertTrue(replies[-2]["result"]["isError"])
        self.assertEqual(public(replies[-2])["code"], "invalid_args")
        self.assertIn("request_id", public(replies[-2])["detail"])
        self.assertEqual(replies[-1]["result"], {})

    def test_real_stdio_session_exports_replayable_window_outcomes(self):
        from cabin.engine import Engine

        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "events.jsonl"
            change = window("grouped", "set_position", "batch", ["front"], percent=35)
            replies = exchange(
                [init(), READY, request(2, "tools/call", **change), request(3, "tools/call", **change)],
                seat="passenger", profile="basic", log=archive,
            )
            self.assertEqual(len(replies), 3)  # stdout contains RPC responses only.
            rows = [json.loads(line) for line in archive.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(sum(r["kind"] == "tool.commit" for r in rows), 1)
        self.assertEqual(sum(r["kind"] == "tool.deduplicated" for r in rows), 1)
        per_window = [r["data"] for r in rows if r["kind"] == "window.result"]
        self.assertEqual([item["status"] for item in per_window], ["rejected", "applied"])
        self.assertEqual([item["actual"] for item in per_window], [0, 35])
        replayed = Engine.replay(rows)
        self.assertEqual(replayed.events, rows)
        checked = replayed.call("verify-after-replay", "window.get", {"targets": ["front_right"]})
        self.assertEqual(checked["result"]["items"][0]["actual"], 35)

    def test_navigation_edits_preserve_remaining_trip_through_both_views(self):
        plan = {"destination": "south_station", "preference": "avoid_tolls"}
        actions = [
            ("route_preview", "preview", plan),
            ("navigation_status", "status", {}),
            ("navigation_control", "start", plan),
            ("trip_change", "add_stop", {"poi_id": "lake_park"}),
            ("trip_change", "add_stop", {"poi_id": "tech_plaza"}),
            ("trip_change", "replace_stop", {"index": 0, "poi_id": "clinic_east"}),
            ("trip_change", "remove_stop", {"index": 0}),
            ("trip_change", "remove_stop", {"index": 0, "seat": "driver"}),
            ("navigation_status", "status", {}),
        ]
        for view in ("grouped", "flat"):
            with self.subTest(view=view):
                frames = [init(), READY]
                for rpc_id, (group, action, params) in enumerate(actions, 2):
                    args = {"request_id": f"trip-{rpc_id}", **params}
                    name = "trip." + action
                    if view == "grouped":
                        name = group
                        args["action"] = action
                    frames.append(request(rpc_id, "tools/call", name=name, arguments=args))
                replies = exchange(frames, view=view, seat="unknown")[1:]
                self.assertEqual(len(replies), len(actions))
                preview, idle, start, first, both, replaced, removed, spoof, final = map(public, replies)
                self.assertEqual(preview["result"]["selected"]["status"], "preview")
                self.assertEqual(preview["result"]["selected"]["destination"], plan["destination"])
                self.assertEqual(idle["result"]["status"], "idle")
                self.assertIsNone(idle["result"]["destination"])
                self.assertEqual(idle["result"]["preference"], "fastest")
                for state, stops in (
                    (start, []), (first, ["lake_park"]), (both, ["lake_park", "tech_plaza"]),
                    (replaced, ["clinic_east", "tech_plaza"]), (removed, ["tech_plaza"]),
                    (final, ["tech_plaza"]),
                ):
                    self.assertEqual(state["status"], "ok")
                    self.assertEqual(state["result"]["status"], "active")
                    self.assertEqual(state["result"]["destination"], plan["destination"])
                    self.assertEqual(state["result"]["preference"], plan["preference"])
                    self.assertEqual(state["result"]["stops"], stops)
                self.assertEqual((spoof["status"], spoof["code"]), ("rejected", "invalid_args"))
                self.assertEqual(removed["result"], final["result"])

    def test_official_python_sdk_v1_client(self):
        try:
            sdk_version = version("mcp")
        except PackageNotFoundError:
            self.skipTest("可选官方 MCP Python SDK 未安装")
        if sdk_version.split(".")[0] != "1":
            self.skipTest("此互操作测试面向官方 SDK 1.x 的握手接口")
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def check(view):
            server = StdioServerParameters(
                command=sys.executable, args=["-B", "-m", "cabin.mcp", "--view", view], cwd=ROOT,
            )
            async with stdio_client(server) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    meta = await session.initialize()
                    self.assertEqual(meta.protocolVersion, REVISION)
                    available = await session.list_tools()
                    args = window(view, "get", "sdk-1", ["front_right"])
                    self.assertIn(args["name"], [t.name for t in available.tools])
                    result = await session.call_tool(**args)
                    self.assertFalse(result.isError)
                    self.assertEqual(result.structuredContent["result"]["items"][0]["actual"], 0)

        for view in ("grouped", "flat"):
            with self.subTest(view=view):
                asyncio.run(asyncio.wait_for(check(view), timeout=15))
