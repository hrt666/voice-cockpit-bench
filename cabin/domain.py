"""Pure cabin rules. A change replaces an entire top-level state field."""

from copy import deepcopy


POIS = {
    "north_station": "云桥北站",
    "south_station": "云桥南站",
    "lake_park": "星湾湖公园",
    "tech_plaza": "流光科技广场",
}

_TEMPERATURE = {"type": "number", "minimum": 16, "maximum": 30, "multipleOf": 0.5}
_MEDIA = {
    "playing": {"type": "boolean"},
    "volume": {"type": "integer", "minimum": 0, "maximum": 100},
}


def _schema(description, properties=None, required=(), *, minimum=0):
    return {
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties or {},
            "required": list(required),
            "minProperties": minimum,
            "additionalProperties": False,
        },
    }


TOOLS = {
    "vehicle.observe": _schema("读取当前公开车机状态。"),
    "nav.search": _schema(
        "按名称或编号查询固定地点，空字符串列出全部地点。",
        {"query": {"type": "string"}},
        ["query"],
    ),
    "nav.start": _schema(
        "将固定地点设为当前导航目的地。",
        {"poi_id": {"type": "string", "enum": list(POIS)}},
        ["poi_id"],
    ),
    "nav.cancel": _schema("取消当前导航。"),
    "climate.set": _schema("按环境提供的座位调节本侧温度。", {"celsius": _TEMPERATURE}, ["celsius"]),
    "media.set": _schema("设置媒体播放状态或音量。", _MEDIA, minimum=1),
}


class DomainError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def initial_state():
    return {
        "motion": "parked",
        "climate": {"driver": 21, "passenger": 21},
        "navigation": {"destination": None},
        "media": {"playing": False, "volume": 40},
        "feedback": {"ducked": False, "speaking": False},
    }


def public(state):
    """Construct a detached allowlisted observation even if private fields grow."""
    return {
        "motion": state["motion"],
        "climate": {seat: state["climate"][seat] for seat in ("driver", "passenger")},
        "navigation": {"destination": state["navigation"]["destination"]},
        "media": {key: state["media"][key] for key in ("playing", "volume")},
        "feedback": {key: state["feedback"][key] for key in ("ducked", "speaking")},
    }


def _keys(args, allowed, required=()):
    if not isinstance(args, dict):
        raise DomainError("invalid_args", "参数必须是 JSON 对象。")
    if args.keys() - set(allowed) or set(required) - args.keys():
        raise DomainError("invalid_args", "参数包含未知字段或缺少必填字段。")


def _climate(state, seat, celsius):
    if type(celsius) not in (int, float) or not 16 <= celsius <= 30 or celsius * 2 % 1:
        raise DomainError("invalid_args", "温度范围为 16 至 30 °C，步长为 0.5 °C。")
    return {"climate": {**state["climate"], seat: celsius}}


def _media(state, args):
    if not args:
        raise DomainError("invalid_args", "至少提供播放状态或音量。")
    if "playing" in args and type(args["playing"]) is not bool:
        raise DomainError("invalid_args", "播放状态必须是布尔值。")
    if "volume" in args and (type(args["volume"]) is not int or not 0 <= args["volume"] <= 100):
        raise DomainError("invalid_args", "音量必须是 0 至 100 的整数。")
    return {"media": {**state["media"], **args}}


def _navigation(poi_id):
    if not isinstance(poi_id, str):
        raise DomainError("invalid_args", "目的地编号必须是字符串。")
    if poi_id not in POIS:
        raise DomainError("unknown_poi", "找不到该目的地。")
    return {"navigation": {"destination": poi_id}}


def resolve_tool(name, args, state, speaker):
    """Return proposed changes and a result; the caller owns commit and delivery."""
    if not isinstance(name, str) or name not in TOOLS:
        raise DomainError("unknown_tool", "没有这个公开工具。")
    schema = TOOLS[name]["inputSchema"]
    _keys(args, schema["properties"], schema["required"])

    if name == "vehicle.observe":
        return {}, public(state)
    if name == "nav.search":
        if not isinstance(args["query"], str):
            raise DomainError("invalid_args", "查询词必须是字符串。")
        query = args["query"].strip().casefold()
        matches = [
            {"id": poi_id, "name": label}
            for poi_id, label in POIS.items()
            if query in poi_id.casefold() or query in label.casefold()
        ]
        return {}, {"matches": matches}
    if name == "climate.set":
        if speaker not in ("driver", "passenger"):
            raise DomainError("unknown_speaker", "请先确定发言人的座位。")
        changes = _climate(state, speaker, args["celsius"])
    elif name == "nav.start":
        changes = _navigation(args["poi_id"])
    elif name == "nav.cancel":
        changes = {"navigation": {"destination": None}}
    else:
        changes = _media(state, args)
        if state["motion"] == "driving" and args.get("volume", 0) > 70:
            raise DomainError("driving_restriction", "模拟行驶中，语音请求的音量上限为 70。")
    return changes, deepcopy(changes)


def resolve_manual(domain, args, state):
    """Return proposed driver, passenger or test-bench inputs for the engine."""
    if domain == "motion":
        _keys(args, ("value",), ("value",))
        if args["value"] not in ("parked", "driving"):
            raise DomainError("invalid_args", "车况必须为 parked 或 driving。")
        return {"motion": args["value"]}
    if domain == "climate":
        _keys(args, ("seat", "celsius"), ("seat", "celsius"))
        if args["seat"] not in ("driver", "passenger"):
            raise DomainError("invalid_args", "请选择主驾或副驾。")
        return _climate(state, args["seat"], args["celsius"])
    if domain == "media":
        _keys(args, _MEDIA)
        return _media(state, args)
    if domain == "navigation":
        _keys(args, ("poi_id",), ("poi_id",))
        if args["poi_id"] is None:
            return {"navigation": {"destination": None}}
        return _navigation(args["poi_id"])
    raise DomainError("unknown_domain", "没有这个手动控制项。")
