"""One operation registry, two MCP views, and the simulated domain gateway."""

from copy import deepcopy

from . import hvac, navigation, windows
from .domain import DomainError, TOOLS, resolve_tool
from .journey import services as journey_services

REQUEST_ID = {
    "type": "string", "minLength": 1, "maxLength": 128, "pattern": r"\S",
    "description": "本次业务操作的唯一编号。重试使用原编号，重新查询使用新编号。",
}


def _legacy(name, group, action, mode):
    tool = TOOLS[name]
    schema = tool["inputSchema"]
    return {
        "group": group, "action": action, "mode": mode, "description": tool["description"],
        "params": schema["properties"], "required": schema["required"],
    }


OPERATIONS = {
    "vehicle.observe": _legacy("vehicle.observe", "vehicle_status", "observe", "read"),
    "media.set": _legacy("media.set", "media_control", "set", "write"),
    **windows.OPS, **navigation.OPS, **hvac.OPS,
}
# Handlers also perform semantic checks which static schemas cannot express.
SERVICES = {
    **dict.fromkeys(windows.OPS, windows.resolve),
    **dict.fromkeys(navigation.OPS, navigation.resolve),
    **dict.fromkeys(hvac.OPS, hvac.resolve),
}
BY_GROUP = {}
for operation_id, spec in OPERATIONS.items():
    BY_GROUP.setdefault(spec["group"], {})[spec["action"]] = operation_id


def initial_extensions(profile, service_pack=None):
    state = {"windows": windows.initial(), "trip": navigation.initial(), "hvac": hvac.initial(profile)}
    if profile == "journey":
        state["phone"] = {"last_contact": None, "calls": 0}
        if service_pack == journey_services.PACK:
            state.update(journey_services.initial())
    return state


def normalize_arguments(operation_id, args, service_pack=None):
    """JSON Schema integers include 25.0. Normalize before idempotency comparison."""
    if not isinstance(args, dict):
        return args
    if service_pack == journey_services.PACK and operation_id in journey_services.OPS:
        params = journey_services.OPS[operation_id]["parameters"]
    elif operation_id in OPERATIONS:
        params = OPERATIONS[operation_id]["params"]
    else:
        return args
    result = args.copy()
    for name, value in args.items():
        if params.get(name, {}).get("type") == "integer" and type(value) is float and value.is_integer():
            result[name] = int(value)
    return result


def is_query(operation_id, service_pack):
    if service_pack == journey_services.PACK and operation_id in journey_services.OPS:
        return journey_services.OPS[operation_id]["mode"] == "read"
    return operation_id in SERVICES and OPERATIONS[operation_id]["mode"] == "read"


def resolve(operation_id, args, state, seat, profile, *, plans=None):
    if "journey_progress" in state and operation_id in journey_services.OPS:
        return journey_services.resolve(operation_id, args, state, seat)
    if profile == "journey" and operation_id == "phone.call":
        from .journey.fixtures import place_simulated_call
        return place_simulated_call(args, state)
    if operation_id not in SERVICES:
        if profile == "basic" and operation_id in ("nav.search", "nav.start"):
            raise DomainError("offline", "基础配置模拟地图服务离线。")
        return resolve_tool(operation_id, args, state, seat)
    spec = OPERATIONS[operation_id]
    if not isinstance(args, dict) or args.keys() - spec["params"].keys() or set(spec["required"]) - args.keys():
        raise DomainError("invalid_args", "该动作有未声明或缺失的参数。")
    if operation_id == "trip.select_alternative" and plans is not None:
        return plans.choose(args, state["trip"], profile)
    return SERVICES[operation_id](operation_id, args, state, seat, profile)


def _object(properties, required):
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


def _branch(operation_id, grouped):
    spec = OPERATIONS[operation_id]
    props = {"request_id": deepcopy(REQUEST_ID), **deepcopy(spec["params"])}
    required = ["request_id", *spec["required"]]
    if grouped:
        props["action"] = {"type": "string", "const": spec["action"]}
        required.append("action")
    schema = _object(props, required)
    if operation_id == "media.set":
        schema["anyOf"] = [{"required": ["volume"]}, {"required": ["playing"]}]
    return schema


def _group_schema(ids):
    # Expose a discoverable root properties map for clients. Each oneOf branch
    # is a closed object so fields legal under one action cannot leak to another.
    if len(ids) == 1:
        return _branch(ids[0], True)
    properties = {"request_id": deepcopy(REQUEST_ID),
                  "action": {"type": "string", "enum": [OPERATIONS[i]["action"] for i in ids]}}
    for op in ids:
        for key, schema in OPERATIONS[op]["params"].items():
            if key not in properties:
                properties[key] = deepcopy(schema)
            elif properties[key] != schema:
                properties[key] = {}  # Branches retain their precise type/constraint.
    result = _object(properties, ["request_id", "action"])
    result["oneOf"] = [_branch(op, True) for op in ids]
    return result


def export_tools(view="grouped"):
    """Generate MCP Tool objects; only implemented operations may be advertised."""
    if view not in ("grouped", "flat"):
        raise ValueError("view 必须为 grouped 或 flat")
    groups = ({name: list(actions.values()) for name, actions in BY_GROUP.items()}
              if view == "grouped" else {op: [op] for op in OPERATIONS})
    tools = []
    for name, ids in groups.items():
        read_only = all(OPERATIONS[op]["mode"] == "read" for op in ids)
        description = " ".join(
            f"{OPERATIONS[op]['action']}：{OPERATIONS[op]['description']}" if view == "grouped"
            else OPERATIONS[op]["description"] for op in ids
        )
        tools.append({
            "name": name, "description": description,
            "inputSchema": _group_schema(ids) if view == "grouped" else _branch(ids[0], False),
            "annotations": {"readOnlyHint": read_only, "destructiveHint": not read_only,
                            "openWorldHint": False},
            "_meta": {"cabin-sim.local/operations": ids},
        })
    return tools


def wire_call(op, params, request_id, view):
    """Encode one canonical scenario action for either MCP view."""
    spec = OPERATIONS[op]
    if view == "grouped":
        return spec["group"], {**params, "action": spec["action"], "request_id": request_id}
    if view == "flat":
        return op, {**params, "request_id": request_id}
    raise ValueError("view 必须为 grouped 或 flat")


def dispatch(engine, view, tool_name, arguments):
    """Resolve model-visible names before entering the single idempotency ledger."""
    if not isinstance(arguments, dict):
        raise ValueError("arguments 必须是对象")
    args = dict(arguments)
    rid = args.pop("request_id", None)
    if not isinstance(rid, str) or not rid.strip() or len(rid) > 128:
        raise ValueError("request_id 需要 1 到 128 个字符")
    if view == "grouped" and tool_name in BY_GROUP:
        action = args.pop("action", None)
        if not isinstance(action, str) or action not in BY_GROUP[tool_name]:
            # Keep the invalid envelope in the audit trail without interpreting it.
            return engine.call(rid, tool_name, {"action": action, **args})
        op = BY_GROUP[tool_name][action]
    elif view == "flat" and tool_name in OPERATIONS:
        op = tool_name
    else:
        raise ValueError("工具不在当前视图中")
    return engine.call(rid, op, args)

