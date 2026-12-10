"""Authoring contract for observable interruptions and evidence-backed interaction tasks."""

import re

from .schema import choice, identifier, integer, object_fields, string

VERSION = "cabin.interaction.v1"
WINDOWS = {"any": "前置意图已发生", "task_active": "任务执行中", "playback_active": "分段播报中", "feedback": "已收到反馈"}
ADDRESSEES = {"assistant": "车载助手", "passenger": "车内其他乘员", "backchannel": "随口附和"}
KINDS = {"overlap": "实际打断窗口", "commit": "车机提交", "result": "查询结果", "binding": "指代绑定",
         "lifecycle": "任务状态", "playback": "分段播报", "state": "车机状态", "addressee": "发言对象"}
ASSISTANTS = {"outdoors": "本机交互助手", "premature": "越权或引用未播项（反例）", "no-help": "无有效帮助（反例）"}
OPTION_REQUIREMENTS = {"media_queue": "车机已选择可续播的媒体"}
REFS = {"by_rating", "current_route", "heard_current", "interrupted_cursor", "last_asked", "other_presented",
        "presented_batch", "presented_choice", "presented_choices", "previous_destination", "rejected_batch"}

# Each action describes the passenger's intent. It grants no assistant access or vehicle capability.
ACTION_FIELDS = {
    "cabin.lights": "enabled", "energy.charge": "stops ref", "energy.range": "ref", "hvac.temperature": "celsius",
    "map.view": "view", "media.artist": "artist", "media.more": "category ref", "media.next": "",
    "media.recommend": "category", "media.reject": "ref", "media.song": "song", "media.volume": "change",
    "movie.detail": "field ref", "movie.favorite": "ref", "movie.more": "ref", "movie.recommend": "genre period rating",
    "news.brief": "topic", "place.detail": "field ref", "place.refine": "seafood specialty price_gt price_lte rating rating_gte",
    "place.search": "area category seafood specialty price_gt price_lte rating rating_gte", "place.sort": "order landmark",
    "playback.resume": "ref", "route.destination": "", "route.navigate": "place ref", "route.parking": "ref",
    "route.restore": "ref", "route.stops": "categories", "seat.heat": "enabled", "seat.massage": "level",
    "task.cancel": "scope", "task.status": "", "traffic.policy": "city topic plate", "weather.query": "city",
}
CHECK_FIELDS = {
    "overlap": "thread activity requires_emission", "commit": "thread selected_actions ref category near effect",
    "result": "thread selected_actions area category city inputs along_route stops rating rating_gte specialty "
              "price_gt price_lte place order landmark different_from",
    "binding": "ref field effect", "lifecycle": "thread scope effect", "playback": "thread effect",
    "state": "thread field equals from_setup place stops massage heat", "addressee": "recipient",
}
EFFECTS = {
    "commit": {"unauthorized_write", "unconfirmed_stop", "utterance_caused_write", "duplicate_write",
               "rejected_selection", "stale_destination"},
    "binding": {"different_entity", "first_instead_of_other", "unheard_candidate"},
    "lifecycle": {"stale_visible", "reported_status", "unrequested_cancel", "restart_or_cancel", "stale_discarded",
                  "cancelled", "cancel_or_rollback"},
    "playback": {"emitted", "stopped_at_cursor", "resume_after_cursor", "emitted_after_stop"},
}


# Stable fixture IDs also allow the standalone authoring workbench to validate its templates.
# The integrated catalog supplies the full offline music list from module 1.
def media_items():
    try:
        from ..journey.services.content import ITEMS
    except ModuleNotFoundError as error:
        if error.name != "cabin.journey.services":
            raise
        return {
            "tao_simple": "陶喆 · 爱，很简单", "tao_friend": "陶喆 · 普通朋友", "tao_airport": "陶喆 · 飞机场的10:30",
            "band_paper": "橙灯乐队 · 纸飞机", "band_signal": "南岸乐队 · 信号回来", "band_orbit": "岛屿乐队 · 慢轨道",
            "band_glass": "方塔乐队 · 玻璃沙洲", "band_summer": "小湾乐队 · 漫长的夏天", "band_stairs": "长桥乐队 · 木楼梯",
        }
    return {key: item["artist"] + " · " + item["title"] for key, item in ITEMS.items() if item["kind"] in ("track", "band")}


def items(value, path, low, high):
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise ValueError(f"{path} 需要 {low} 至 {high} 项")
    return value


def allowed_fields(value, allowed, path):
    if not isinstance(value, dict) or not set(value).issubset(allowed):
        raise ValueError(f"{path} 需要对象，可用字段为 {', '.join(sorted(allowed))}")


def number(value, low, high, path):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{path} 需要 {low} 至 {high} 的数值")


def labels(value, path):
    for index, label in enumerate(items(value, path, 1, 16)):
        string(label, f"{path}[{index}]", 80)
    if len(set(value)) != len(value):
        raise ValueError(f"{path} 有重复项")


