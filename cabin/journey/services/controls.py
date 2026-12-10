"""Simulated seat, map viewport and interior lamp decisions."""

from copy import deepcopy

from ...domain import DomainError, resolve_tool
from .schema import BOOL, numeric, operation, text_arg


LEVEL = numeric("integer", 0, 3)
OPS = {
    "cabin.get": operation("读取两侧座椅、当前音乐及音量、空调、地图视图和车内灯。"),
    "seat.set_massage": operation("按发言位置调本侧按摩，0 关、3 最高。", {"level": LEVEL}, ["level"], mode="write"),
    "seat.set_heat": operation("按发言位置调本侧座椅加热，0 关、3 最高。", {"level": LEVEL}, ["level"], mode="write"),
    "media.adjust_volume": operation("按当前音量增减；沿用 media.set 的模拟行驶限制。",
        {"delta": numeric("integer", -100, 100)}, ["delta"], mode="write"),
    "map.set_view": operation("切换地图跟随或全览显示。", {"mode": text_arg(values=("overview", "follow"))},
                              ["mode"], mode="write"),
    "map.zoom": operation("相对调整地图缩放等级，正数放大、负数缩小。", {"delta": numeric("integer", -4, 4)},
                          ["delta"], mode="write"),
    "light.set": operation("设置模拟乘员舱内灯总开关。", {"on": BOOL}, ["on"], mode="write"),
}


def initial():
    return {"seat_comfort": {s: {"massage": 0, "heat": 0} for s in ("driver", "passenger")},
            "map_view": {"mode": "follow", "zoom": 12}, "cabin_light": {"on": False},
            "player": {"item_id": None}}


def resolve(op, args, state, seat):
    if op == "cabin.get":
        return {}, {k: deepcopy(state[k]) for k in ("seat_comfort", "map_view", "cabin_light", "climate",
                                                    "media", "player")}
    if op in ("seat.set_massage", "seat.set_heat"):
        if seat not in ("driver", "passenger"):
            raise DomainError("unknown_speaker", "当前座位未知，请先确定发言位置。")
        comfort = deepcopy(state["seat_comfort"])
        field = "massage" if op == "seat.set_massage" else "heat"
        comfort[seat][field] = args["level"]
        return {"seat_comfort": comfort}, {"seat": seat, **comfort[seat]}
    if op == "media.adjust_volume":
        if args["delta"] == 0:
            raise DomainError("invalid_args", "音量增减值不能为零。")
        return resolve_tool("media.set", {"volume": state["media"]["volume"] + args["delta"]}, state, seat)
    if op == "light.set":
        lamp = {"on": args["on"]}
        return {"cabin_light": lamp}, lamp
    view = state["map_view"].copy()
    if op == "map.set_view":
        view["mode"] = args["mode"]
    else:
        zoom = view["zoom"] + args["delta"]
        if args["delta"] == 0 or not 1 <= zoom <= 20:
            raise DomainError("invalid_zoom", "缩放步长不能为零，结果须在 1–20 级内。")
        view["zoom"] = zoom
    return {"map_view": view}, {**view, "route_destination": state["trip"]["destination"]}
