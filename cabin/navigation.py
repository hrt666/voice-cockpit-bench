"""Offline fixtures and pure navigation decisions for a single stationary simulated car."""

from copy import deepcopy
from math import ceil

from .domain import DomainError


# Coordinates are synthetic metres relative to the parked fixture. Entrances are
# independently routable IDs. The two clinics intentionally have the same name.
# ID -> (name, address, category, x, y, parent)
PLACES = {
    "north_station": ("云桥北站", "北环路80号", "车站", 500, 6000, None),
    "south_station": ("云桥南站", "南环路10号", "车站", 2000, -5000, None),
    "lake_park": ("星湾湖公园", "湖滨路8号", "公园", -2200, 1600, None),
    "tech_plaza": ("流光科技广场", "星辉路60号", "广场", 4100, -1800, None),
    "clinic_east": ("云桥诊所", "临江东路12号", "诊所", 400, 3500, None),
    "clinic_west": ("云桥诊所", "临江西路36号", "诊所", -1900, 200, None),
    "north_station_east_gate": ("云桥北站东入口", "北环路82号", "入口", 720, 6000, "north_station"),
    "north_station_west_gate": ("云桥北站西入口", "北环路78号", "入口", 280, 6000, "north_station"),
    "station_parking": ("云桥北站停车场", "北环路88号", "停车场", 700, 5750, None),
    "willow_charger": ("柳汀充电站", "柳汀路5号", "充电站", 600, 4200, None),
    "garden_charger": ("花园充电站", "花园路2号", "充电站", -900, -600, None),
}

PREFERENCES = ("fastest", "shortest", "avoid_tolls")
# All three plans are synthetic. A horizontal service-road offset and nominal
# speed distinguish alternatives; avoid_tolls uses a local road without a toll.
ROADS = {
    "fastest": (100, 700, True),
    "shortest": (0, 450, False),
    "avoid_tolls": (200, 550, False),
}
MAX_STOPS = 8
LOCATION = {"type": "string", "description": "搜索结果中的固定地点或入口 ID。"}
TEXT = {"type": "string"}
INDEX = {"type": "integer", "minimum": 0, "description": "从 0 开始的途经点序号。"}
PREF = {"type": "string", "enum": list(PREFERENCES)}
STOPS = {"type": "array", "items": LOCATION, "maxItems": MAX_STOPS, "uniqueItems": True}
PLAN = {"destination": LOCATION, "stops": STOPS, "preference": PREF}
ISSUED_ID = {"type": "string", "minLength": 1, "pattern": r"\S"}


def _op(group, action, description, mode="read", params=None, required=()):
    return {"group": group, "action": action, "description": description, "mode": mode,
            "params": params or {}, "required": list(required)}


OPS = {
    "location.current": _op("poi_search", "current_location", "读取本地测试地图中的固定车位原点。"),
    "trip.select_alternative": _op(
        "navigation_control", "select_alternative", "空闲时，按乘员所见那一版的 plan_id 和 option_id 启动具体候选。候选过期须重新展示并确认。", "write",
        {"plan_id": ISSUED_ID, "option_id": ISSUED_ID}, ["plan_id", "option_id"],
    ),
    "poi.search": _op("poi_search", "search", "按名称、地址、类别或 ID 搜索固定地点。", params={"query": TEXT}, required=["query"]),
    "poi.nearby": _op("poi_search", "nearby", "搜索模拟车位周围 3 公里的地点。", params={"query": TEXT}),
    "poi.along_route": _op("poi_search", "along_route", "搜索当前行程沿线 500 米内的地点。", params={"query": TEXT}),
    "poi.details": _op("poi_search", "details", "查看地点的地址及入口编号。", params={"poi_id": LOCATION}, required=["poi_id"]),
    "trip.preview": _op("route_preview", "preview", "只读比较本批可用路线的时间、距离和通行费标记；返回计划、候选编号及展示顺序，当前行程保持不变。", params=PLAN, required=["destination"]),
    "trip.status": _op("navigation_status", "status", "读取当前导航状态、途经点、预计距离和时间。"),
    "trip.start": _op("navigation_control", "start", "按明确目的地和偏好直接开始行程。乘员引用已展示路线时，请调用 select_alternative。", "write", PLAN, ["destination"]),
    "trip.pause": _op("navigation_control", "pause", "暂停当前导航，保留行程。", "write"),
    "trip.resume": _op("navigation_control", "resume", "恢复已暂停导航。", "write"),
    "trip.cancel": _op("navigation_control", "cancel", "取消导航并清空行程。", "write"),
    "trip.replace_destination": _op("trip_change", "replace_destination", "只更换终点，保留途经点及偏好。", "write", {"destination": LOCATION}, ["destination"]),
    "trip.add_stop": _op("trip_change", "add_stop", "按序号插入途经点；默认追加。", "write", {"poi_id": LOCATION, "index": INDEX}, ["poi_id"]),
    "trip.replace_stop": _op("trip_change", "replace_stop", "仅替换指定途经点。", "write", {"index": INDEX, "poi_id": LOCATION}, ["index", "poi_id"]),
    "trip.remove_stop": _op("trip_change", "remove_stop", "仅移除指定途经点。", "write", {"index": INDEX}, ["index"]),
    "trip.reorder_stops": _op("trip_change", "reorder_stops", "用同一组途经点 ID 指定新顺序。", "write", {"stops": STOPS}, ["stops"]),
    "trip.set_preference": _op("trip_change", "set_preference", "改变当前路线偏好。", "write", {"preference": PREF}, ["preference"]),
    "trip.reroute": _op("trip_change", "reroute", "按固定绕行路段重新规划。", "write"),
}