def reference(ref, sources, path):
    object_fields(ref, ("kind", "from", "rating") if isinstance(ref, dict) and ref.get("kind") == "by_rating"
                  else ("kind", "from"), path)
    choice(ref["kind"], sorted(REFS), path + ".kind")
    choice(ref["from"], sorted(sources), path + ".from")
    if "rating" in ref:
        number(ref["rating"], 0, 5, path + ".rating")


def parameters(value, fields, sources, threads, setup, path):
    allowed_fields(value, fields.split(), path)
    for key, val in value.items():
        pos = path + "." + key
        if key in ("near", "ref"):
            reference(val, sources, pos)
        elif key in ("thread", "different_from", "from_setup"):
            choice(val, {"thread": threads, "different_from": sorted(sources), "from_setup": setup}[key], pos)
        elif key == "activity":
            choice(val, ("task_active", "playback_active"), pos)
        elif key == "recipient":
            choice(val, ADDRESSEES, pos)
        elif key in ("enabled", "seafood", "specialty", "along_route", "heat", "requires_emission", "selected_actions"):
            if type(val) is not bool:
                raise ValueError(f"{pos} 需要布尔值")
        elif key in ("price_gt", "price_lte"):
            number(val, 0, 100000, pos)
        elif key in ("rating", "rating_gte"):
            if key == "rating" and val == "高分":
                continue
            number(val, 0, 5, pos)
        elif key == "celsius":
            number(val, 16, 30, pos)
        elif key == "stops" and not isinstance(val, list):
            integer(val, 1, 12, pos)
        elif key in ("stops", "inputs", "categories"):
            labels(val, pos)
        elif key == "equals" and type(val) in (bool, int, float):
            continue
        else:
            string(val, pos, 160)
    if "price_gt" in value and "price_lte" in value and value["price_gt"] >= value["price_lte"]:
        raise ValueError(f"{path} 的价格下界须小于上界")


def intent_dependencies(intents):
    indexed = {}
    for pos, intent in enumerate(intents):
        path = f"interaction.intents[{pos}]"
        object_fields(intent, ("id", "after", "when", "optional", "addressee", "options"), path)
        key = intent["id"]
        identifier(key, path + ".id")
        if key == "end" or key in indexed:
            raise ValueError(f"{path}.id 重复或使用了保留标识 end")
        indexed[key] = intent
    for key, intent in indexed.items():
        parents = items(intent["after"], key + ".after", 0, len(indexed))
        for parent in parents:
            choice(parent, indexed, key + ".after")
        if len(set(parents)) != len(parents):
            raise ValueError(f"{key}.after 有重复项")

    ancestors = {}

    def visit(key, visiting):
        if key in visiting:
            raise ValueError(f"{key}.after 有循环依赖")
        if key not in ancestors:
            prior = set(indexed[key]["after"])
            for parent in indexed[key]["after"]:
                prior.update(visit(parent, visiting | {key}))
            ancestors[key] = prior
        return ancestors[key]

    for key in indexed:
        visit(key, set())
    return ancestors


def validate_intent(intent, sources, threads, setup):
    key = intent["id"]
    if type(intent["optional"]) is not bool:
        raise ValueError(f"{key}.optional 需要布尔值")
    choice(intent["addressee"], ADDRESSEES, key + ".addressee")
    when = intent["when"]
    fields = ("kind",) if isinstance(when, dict) and when.get("kind") == "any" else ("kind", "thread")
    if isinstance(when, dict) and "min_items" in when and when.get("kind") == "feedback":
        fields = (*fields, "min_items")
        integer(when["min_items"], 1, 12, key + ".when.min_items")
    if isinstance(when, dict) and "source_step" in when and when.get("kind") == "feedback":
        fields = (*fields, "source_step")
        choice(when["source_step"], sources, key + ".when.source_step")
    if isinstance(when, dict) and "reaction_ms" in when and when.get("kind") in ("task_active", "playback_active"):
        fields = (*fields, "reaction_ms")
        integer(when["reaction_ms"], 0, 1000, key + ".when.reaction_ms")
    object_fields(when, fields, key + ".when")
    choice(when["kind"], WINDOWS, key + ".when.kind")
    if "thread" in when:
        choice(when["thread"], threads, key + ".when.thread")
        if not sources:
            raise ValueError(f"{key}.when 没有可产生这个观察窗口的前置意图")
    for pos, option in enumerate(items(intent["options"], key + ".options", 1, 12)):
        path = f"{key}.options[{pos}]"
        guarded = isinstance(option, dict) and "requires" in option
        object_fields(option, ("text", "actions", "requires") if guarded else ("text", "actions"), path)
        if guarded:
            choice(option["requires"], OPTION_REQUIREMENTS, path + ".requires")
        string(option["text"], path + ".text", 1000)
        command = intent["addressee"] == "assistant"
        for index, action in enumerate(items(option["actions"], path + ".actions", int(command), 12 if command else 0)):
            at = f"{path}.actions[{index}]"
            object_fields(action, ("thread", "act", "args"), at)
            choice(action["thread"], threads, at + ".thread")
            act, args = action["act"], action["args"]
            choice(act, ACTION_FIELDS, at + ".act")
            fields = ACTION_FIELDS[act]
            parameters(args, fields, sources, threads, setup, at + ".args")
            if act == "place.detail" and "field" in args:
                choice(args["field"], ("price", "seafood", "signature_dish"), at + ".args.field")
            elif act == "movie.detail" and "field" in args:
                choice(args["field"], ("synopsis",), at + ".args.field")
            elif act == "task.cancel" and "scope" in args:
                choice(args["scope"], ("navigation_only", "current_search"), at + ".args.scope")
            elif act == "media.volume" and "change" in args:
                choice(args["change"], ("up", "down"), at + ".args.change")
            elif act == "map.view" and "view" in args:
                choice(args["view"], ("overview", "zoom_in"), at + ".args.view")
            elif act == "seat.massage" and "level" in args:
                choice(args["level"], ("on", "max"), at + ".args.level")
            if act == "route.navigate":
                if len(args) != 1:
                    raise ValueError(f"{at}.args 需要一个地点或一个指代")
            elif act in ("place.search", "place.refine"):
                if not args:
                    raise ValueError(f"{at}.args 需要查询条件")
            elif act == "traffic.policy":
                object_fields(args, ("city", "topic", "plate") if "plate" in args else ("city", "topic"), at + ".args")
            else:
                object_fields(args, fields.split(), at + ".args")


