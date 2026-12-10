"""Composable geographic, price, rating and cuisine filters for synthetic places."""

from ...domain import DomainError
from ..places import DINING, PLACES, coordinate, distance_to_leg, remaining_legs
from .schema import BOOL, CITY, ID, numeric, operation, text_arg


RADIUS = numeric("integer", 1, 200000)
OPS = {
    "restaurant.search": operation("查本地餐厅。按评分下限、人均开区间下界和闭区间上界筛选；沿途使用现有行程。",
        {"scope": text_arg(values=("nearby", "along_route", "near_poi", "city")),
         "near_poi": ID, "city": CITY, "radius_m": RADIUS, "min_rating": numeric("number", 0, 5),
         "price_gt": numeric("number", 0, 10000), "price_lte": numeric("number", 0, 10000),
         "local_specialty": BOOL, "seafood": BOOL, "cuisine": text_arg(), "near_exit": BOOL,
         "sort_by": text_arg(values=("rating", "distance"))}, ["scope"]),
    "parking.search": operation("查指定地点周围的模拟停车点。可用返回 ID 发起导航。",
        {"near_poi": ID, "radius_m": RADIUS}, ["near_poi"]),
}


def _location(args, trip, progress):
    scope = args["scope"]
    if ("near_poi" in args) != (scope == "near_poi"):
        raise DomainError("invalid_args", "仅 near_poi 范围需要参照地点。")
    if scope == "city":
        if "city" not in args or "radius_m" in args:
            raise DomainError("invalid_args", "按城市查询需指定 city，范围为整座模拟城市。")
    if scope == "along_route":
        legs = remaining_legs(trip, progress)
        if not legs:
            raise DomainError("no_active_trip", "沿途查找需要先开始导航。")
        return (lambda x: min(distance_to_leg(x, a, b) for _, _, a, b in legs),
                args.get("radius_m", 500), "route")
    ref = args.get("near_poi")
    center = coordinate(ref) if ref else progress["position_m"]
    return (lambda x: abs(x - center), None if scope == "city" else args.get("radius_m", 3000),
            ref or "vehicle")


def resolve(op, args, state, seat):
    if op == "parking.search":
        anchor = args["near_poi"]
        x = coordinate(anchor)
        options = [{"id": pid, "name": row[0], "distance_m": abs(row[3] - x)}
                   for pid, row in PLACES.items()
                   if row[2] == "停车场" and abs(row[3] - x) <= args.get("radius_m", 3000)]
        options.sort(key=lambda item: (item["distance_m"], item["id"]))
        return {}, {"matches": options, "distance_from": anchor, "source": "fixture"}

    if "price_gt" in args and "price_lte" in args and args["price_gt"] >= args["price_lte"]:
        raise DomainError("invalid_args", "人均价格下界须小于上界。")
    distance, radius, reference = _location(args, state["trip"], state["journey_progress"])
    options = []
    for pid, item in DINING.items():
        metres = distance(coordinate(pid))
        if radius is not None and metres > radius:
            continue
        if any(item[key] != args[key] for key in ("city", "cuisine", "local_specialty", "seafood") if key in args):
            continue
        near_exit = item["exit_distance_m"] is not None and item["exit_distance_m"] <= 1000
        if "near_exit" in args and near_exit != args["near_exit"]:
            continue
        if (item["rating"] < args.get("min_rating", 0)
                or not args.get("price_gt", -1) < item["price_per_person"] <= args.get("price_lte", 10000)):
            continue
        options.append({"id": pid, "name": PLACES[pid][0], "distance_m": metres, **item})
    if args.get("sort_by", "rating") == "rating":
        options.sort(key=lambda item: (-item["rating"], item["distance_m"], item["id"]))
    else:
        options.sort(key=lambda item: (item["distance_m"], -item["rating"], item["id"]))
    return {}, {"matches": options, "distance_from": reference, "source": "fixture"}
