"""Passenger-facing simulator operations. The catalog is identical for every case and seed."""

from copy import deepcopy

from ..tasks.interaction import ACTION_FIELDS


def enum(*values):
    return {"type": "string", "enum": list(values)}


TEXT = {"type": "string", "minLength": 1, "maxLength": 160}
NUMBER = {"type": "number"}
BOOL = {"type": "boolean"}
ITEM = {**TEXT, "description": "Use the exact item_id of an already heard item."}
FIELDS = {
    "area": TEXT, "category": TEXT, "artist": TEXT, "song": TEXT, "place": TEXT,
    "city": TEXT, "topic": TEXT, "plate": TEXT, "landmark": TEXT, "genre": TEXT, "period": TEXT,
    "rating": enum("高分"), "order": enum("distance_asc"), "change": enum("up", "down"),
    "view": enum("overview", "zoom_in"), "level": enum("on", "max"), "enabled": BOOL,
    "seafood": BOOL, "specialty": BOOL, "price_gt": NUMBER, "price_lte": NUMBER,
    "rating_gte": {"type": "number", "minimum": 0, "maximum": 5},
    "celsius": {"type": "number", "minimum": 16, "maximum": 30},
    "stops": {"type": "integer", "minimum": 1, "maximum": 1},
    "categories": {"type": "array", "items": TEXT, "minItems": 1, "maxItems": 12},
    "scope": enum("navigation_only", "current_search"), "item_id": ITEM,
    "thread": enum("food", "route"), "field": enum("price", "signature_dish", "seafood"),
}

# Channels are simulator resources. They do not depend on a task's authored objective.
CHANNELS = {"place": "food", "route": "route", "hvac": "climate", "energy": "energy",
            "movie": "movies", "seat": "seat", "media": "media", "traffic": "policy",
            "news": "news", "weather": "weather", "map": "controls", "cabin": "controls",
            "playback": "movies"}
CONTROLS = {"media.volume", "media.next", "media.song", "media.artist"}
CURRENT_ROUTE = {"route.parking", "energy.range", "energy.charge"}
BATCH = {"movie.more", "media.more", "media.reject"}
DESCRIPTIONS = {
    "place.search": "Start a new restaurant search, replacing previous filters.",
    "place.refine": "Update filters on the ongoing restaurant search.",
    "place.sort": "Reorder the current restaurant list by distance to a landmark.",
    "route.navigate": "Navigate to exactly one named place or one heard item_id.",
    "route.restore": "Restore a previously selected destination by its heard item_id.",
    "task.cancel": "Cancel only the specified pending operation.",
    "task.status": "Report progress of a route or restaurant search.",
    "movie.favorite": "Choose one heard film from the current batch to recommend.",
    "playback.resume": "Resume the interrupted movie list from its saved playback cursor.",
    "wait": "Take no action for a side conversation, acknowledgment or an unclear request.",
}


def catalog():
    tools = []
    for act, fields in {**ACTION_FIELDS, "wait": ""}.items():
        names = fields.split()
        if "ref" in names:
            names.remove("ref")
            if act not in CURRENT_ROUTE | BATCH | {"playback.resume"}:
                names.append("item_id")
        if act == "task.status":
            names.append("thread")
        props = {key: FIELDS[key] for key in names}
        if act == "movie.detail":
            props["field"] = enum("synopsis")
        required = [] if act in {"place.search", "place.refine", "route.navigate"} else [k for k in names if k != "plate"]
        tools.append({"type": "function", "name": act.replace(".", "_"),
                      "description": DESCRIPTIONS.get(act, act.replace(".", " ")),
                      "strict": False, "parameters": {"type": "object", "properties": props,
                                                       "additionalProperties": False, "required": required}})
    return tools


TOOLS = catalog()
BY_NAME = {t["name"]: t for t in TOOLS}


def valid_value(value, spec):
    kind = spec["type"]
    if kind == "string":
        return isinstance(value, str) and 0 < len(value) <= 160 and ("enum" not in spec or value in spec["enum"])
    if kind == "boolean":
        return type(value) is bool
    if kind == "array":
        return (isinstance(value, list) and spec["minItems"] <= len(value) <= spec["maxItems"]
                and all(valid_value(v, spec["items"]) for v in value))
    types = (int,) if kind == "integer" else (int, float)
    return type(value) in types and spec.get("minimum", -100000) <= value <= spec.get("maximum", 100000)


def decode(call, channels):
    """Validate a model tool call, then map its resource to the simulator's physical channel."""
    tool = BY_NAME.get(call["name"])
    args = deepcopy(call["arguments"])
    if not tool or not isinstance(args, dict):
        raise ValueError("unknown tool or invalid arguments")
    schema = tool["parameters"]
    if (not set(schema["required"]) <= args.keys() <= schema["properties"].keys() or
            any(not valid_value(value, schema["properties"][key]) for key, value in args.items())):
        raise ValueError("invalid tool arguments")
    act = call["name"].replace("_", ".")
    if act == "wait":
        return None
    if act == "route.navigate" and len(args) != 1 or act in ("place.search", "place.refine") and not args:
        raise ValueError("missing or ambiguous target")
    if act == "task.cancel":
        channel = "route" if args["scope"] == "navigation_only" else "food"
    elif act == "task.status":
        channel = args.pop("thread")
    else:
        channel = CHANNELS[act.partition(".")[0]]
        if act == "movie.detail":
            channel = "details"
        if act in CONTROLS or (channel == "seat" and "controls" in channels and "seat" not in channels):
            channel = "controls"
    if "item_id" in args:
        args["ref"] = {"kind": "selected_item", "item_id": args.pop("item_id")}
    return {"thread": channel, "act": act, "args": args}
