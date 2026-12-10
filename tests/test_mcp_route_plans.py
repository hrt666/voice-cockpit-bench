"""Select only IDs a real stdio client has received in this conversation."""

import asyncio
import json
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version
from itertools import islice
from pathlib import Path

from tests.test_mcp import READY, REVISION, ROOT, init, public, request


NAMES = {
    "trip.preview": ("route_preview", "preview"),
    "trip.select_alternative": ("navigation_control", "select_alternative"),
    "trip.status": ("navigation_status", "status"),
    "trip.replace_destination": ("trip_change", "replace_destination"),
    "location.current": ("poi_search", "current_location"),
}


def wire(view, op, request_id, **params):
    args = {"request_id": request_id, **params}
    if view == "grouped":
        name, args["action"] = NAMES[op]
    else:
        name = op
    return {"name": name, "arguments": args}


def second(plan):
    item = next(item for item in plan["alternatives"] if item["ordinal"] == 2)
    return {"plan_id": plan["plan_id"], "option_id": item["option_id"]}


class Client:
    def __init__(self, process, view):
        self.process = process
        self.view = view
        self.next_id = 2

    async def send(self, message):
        self.process.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        await self.process.stdin.drain()
        if "id" in message:
            line = await asyncio.wait_for(self.process.stdout.readline(), timeout=10)
            frame = json.loads(line)
            if frame.get("id") != message["id"] or "error" in frame:
                raise AssertionError(frame)
            return frame

    async def call(self, op, *, rid=None, **params):
        number = self.next_id
        self.next_id += 1
        args = wire(self.view, op, rid or f"request-{number}", **params)
        return public(await self.send(request(number, "tools/call", **args)))


@asynccontextmanager
async def connected(view, *, log=None, refresh_fixture=False):
    args = (["-m", "tests.test_mcp_route_plans", view] if refresh_fixture
            else ["-m", "cabin.mcp", "--view", view])
    if log is not None:
        args.extend(["--log", str(log)])
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-B", *args, cwd=ROOT, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, limit=1024 * 1024,
    )
    try:
        client = Client(process, view)
        handshake = await client.send(init())
        if handshake["result"]["protocolVersion"] != REVISION:
            raise AssertionError(handshake)
        await client.send(READY)
        listing = await client.send(request("list", "tools/list"))
        names = {item["name"] for item in listing["result"]["tools"]}
        expected = set(NAMES) if view == "flat" else {group for group, _ in NAMES.values()}
        if not expected <= names or "route_candidates" in names:
            raise AssertionError(names)
        yield client
    finally:
        process.stdin.close()
        try:
            code = await asyncio.wait_for(process.wait(), timeout=10)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise
        if code:
            raise AssertionError(f"MCP child exited with {code}")


class RoutePlanStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_select_displayed_option_retry_and_refuse_old_trip(self):
        for view in ("grouped", "flat"):
            with self.subTest(view=view), tempfile.TemporaryDirectory() as directory:
                log = Path(directory) / "events.jsonl"
                async with connected(view, log=log) as cli:
                    location = await cli.call("location.current")
                    self.assertEqual(location["result"]["source"], "fixture")
                    args = {"destination": "south_station", "stops": ["lake_park"]}
                    shown = (await cli.call("trip.preview", **args))["result"]
                    again = (await cli.call("trip.preview", **args))["result"]
                    self.assertEqual(shown, again)
                    pair = second(shown)
                    other = (await cli.call("trip.preview", destination="north_station"))["result"]
                    wrong = await cli.call("trip.select_alternative", plan_id=other["plan_id"],
                                           option_id=pair["option_id"])
                    self.assertEqual(wrong["code"], "unknown_option")
                    invalid = await cli.call("trip.select_alternative", plan_id=shown["plan_id"], index=2)
                    self.assertEqual(invalid["code"], "invalid_args")
                    self.assertEqual((await cli.call("trip.status"))["result"]["status"], "idle")

                    selected = await cli.call("trip.select_alternative", rid="chosen", **pair)
                    self.assertEqual(selected["status"], "ok")
                    self.assertEqual(selected, await cli.call("trip.select_alternative", rid="chosen", **pair))
                    trip = (await cli.call("trip.status"))["result"]
                    self.assertEqual(trip["status"], "active")
                    self.assertEqual(trip["destination"], "south_station")
                    self.assertEqual(trip["stops"], ["lake_park"])
                    self.assertEqual(trip["preference"], shown["alternatives"][1]["preference"])

                    current = (await cli.call("trip.preview", **args))["result"]
                    self.assertGreater(current["route_revision"], shown["route_revision"])
                    blocked = await cli.call("trip.select_alternative", **second(current))
                    self.assertEqual(blocked["code"], "trip_exists")
                    updated = await cli.call("trip.replace_destination", destination="tech_plaza")
                    self.assertEqual(updated["status"], "ok")
                    stale = await cli.call("trip.select_alternative", **second(current))
                    self.assertEqual(stale["code"], "stale_plan")
                    self.assertEqual((await cli.call("trip.status"))["result"]["destination"], "tech_plaza")
                rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
                kinds = [r["kind"] for r in rows if r["data"].get("id") == "chosen"]
                self.assertEqual(kinds.count("tool.commit"), 1)
                self.assertEqual(kinds.count("tool.deduplicated"), 1)

    async def test_operator_refresh_during_stdio_conversation(self):
        for view in ("grouped", "flat"):
            with self.subTest(view=view):
                async with connected(view, refresh_fixture=True) as cli:
                    args = {"destination": "south_station"}
                    original = (await cli.call("trip.preview", **args))["result"]
                    self.assertEqual([x["preference"] for x in original["alternatives"]], ["fastest", "shortest"])
                    stale = await cli.call("trip.select_alternative", **second(original))
                    self.assertEqual(stale["code"], "stale_candidates")
                    self.assertEqual((await cli.call("trip.status"))["result"]["status"], "idle")
                    current = (await cli.call("trip.preview", **args))["result"]
                    self.assertEqual([x["preference"] for x in current["alternatives"]], ["fastest", "avoid_tolls"])
                    self.assertEqual(original["route_revision"], current["route_revision"])
                    self.assertGreater(current["candidate_generation"], original["candidate_generation"])
                    old_a, old_b = original["alternatives"]
                    new_a, new_c = current["alternatives"]
                    self.assertEqual(old_a["route_id"], new_a["route_id"])
                    self.assertNotEqual(old_a["option_id"], new_a["option_id"])
                    self.assertNotEqual(old_b["route_id"], new_c["route_id"])
                    self.assertNotEqual(old_b["option_id"], new_c["option_id"])
                    self.assertEqual((await cli.call("trip.select_alternative", **second(current)))["status"], "ok")
                    self.assertEqual((await cli.call("trip.status"))["result"]["preference"], "avoid_tolls")

    async def test_official_sdk_selects_a_returned_option(self):
        try:
            if version("mcp").split(".")[0] != "1":
                self.skipTest("此用例面向 MCP Python SDK 1.x")
        except PackageNotFoundError:
            self.skipTest("未安装可选 MCP Python SDK")
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        for view in ("grouped", "flat"):
            with self.subTest(view=view):
                server = StdioServerParameters(command=sys.executable, args=["-B", "-m", "cabin.mcp", "--view", view], cwd=ROOT)
                async with stdio_client(server) as (reader, writer), ClientSession(reader, writer) as session:
                    await session.initialize()
                    shown = await session.call_tool(**wire(view, "trip.preview", "q", destination="south_station"))
                    pair = second(shown.structuredContent["result"])
                    selected = await session.call_tool(**wire(view, "trip.select_alternative", "choose", **pair))
                    self.assertFalse(selected.isError)
                    self.assertEqual(selected.structuredContent["result"]["status"], "active")


def serve_refresh_fixture(view):
    """Trusted test schedule. Never interpret operator controls from a wire message."""
    from cabin.mcp import Session, run

    fixture = Session(view, "driver", "standard")
    fixture.engine.apply({"op": "route_candidates", "batch": "ab"})

    def frames():
        # Four inbound frames: initialize, initialized, list, first preview. The
        # production transport flushes its reply before asking for the next.
        yield from islice(sys.stdin.buffer, 4)
        fixture.engine.apply({"op": "route_candidates", "batch": "ac"})
        yield from sys.stdin.buffer

    run(fixture, frames(), sys.stdout.buffer)


if __name__ == "__main__":
    serve_refresh_fixture(sys.argv[1])
