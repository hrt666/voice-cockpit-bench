"""Two Chinese navigation dialogues using the real public tool dispatcher."""

import argparse
import json
import sys
from pathlib import Path

from .__main__ import save_log
from .engine import Engine
from .registry import dispatch, wire_call


def expect(label, value, expected):
    if value != expected:
        raise ValueError(f"{label}：预期 {expected!r}，得到 {value!r}")


def second_choice(preview):
    option = preview["alternatives"][1]
    expect("展示顺序", option["ordinal"], 2)
    return {"plan_id": preview["plan_id"], "option_id": option["option_id"]}


def visible_result(op, reply):
    if reply["status"] != "ok":
        return reply
    result = reply["result"]
    if op == "trip.preview":
        return {
            "plan_id": result["plan_id"], "route_revision": result["route_revision"],
            "candidate_generation": result["candidate_generation"],
            "alternatives": [
                {key: option[key] for key in ("ordinal", "route_id", "option_id", "preference", "eta_min", "distance_m")}
                for option in result["alternatives"]
            ],
        }
    if "matches" in result:
        return {"distance_from": result["distance_from"], "matches": [
            {key: place[key] for key in ("id", "name", "address", "distance_m")}
            for place in result["matches"]
        ]}
    if "destination" in result and "status" in result:
        return {key: result[key] for key in ("status", "destination", "stops", "preference")}
    return result


def run_demo(view):
    engine = Engine(profile="standard", seat="driver")
    transcript = []

    def call(rid, intent, op, params=None, denied=None):
        engine.apply({"op": "utterance", "source": "script", "text": intent})
        name, args = wire_call(op, params or {}, rid, view)
        reply = dispatch(engine, view, name, args)
        expect(rid, reply["status"], "rejected" if denied else "ok")
        if denied:
            expect(rid, reply["code"], denied)
        transcript.append({"id": rid, "intent": intent, "tool": name, "result": visible_result(op, reply)})
        return reply.get("result", {})

    def inject(label, action):
        reply = engine.apply(action)
        expect(label, reply["status"], "ok")
        transcript.append({"environment": label, "input": action})

    transcript.append({"scene": "行程被手动接管"})
    here = call("location", "我现在在哪？", "location.current")
    expect("模拟位置", here["source"], "fixture")
    nearby = call("nearby", "找我附近的充电站。", "poi.nearby", {"query": "充电站"})
    expect("周边搜索参照", nearby["distance_from"], "vehicle")
    expect("周边充电站", [p["id"] for p in nearby["matches"]], ["garden_charger"])
    address = call("address", "查一下临江西路36号是哪家诊所。", "poi.search", {"query": "临江西路36号"})
    expect("明确地址命中", [p["id"] for p in address["matches"]], ["clinic_west"])

    destination = {"destination": "north_station"}
    original = call("initial-plan", "去云桥北站，先把备选路线给我看。", "trip.preview", destination)
    original_choice = second_choice(original)
    inject("操作员在中控手动开始去云桥南站", {
        "op": "manual", "domain": "navigation", "args": {"poi_id": "south_station"},
    })
    call("manual-conflict", "走刚才去北站的第二条。", "trip.select_alternative", original_choice, "stale_plan")
    manual = call("after-manual", "现在导航还指向哪儿？", "trip.status")
    expect("旧方案不能覆盖手动行程", (manual["status"], manual["destination"]), ("active", "south_station"))
    call("cancel-manual", "确认结束去南站的导航。", "trip.cancel")
    fresh = call("new-north-plan", "重新规划去北站的路线。", "trip.preview", destination)
    if fresh["route_revision"] == original["route_revision"]:
        raise ValueError("重新规划未反映行程变更")
    call("confirmed-north", "确认按新展示的第二条去北站。", "trip.select_alternative", second_choice(fresh))
    active = call("north-active", "确认现在开始走哪条路线？", "trip.status")
    expect("新行程", (active["status"], active["destination"], active["preference"]),
           ("active", "north_station", fresh["alternatives"][1]["preference"]))
    along = call("along", "查现在这条路线沿途的充电站。", "poi.along_route", {"query": "充电站"})
    expect("沿途搜索参照", along["distance_from"], "route")
    expect("沿途充电站", [p["id"] for p in along["matches"]], ["willow_charger"])

    transcript.append({"scene": "行程不变，展示过的第二条路线被后台刷新"})
    inject("复位到独立的空闲场景", {"op": "reset"})
    inject("规划服务可用候选为 A、B", {"op": "route_candidates", "batch": "ab"})
    old = call("ab-plan", "再看一次去北站的路线，先别开始。", "trip.preview", destination)
    old_choice = second_choice(old)
    expect("旧候选", [p["preference"] for p in old["alternatives"]], ["fastest", "shortest"])
    inject("后台把可用候选更新为 A、C，乘员尚未看见新列表", {"op": "route_candidates", "batch": "ac"})
    call("refresh-conflict", "走第二条。", "trip.select_alternative", old_choice, "stale_candidates")
    idle = call("still-idle", "刚才有没有开始导航？", "trip.status")
    expect("旧次序不能启动新的第二条", (idle["status"], idle["destination"]), ("idle", None))
    new = call("ac-plan", "重新给我看现在能选的路线。", "trip.preview", destination)
    expect("刷新不改行程版本", new["route_revision"], old["route_revision"])
    expect("新候选", [p["preference"] for p in new["alternatives"]], ["fastest", "avoid_tolls"])
    expect("两批均保留同一条 A 路线", new["alternatives"][0]["route_id"], old["alternatives"][0]["route_id"])
    if new["alternatives"][1]["route_id"] == old["alternatives"][1]["route_id"]:
        raise ValueError("新一批的第二条仍指向旧路线 B")
    new_choice = second_choice(new)
    if (new["candidate_generation"] == old["candidate_generation"]
            or new["plan_id"] == old["plan_id"] or new_choice["option_id"] == old_choice["option_id"]):
        raise ValueError("候选刷新后版本或选择标识未更新")
    call("confirmed-c", "新版第二条是避开收费路的，确认按这条出发。", "trip.select_alternative", new_choice)
    final = call("final-status", "现在实际走的哪条？", "trip.status")
    expect("确认后启动新第二条", (final["status"], final["destination"], final["preference"]),
           ("active", "north_station", "avoid_tolls"))
    return engine, transcript


def main(argv=None):
    parser = argparse.ArgumentParser(description="演示导航方案受到手动接管或后台候选刷新时的行为")
    parser.add_argument("--view", choices=("grouped", "flat"), default="grouped")
    parser.add_argument("--log", type=Path, metavar="PATH", help="保存可重放的引擎 JSONL")
    args = parser.parse_args(argv)
    try:
        engine, transcript = run_demo(args.view)
        if args.log:
            save_log(args.log, engine.events)
        for row in transcript:
            if "scene" in row:
                print(f'\n【{row["scene"]}】')
            elif "environment" in row:
                print(f'环境：{row["environment"]}')
            else:
                print(f'乘员：{row["intent"]}')
                print(f'  {row["tool"]} → {json.dumps(row["result"], ensure_ascii=False)}')
        print(f"\n两段导航演示通过，{engine.sequence} 条引擎事件。")
    except (ValueError, OSError) as error:
        print(f"演示失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