def initial():
    return {"status": "idle", "destination": None, "stops": [], "preference": "fastest",
            "rerouted": False, "distance_m": 0, "eta_min": 0, "tolls": False}


def _place(poi_id, places):
    if not isinstance(poi_id, str) or poi_id not in places:
        raise DomainError("unknown_poi", "地点或入口编号不存在。")
    return places[poi_id]


def _details(poi_id, places):
    name, address, category, _, _, parent = _place(poi_id, places)
    return {"id": poi_id, "name": name, "address": address, "category": category,
            "parent_id": parent, "entrances": [key for key, row in places.items() if row[5] == poi_id]}


def _require_trip(trip):
    if trip["status"] == "idle":
        raise DomainError("no_active_trip", "请先开始导航。")


def _validate_route(trip, places):
    _place(trip["destination"], places)
    if trip["preference"] not in PREFERENCES:
        raise DomainError("invalid_args", "无效路线偏好。")
    stops = trip["stops"]
    if not isinstance(stops, list) or len(stops) > MAX_STOPS:
        raise DomainError("invalid_args", "途经点必须是最多八个地点的列表。")
    for poi_id in stops:
        _place(poi_id, places)
    if len(set(stops)) != len(stops) or trip["destination"] in stops:
        raise DomainError("duplicate_place", "途经点不能重复或与终点相同。")


def _path(trip, places, origin=(0, 0)):
    """Generate an orthogonal polyline through the ordered stops and destination."""
    offset = ROADS[trip["preference"]][0] + (400 if trip["rerouted"] else 0)
    points = [origin]
    for idx, poi_id in enumerate([*trip["stops"], trip["destination"]]):
        x, y = _place(poi_id, places)[3:5]
        start_x, start_y = points[-1]
        side = 1 if x >= start_x else -1
        lane = x + side * (offset if idx == 0 else 0)
        points.extend([(lane, start_y), (lane, y), (x, y)])
    return points


