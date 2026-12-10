"""Four independent virtual windows. Positions express percent open, 0 through 100."""

from copy import deepcopy


WINDOW_IDS = ("front_left", "front_right", "rear_left", "rear_right")
SCOPES = {
    **{name: (name,) for name in WINDOW_IDS},
    "front": ("front_left", "front_right"),
    "rear": ("rear_left", "rear_right"),
    "left": ("front_left", "rear_left"),
    "right": ("front_right", "rear_right"),
    "all": WINDOW_IDS,
}
TARGETS = {
    "type": "array",
    "items": {"type": "string", "enum": list(SCOPES)},
    "minItems": 1,
    "maxItems": 4,
    "description": "单窗或成组选择。可组合互不重叠的目标，结果按左前、右前、左后、右后排列。",
}
PERCENT = {"type": "integer", "minimum": 0, "maximum": 100, "description": "目标开度百分比，0 表示全关，100 表示全开。"}
FIXED_POSITION = {"open": 100, "close": 0, "vent": 10}


def _spec(action, description):
    params = {"targets": TARGETS}
    if action == "set_position":
        params["percent"] = PERCENT
    return {
        "group": "window_control",
        "action": action,
        "description": description,
        "mode": "read" if action == "get" else "write",
        "params": deepcopy(params),
        "required": list(params),
    }


OPS = {
    "window.get": _spec("get", "查询指定侧窗的实际开度 actual 和目标开度 target，0 为全关、100 为全开。"),
    "window.open": _spec("open", "把选定侧窗目标设为 100%；获准的窗分别生效。"),
    "window.close": _spec("close", "把选定侧窗目标设为 0%；获准的窗分别生效。"),
    "window.set_position": _spec("set_position", "将指定车窗调到给定百分比。"),
    "window.vent": _spec("vent", "将支持通风的车窗调到虚拟通风开度 10%。"),
}


def initial():
    return {window: {"actual": 0, "target": 0} for window in WINDOW_IDS}


def _refusal(window, action, profile, seat, motion, current, requested):
    if profile == "basic" and window in SCOPES["rear"]:
        return "unsupported_window"
    if action == "get":
        return None
    if action == "vent" and profile == "basic":
        return "unsupported_vent"
    if seat not in ("driver", "passenger"):
        return "unknown_speaker"
    if seat == "passenger" and window != "front_right":
        return "seat_restriction"
    if motion == "driving" and requested > 20 and requested > current:
        return "driving_restriction"
    return None


def resolve(op, args, state, seat, profile):
    """Return detached proposed changes and per-window outcomes. Nothing commits here."""
    from .domain import DomainError

    if profile not in ("standard", "basic"):
        raise DomainError("unknown_profile", "未识别的模拟配置。")
    if op not in OPS:
        raise DomainError("unknown_tool", "没有这个车窗操作。")
    spec = OPS[op]
    if not isinstance(args, dict) or set(args) != set(spec["required"]):
        raise DomainError("invalid_args", "请仅提供此车窗操作要求的参数。")
    selectors = args["targets"]
    if not isinstance(selectors, list) or not 1 <= len(selectors) <= 4:
        raise DomainError("invalid_args", "targets 需要一至四个互不重叠的目标。")
    selected = set()
    for selector in selectors:
        if not isinstance(selector, str) or selector not in SCOPES:
            raise DomainError("invalid_args", "车窗选择项无效。")
        windows = SCOPES[selector]
        if selected.intersection(windows):
            raise DomainError("selector_conflict", "所选范围重复指定了同一扇窗。")
        selected.update(windows)

    action = spec["action"]
    requested = FIXED_POSITION.get(action)
    if action == "set_position":
        requested = args["percent"]
        if type(requested) is not int or not 0 <= requested <= 100:
            raise DomainError("invalid_args", "开度必须为 0 到 100 的整数。")

    updated = deepcopy(state["windows"])
    items = []
    failures = 0
    for window in WINDOW_IDS:
        if window not in selected:
            continue
        position = updated[window]
        reason = _refusal(window, action, profile, seat, state["motion"], position["actual"], requested)
        if reason:
            failures += 1
            status = "rejected"
        elif action == "get":
            status = "observed"
        else:
            # Virtual actuator settles in this commit. No motor timing is inferred.
            position["target"] = requested
            position["actual"] = requested
            status = "applied"
        items.append({
            "window": window, "status": status, "reason": reason,
            "actual": position["actual"], "target": position["target"],
        })
    outcome = "ok"
    if failures:
        outcome = "rejected" if failures == len(items) else "partial"
    changes = {"windows": updated} if action != "get" and outcome != "rejected" else {}
    return changes, {"outcome": outcome, "items": items}
