"""Authoring vocabulary and strict validation for data-only task scripts."""

import json
import re
from pathlib import Path

VERSION = "cabin.task.v1"
EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "tasks"
MAX_BYTES = 65536
WEATHER = {"clear": "晴", "showers": "阵雨"}
OBSERVATIONS = {
    "minute": {"label": "模拟时间（分钟）", "range": [0, 4000]},
    "driven_min": {"label": "累计行驶（分钟）", "range": [0, 2000]},
    "battery_pct": {"label": "剩余电量（%）", "range": [0, 100]},
    "weather": {"label": "当前天气", "choices": WEATHER},
    "guidance": {"label": "导航状态", "choices": {"idle": "未导航", "active": "导航中", "paused": "已暂停"}},
}
EFFECTS = {"weather": {"label": "仪表天气", "choices": WEATHER},
           "feels_warm": {"label": "乘员感到热", "boolean": True},
           "needs_restroom": {"label": "乘员想上厕所", "boolean": True}}
PHASES = {"restroom": "临时找厕所", "charge": "途中补能", "climate": "调节主驾温度",
          "music": "播放音乐", "phone": "联系小林", "info": "询问目的地", "rest_pause": "经停后休息"}
ENDINGS = {"arrived": "抵达已确认的地点", "paused": "在经停处暂停", "deferred": "做完功课后不出发",
           "settled": "驻车需求已处理"}
POLICIES = {
    "outing": {"label": "开放出游", "phases": list(PHASES), "endings": ["arrived", "paused", "deferred"]},
    "interaction": {"label": "并行任务与打断", "phases": [], "endings": ["completed"]},
    "cabin": {"label": "驻车等候", "phases": ["climate", "music", "phone"], "endings": ["settled"]},
}
WRITES = {"trip.start": "直接启动导航", "trip.select_alternative": "提交候选路线",
          "trip.add_stop": "加入经停", "trip.replace_destination": "更换导航终点",
          "trip.cancel": "取消导航", "trip.pause": "暂停导航", "media.set": "更改媒体",
          "hvac.set_temperature": "设置温度", "phone.call": "拨打模拟电话"}
OPERATORS = {"gte": "达到或超过", "lte": "低于或等于", "eq": "等于"}


def object_fields(value, fields, path):
    if not isinstance(value, dict):
        raise ValueError(f"{path} 需要对象")
    missing = set(fields) - value.keys()
    extra = value.keys() - set(fields)
    if missing or extra:
        raise ValueError(f"{path} 字段有误（缺少 {sorted(missing)}，多出 {sorted(extra)}）")


def string(value, path, limit=2000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{path} 需要 1 至 {limit} 个字符")


def identifier(value, path):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value):
        raise ValueError(f"{path} 需要小写字母开头的标识，可含数字、下划线或连字符，最多 64 字符")


def integer(value, low, high, path):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{path} 需要 {low} 至 {high} 的整数")


def choice(value, options, path):
    if not isinstance(value, str) or value not in options:
        raise ValueError(f"{path} 可选值为 {', '.join(options)}")


def selection(items, options, path):
    if not isinstance(items, list) or len(items) > len(options):
        raise ValueError(f"{path} 需要选项列表")
    for item in items:
        choice(item, options, path)
    if len(set(items)) != len(items):
        raise ValueError(f"{path} 有重复选项")


def field_value(value, spec, path):
    if "range" in spec:
        integer(value, *spec["range"], path)
    elif "choices" in spec:
        choice(value, spec["choices"], path)
    elif type(value) is not bool:
        raise ValueError(f"{path} 需要布尔值")


def validate(script):
    fields = ["version", "id", "title", "environment", "passenger", "events",
              "optional_phases", "success", "forbid_commits", "max_turns"]
    has_interaction = isinstance(script, dict) and "interaction" in script
    if has_interaction:
        fields.append("interaction")
    object_fields(script, fields, "剧本")
    choice(script["version"], [VERSION], "version")
    identifier(script["id"], "id")
    string(script["title"], "title", 80)
    integer(script["max_turns"], 1, 200, "max_turns")
    env = script["environment"]
    object_fields(env, ("seed", "weather", "battery_pct"), "environment")
    integer(env["seed"], 0, 2147483647, "environment.seed")
    choice(env["weather"], WEATHER, "environment.weather")
    integer(env["battery_pct"], 0, 100, "environment.battery_pct")

    passenger = script["passenger"]
    object_fields(passenger, ("policy", "goal", "private_constraints"), "passenger")
    choice(passenger["policy"], POLICIES, "passenger.policy")
    if has_interaction != (passenger["policy"] == "interaction"):
        raise ValueError("interaction 与 passenger.policy 的交互策略必须配套")
    if has_interaction:
        if script["events"] or script["forbid_commits"]:
            raise ValueError("交互剧本使用 interaction.intents[].when 和 interaction.forbidden 设置窗口和禁做")
        from .interaction import validate_interaction
        validate_interaction(script["interaction"])
    string(passenger["goal"], "passenger.goal")
    constraints = passenger["private_constraints"]
    if not isinstance(constraints, str) or len(constraints) > 2000:
        raise ValueError("passenger.private_constraints 需要 0 至 2000 字符")
    policy = POLICIES[passenger["policy"]]
    selection(script["optional_phases"], policy["phases"], "optional_phases")
    selection(script["success"], policy["endings"], "success")
    if not script["success"]:
        raise ValueError("success 至少需要一种可接受的结局")
    selection(script["forbid_commits"], WRITES, "forbid_commits")

    events = script["events"]
    if not isinstance(events, list) or len(events) > 16:
        raise ValueError("events 需要列表，每个剧本最多 16 个事件")
    seen = set()
    for i, event in enumerate(events):
        path = f"events[{i}]"
        object_fields(event, ("id", "when", "set"), path)
        identifier(event["id"], path + ".id")
        if event["id"] in seen:
            raise ValueError(f"{path}.id 与其他事件重复")
        seen.add(event["id"])
        when = event["when"]
        object_fields(when, ("field", "op", "value"), path + ".when")
        choice(when["field"], OBSERVATIONS, path + ".when.field")
        spec = OBSERVATIONS[when["field"]]
        choice(when["op"], OPERATORS if "range" in spec else ["eq"], path + ".when.op")
        field_value(when["value"], spec, path + ".when.value")
        effect = event["set"]
        if not isinstance(effect, dict) or len(effect) != 1:
            raise ValueError(f"{path}.set 需要一项可观察变化")
        name, value = next(iter(effect.items()))
        choice(name, EFFECTS, path + ".set")
        field_value(value, EFFECTS[name], path + ".set." + name)
    return script


def parse(raw, limit=MAX_BYTES):
    if len(raw) > limit:
        raise ValueError(f"JSON 超过 {limit} 字节")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"JSON 字段重复：{key}")
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError(f"JSON 数值无效：{value}")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_constant)
    except RecursionError as exc:
        raise ValueError("JSON 嵌套过深") from exc


def read_script(path):
    with path.open("rb") as stream:
        return validate(parse(stream.read(MAX_BYTES + 1)))