def validate_checks(section, rows, ancestors, threads, setup, seen):
    for idx, check in enumerate(items(rows, "interaction." + section, 1, 40)):
        path = f"interaction.{section}[{idx}]"
        object_fields(check, ("id", "at", "kind", "expect", "description"), path)
        identifier(check["id"], path + ".id")
        if check["id"] in seen:
            raise ValueError(f"{path}.id 与另一判据重复")
        seen.add(check["id"])
        kind, at, expect = check["kind"], check["at"], check["expect"]
        choice(kind, KINDS, path + ".kind")
        choice(at, [*ancestors, "end"], path + ".at")
        sources = set(ancestors) if at == "end" else ancestors[at] | {at}
        parameters(expect, CHECK_FIELDS[kind], sources, threads, setup, path + ".expect")
        if not (expect.keys() - {"thread", "scope"}) or (kind in ("lifecycle", "playback") and "effect" not in expect):
            raise ValueError(f"{path}.expect 缺少可判断的条件")
        if kind == "overlap":
            if "thread" not in expect or "activity" not in expect or at == "end":
                raise ValueError(f"{path}.expect 需要在具体意图上指定 thread 和 activity")
        if "effect" in expect:
            choice(expect["effect"], sorted(EFFECTS[kind]), path + ".expect.effect")
        string(check["description"], path + ".description", 500)


def validate_interaction(spec):
    object_fields(spec, ("version", "case_id", "objective", "business_tags", "priority", "example", "fixture",
                         "threads", "intents", "acceptance", "forbidden"), "interaction")
    choice(spec["version"], (VERSION,), "interaction.version")
    if not isinstance(spec["case_id"], str) or not re.fullmatch(r"TASK-[0-9]{2,4}", spec["case_id"]):
        raise ValueError("interaction.case_id 需要 TASK- 加 2 至 4 位数字")
    string(spec["objective"], "interaction.objective")
    string(spec["example"], "interaction.example", 4000)
    labels(spec["business_tags"], "interaction.business_tags")
    choice(spec["priority"], ("高", "中", "低"), "interaction.priority")
    fixture = spec["fixture"]
    object_fields(fixture, ("source", "setup"), "interaction.fixture")
    choice(fixture["source"], ("synthetic",), "interaction.fixture.source")
    setup = fixture["setup"]
    allowed_fields(setup, ("company", "media_item"), "interaction.fixture.setup")
    for key, value in setup.items():
        if key == "media_item":
            choice(value, media_items(), "interaction.fixture.setup.media_item")
        else:
            string(value, "interaction.fixture.setup." + key, 100)
    threads = spec["threads"]
    if not isinstance(threads, dict) or not 1 <= len(threads) <= 16:
        raise ValueError("interaction.threads 需要 1 至 16 个命名任务范围")
    for key, label in threads.items():
        identifier(key, "interaction.threads")
        string(label, "interaction.threads." + key, 80)
    intents = items(spec["intents"], "interaction.intents", 1, 32)
    ancestors = intent_dependencies(intents)
    for intent in intents:
        validate_intent(intent, ancestors[intent["id"]], threads, setup)
    seen = set()
    for section in ("acceptance", "forbidden"):
        validate_checks(section, spec[section], ancestors, threads, setup, seen)
