"""HVAC setpoints for a fictional cabin. Values represent settings, not measurements."""

from copy import deepcopy

from .domain import DomainError, _climate, _keys

AIR_MODES = ("auto", "face", "feet", "face_feet")


def _operation(action, description, params, mode="write"):
    return {
        "group": "hvac_control",
        "action": action,
        "description": description,
        "mode": mode,
        "params": params,
        "required": list(params),
    }


OPS = {
    "hvac.get": _operation("get", "读取两侧设定温度、共享风量、送风方式、内循环与除雾开关。", {}, "read"),
    "hvac.set_temperature": _operation("set_temperature", "按可信发言座位设置本侧温度，另一侧保持原值。", {
        "celsius": {"type": "number", "minimum": 16, "maximum": 30, "multipleOf": 0.5},
    }),
    "hvac.set_fan": _operation("set_fan", "设置前舱共享风量档位，模拟规则要求主驾。", {
        "level": {"type": "integer", "minimum": 1, "maximum": 5},
    }),
    "hvac.set_mode": _operation("set_mode", "设置前舱共享送风方式，模拟规则要求主驾。", {
        "mode": {"type": "string", "enum": list(AIR_MODES)},
    }),
    "hvac.set_recirculation": _operation("set_recirculation", "切换共享内循环开关，关闭时取外循环，模拟规则要求主驾。", {
        "enabled": {"type": "boolean"},
    }),
    "hvac.set_defog": _operation("set_defog", "切换指定风挡除雾设置，模拟规则要求主驾；basic 无后窗除雾。", {
        "glass": {"type": "string", "enum": ["front", "rear"]},
        "enabled": {"type": "boolean"},
    }),
}


def initial(profile="standard"):
    return {
        "fan_level": 2,
        "mode": "auto",
        "recirculation": False,
        "defog": {"front": False, "rear": None if profile == "basic" else False},
    }


def _public_settings(state, profile):
    settings = state["hvac"]
    return {
        "fan_level": settings["fan_level"],
        "mode": settings["mode"],
        "recirculation": settings["recirculation"],
        "defog": {
            "front": settings["defog"]["front"],
            "rear": None if profile == "basic" else settings["defog"]["rear"],
        },
    }


def resolve(op, args, state, seat, profile):
    """Return a proposed top-level patch and detached result for the gateway."""
    spec = OPS.get(op)
    if spec is None:
        raise DomainError("unknown_tool", "没有这个空调操作。")
    _keys(args, spec["params"], spec["required"])
    if op == "hvac.get":
        return {}, {
            "climate": {zone: state["climate"][zone] for zone in ("driver", "passenger")},
            "hvac": _public_settings(state, profile),
        }
    if seat not in ("driver", "passenger"):
        raise DomainError("unknown_speaker", "无法确定发言座位。")
    if op == "hvac.set_temperature":
        changes = _climate(state, seat, args["celsius"])
        return changes, deepcopy(changes)
    if seat != "driver":
        raise DomainError("permission_denied", "模拟规则仅允许主驾修改共享空调设置。")

    settings = _public_settings(state, profile)
    if op == "hvac.set_fan":
        level = args["level"]
        if type(level) is not int or not 1 <= level <= 5:
            raise DomainError("invalid_args", "风量为一至五档整数。")
        settings["fan_level"] = level
    elif op == "hvac.set_mode":
        if args["mode"] not in AIR_MODES:
            raise DomainError("invalid_args", "送风方式不在枚举范围内。")
        settings["mode"] = args["mode"]
    else:
        if type(args["enabled"]) is not bool:
            raise DomainError("invalid_args", "enabled 必须为布尔值。")
        if op == "hvac.set_recirculation":
            settings["recirculation"] = args["enabled"]
        else:
            glass = args["glass"]
            if glass not in ("front", "rear"):
                raise DomainError("invalid_args", "请选择前或后风挡。")
            if glass == "rear" and profile == "basic":
                raise DomainError("unsupported", "basic 虚构配置无后风挡除雾。")
            settings["defog"][glass] = args["enabled"]

    changes = {"hvac": settings}
    return changes, deepcopy(changes)
