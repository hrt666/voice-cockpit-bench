"""Export either MCP catalog or run one canonical fixture through that catalog."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from .__main__ import save_log
from .engine import Engine, canonical
from .registry import OPERATIONS, dispatch, export_tools, wire_call


def operation_catalog():
    """Atomic IDs plus the actual standalone wire schema, including request_id."""
    schemas = {tool["name"]: tool["inputSchema"] for tool in export_tools("flat")}
    return [
        {"operation_id": op, "group": spec["group"], "action": spec["action"],
         "mode": spec["mode"], "description": spec["description"], "inputSchema": schemas[op]}
        for op, spec in OPERATIONS.items()
    ]


def check(label, actual, expected):
    if actual != expected:
        raise ValueError(f"{label} 校验失败：预期 {expected!r}，实际 {actual!r}")


def run_scenario(view):
    """Use the same IDs, environment events and business operations in both views."""
    engine = Engine(profile="standard")
    trace = []

    def call(request_id, op, params, expected="ok"):
        name, arguments = wire_call(op, params, request_id, view)
        before = engine.inspect()["state"]
        seq = engine.sequence
        reply = dispatch(engine, view, name, arguments)
        trace.append({"request_id": request_id, "operation": op, "tool": name, "response": reply})
        check(request_id, reply["status"], expected)
        if OPERATIONS[op]["mode"] == "read":
            check(f"{request_id} 读取前后车机状态", engine.inspect()["state"], before)
            commits = [row for row in engine.events_since(seq) if row["kind"] == "tool.commit"]
            check(f"{request_id} 查询提交", commits, [])
        return reply.get("result", {})

    def seat(value):
        engine.apply({"op": "speaker", "seat": value})

    seat("driver")
    target = {"targets": ["rear_left"], "percent": 35}
    engine.apply({"op": "fault", "id": "window-35", "mode": "drop_ack"})
    call("window-35", "window.set_position", target, expected="timeout")
    seen = call("window-after-timeout", "window.get", {"targets": ["all"]})
    openings = {item["window"]: (item["actual"], item["target"]) for item in seen["items"]}
    check("丢回执后的四窗读数", openings, {
        "front_left": (0, 0), "front_right": (0, 0), "rear_left": (35, 35), "rear_right": (0, 0),
    })
    call("window-35", "window.set_position", target)
    seat("passenger")
    partial = call("window-front", "window.open", {"targets": ["front"]}, expected="partial")
    check("副驾操作前排", partial["outcome"], "partial")
    check("两扇前窗各自执行结果",
          [(i["window"], i["status"], i["actual"]) for i in partial["items"]],
          [("front_left", "rejected", 0), ("front_right", "applied", 100)])
    seat("unknown")
    call("window-denied", "window.close", {"targets": ["all"]}, expected="rejected")

    seat("driver")
    destination = "north_station_east_gate"
    preference = "avoid_tolls"
    call("trip-begin", "trip.start", {"destination": destination, "preference": preference})
    call("trip-stop-1", "trip.add_stop", {"poi_id": "lake_park"})
    call("trip-stop-2", "trip.add_stop", {"poi_id": "willow_charger"})
    preview = call("trip-preview", "trip.preview", {"destination": "south_station"})
    check("另一目的地预览", preview["selected"]["destination"], "south_station")
    check("预览后的两个原途经点", engine.inspect()["state"]["trip"]["stops"], ["lake_park", "willow_charger"])
    for request_id, op, params, expected_stops in [
        ("trip-replace", "trip.replace_stop", {"index": 0, "poi_id": "clinic_west"}, ["clinic_west", "willow_charger"]),
        ("trip-remove", "trip.remove_stop", {"index": 1}, ["clinic_west"]),
    ]:
        trip = call(request_id, op, params)
        check("局部改行程", (trip["status"], trip["destination"], trip["preference"], trip["stops"]),
              ("active", destination, preference, expected_stops))
    check("行程状态查询", call("trip-read", "trip.status", {}), engine.inspect()["state"]["trip"])

    engine.apply({"op": "manual", "domain": "climate", "args": {"seat": "passenger", "celsius": 24}})
    original = call("hvac-before", "hvac.get", {})
    call("hvac-driver", "hvac.set_temperature", {"celsius": 22})
    call("hvac-fan", "hvac.set_fan", {"level": 3})
    result = call("hvac-after", "hvac.get", {})
    check("空调定点修改", result, {
        "climate": {"driver": 22, "passenger": 24}, "hvac": {**original["hvac"], "fan_level": 3},
    })
    commits = [row["data"]["id"] for row in engine.events if row["kind"] == "tool.commit"]
    check("完整提交顺序", commits, [
        "window-35", "window-front", "trip-begin", "trip-stop-1", "trip-stop-2",
        "trip-replace", "trip-remove", "hvac-driver", "hvac-fan",
    ])
    return engine, trace


def scenario_summary(view, engine, trace):
    rows = engine.events
    counts = Counter(row["kind"] for row in rows)
    state = engine.inspect()["state"]
    return {
        "view": view, "tools": len(export_tools(view)), "operations": len(OPERATIONS),
        "calls": len(trace), "commits": counts["tool.commit"], "events": len(rows),
        "canonical_events_sha256": hashlib.sha256(canonical(rows).encode("utf-8")).hexdigest(),
        "checks": "passed",
        "windows": state["windows"], "trip": state["trip"],
        "climate": state["climate"], "hvac": state["hvac"],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="导出车机能力、MCP 工具目录，或验证两种视图的同一场景")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("operations", help="输出已实现的原子操作目录及参数 schema")
    tools = commands.add_parser("tools", help="输出当前视图实际公开的 MCP 工具定义")
    scenario = commands.add_parser("scenario", help="经真实工具分派运行确定性场景")
    for command in (tools, scenario):
        command.add_argument("--view", choices=("grouped", "flat"), default="grouped")
    scenario.add_argument("--log", type=Path, metavar="PATH", help="输出原始可重放引擎 JSONL")
    args = parser.parse_args(argv)
    try:
        if args.command == "operations":
            output = operation_catalog()
        elif args.command == "tools":
            output = export_tools(args.view)
        else:
            engine, trace = run_scenario(args.view)
            output = scenario_summary(args.view, engine, trace)
            if args.log:
                save_log(args.log, engine.events)
        print(json.dumps(output, indent=2, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