def _distance(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _estimate(trip, places):
    _validate_route(trip, places)
    points = _path(trip, places)
    metres = sum(_distance(a, b) for a, b in zip(points, points[1:]))
    _, speed, tolls = ROADS[trip["preference"]]
    trip.update(distance_m=metres, eta_min=ceil(metres / speed), tolls=tolls)
    return trip


def _plan(args, places=PLACES):
    return _estimate({**initial(), "status": "active", "destination": args["destination"],
                      "stops": deepcopy(args.get("stops", [])), "preference": args.get("preference", "fastest")}, places)


def _distance_to_path(x, y, path):
    # Each segment is horizontal or vertical, so distance to its bounding box
    # equals Manhattan distance to the closest point on the segment.
    return min(
        max(min(ax, bx) - x, 0, x - max(ax, bx)) + max(min(ay, by) - y, 0, y - max(ay, by))
        for (ax, ay), (bx, by) in zip(path, path[1:])
    )


def _search(op, args, trip, places, progress=None):
    query = args.get("query", "")
    if not isinstance(query, str):
        raise DomainError("invalid_args", "查询词必须是文本。")
    term = query.strip().casefold()
    origin = (progress["position_m"], 0) if progress else (0, 0)
    path = None
    if op == "poi.along_route":
        _require_trip(trip)
        if progress:
            trip = {**trip, "stops": [s for s in trip["stops"] if s not in progress["visited"]]}
        path = _path(trip, places, origin)
    matches = []
    for key, (name, address, category, x, y, _) in places.items():
        if not any(term in s.casefold() for s in (key, name, address, category)):
            continue
        distance = _distance_to_path(x, y, path) if path else _distance(origin, (x, y))
        if (path and distance > 500) or (op == "poi.nearby" and distance > 3000):
            continue
        matches.append({**_details(key, places), "distance_m": distance})
    matches.sort(key=lambda item: (item["distance_m"], item["id"]))
    reference = "route" if path else "vehicle"
    return {"matches": matches, "distance_from": reference}


def _index(args, count, inserting=False):
    index = args.get("index", count)
    limit = count if inserting else count - 1
    if type(index) is not int or not 0 <= index <= limit:
        raise DomainError("invalid_index", "途经点序号超出当前行程。")
    return index


def _edit(op, args, current, places):
    trip = deepcopy(current)
    stops = trip["stops"]
    if op == "trip.replace_destination":
        trip["destination"] = args["destination"]
    elif op == "trip.add_stop":
        stops.insert(_index(args, len(stops), True), args["poi_id"])
    elif op == "trip.replace_stop":
        stops[_index(args, len(stops))] = args["poi_id"]
    elif op == "trip.remove_stop":
        stops.pop(_index(args, len(stops)))
    elif op == "trip.reorder_stops":
        order = args["stops"]
        if not isinstance(order, list) or not all(isinstance(s, str) for s in order):
            raise DomainError("invalid_args", "请传完整途经点 ID 列表。")
        if sorted(order) != sorted(stops):
            raise DomainError("invalid_order", "新顺序须恰好包含所有原途经点。")
        trip["stops"] = list(order)
    elif op == "trip.set_preference":
        trip["preference"] = args["preference"]
    elif op == "trip.reroute":
        trip["rerouted"] = True
    return _estimate(trip, places)


def legacy_sync(changes, state):
    """Mirror a legacy nav.start/cancel or manual route action into the trip model."""
    if "navigation" not in changes or "trip" in changes:
        return {}
    destination = changes["navigation"]["destination"]
    trip = _plan({"destination": destination}) if destination is not None else initial()
    return {"trip": trip}


def resolve(op, args, state, seat, profile):
    """Calculate one proposal. Only the engine owns commits and receipt delivery."""
    if op not in OPS:
        raise DomainError("unknown_tool", "该导航操作不存在。")
    spec = OPS[op]
    if not isinstance(args, dict) or set(args) - set(spec["params"]) or set(spec["required"]) - set(args):
        raise DomainError("invalid_args", "导航参数缺少必填字段或包含额外字段。")
    progress = state.get("journey_progress")
    if op == "location.current":
        if progress:
            return {}, {"label": "模拟走廊当前位置", "x_m": progress["position_m"], "y_m": 0, "source": "fixture"}
        return {}, {"label": "云桥模拟起点", "x_m": 0, "y_m": 0, "source": "fixture"}
    if op == "trip.select_alternative":
        if any(not isinstance(value, str) or not value.strip() for value in args.values()):
            raise DomainError("invalid_args", "计划和候选编号均须为非空字符串。")
        raise DomainError("unknown_plan", "请先通过本次会话的预览签发计划和候选编号。")
    current = state["trip"]
    if op == "trip.status":
        return {}, deepcopy(current)
    if profile == "basic" and op not in ("trip.pause", "trip.resume", "trip.cancel"):
        raise DomainError("offline", "基础配置模拟地图服务离线。")
    places = PLACES
    if profile == "journey":
        from .journey.places import LEGACY_PLACES, PLACES as journey_places
        places = journey_places if progress else LEGACY_PLACES
    if op == "poi.details":
        result = _details(args["poi_id"], places)
        if profile == "journey":
            from .journey.fixtures import GUIDE
            result.update(GUIDE.get(args["poi_id"], {}))
            if progress:
                from .journey.places import DINING
                result.update(deepcopy(DINING.get(args["poi_id"], {})))
        return {}, result
    if op.startswith("poi."):
        return {}, _search(op, args, current, places, progress)
    if op == "trip.preview":
        selected = {**_plan(args, places), "status": "preview"}
        options = [_estimate({**deepcopy(selected), "preference": pref}, places) for pref in PREFERENCES]
        return {}, {"selected": selected, "alternatives": options}
    if op == "trip.start":
        if current["status"] != "idle":
            raise DomainError("trip_exists", "已有行程；修改终点请使用更换终点操作。")
        trip = _plan(args, places)
    else:
        _require_trip(current)
        if op == "trip.cancel":
            trip = initial()
        elif op in ("trip.pause", "trip.resume"):
            previous, target = ("active", "paused") if op == "trip.pause" else ("paused", "active")
            if current["status"] != previous:
                raise DomainError("invalid_trip_state", "当前导航状态不允许该操作。")
            trip = {**deepcopy(current), "status": target}
        else:
            trip = _edit(op, args, current, places)
    changes = {"trip": trip, "navigation": {"destination": trip["destination"]}}
    return changes, deepcopy(trip)
