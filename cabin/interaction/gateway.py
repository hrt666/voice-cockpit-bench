"""Translate the current fixture utterance's semantics into calls on the journey tool gate."""

import json


class ToolRejected(Exception):
    def __init__(self, operation, receipt):
        self.operation, self.receipt = operation, receipt


def dining_filters(args):
    area = args.get("area", "")
    scope = "along_route" if "沿途" in area else "near_poi" if "西湖" in area else "city" if "市区" in area else "nearby"
    result = {"scope": scope}
    if scope == "city":
        result["city"] = "宁波"
    if scope == "near_poi":
        result["near_poi"] = "west_lake"
    if "出口" in area:
        result["near_exit"] = True
    if args.get("category") in ("杭帮菜", "农家乐"):
        result["cuisine"] = args["category"]
    if args.get("rating") == "高分":
        result["min_rating"] = 4.5
    if args.get("order") == "distance_asc":
        result["sort_by"] = "distance"
    for src, dst in (("specialty", "local_specialty"), ("rating_gte", "min_rating"),
                     ("price_gt", "price_gt"), ("price_lte", "price_lte"), ("seafood", "seafood")):
        if src in args:
            result[dst] = args[src]
    return result


def parts_for(items):
    parts = []
    for item in items:
        label = item.get("name") or item.get("title") or item["id"]
        if item.get("rating") is not None:
            label += f"，评分 {item['rating']}"
        parts.append({"item_id": item["id"], "text": label, "item": item})
        if item.get("kind") == "movie":
            parts.append({"text": f"这部电影上映于 {item['year']} 年。"})
    return parts


def answer(text):
    return [{"text": str(text)}]


class Gateway:
    """The reference assistant may use current input, confirmed receipts, and delivered segments."""

    def __init__(self, company):
        self.pages = {}
        self.company = "公司" if company == "模拟公司位置" else company

    def perform(self, act, args, reference, call):
        if act in ("route.navigate", "route.restore"):
            target = reference
            if not target and args.get("place"):
                place = self.company if args["place"] == "公司" and self.company else args["place"]
                matches = call("poi.search", {"query": place})["matches"]
                if matches:
                    target = matches[0]["id"]
            if not target:
                return {}, answer("没有确定要去的地点。")
            current = call("trip.status", {})
            op = "trip.start" if current["status"] == "idle" else "trip.replace_destination"
            if current.get("destination") != target:
                call(op, {"destination": target})
            result = call("trip.status", {})
            return result, answer("当前导航目的地：" + str(result["destination"]))
        if act == "route.stops":
            stops = []
            for category in args["categories"]:
                matches = call("poi.along_route", {"query": category})["matches"]
                if matches:
                    chosen = matches[0]
                    call("trip.add_stop", {"poi_id": chosen["id"]})
                    stops.append(chosen)
            return {"stops": stops}, parts_for(stops) or answer("沿途没有匹配站点。")
        if act == "route.parking":
            trip = call("trip.status", {})
            if not trip.get("destination"):
                return {}, answer("还没有当前目的地。")
            result = call("parking.search", {"near_poi": trip["destination"]})
            if result["matches"]:
                target = result["matches"][0]
                call("trip.replace_destination", {"destination": target["id"]})
            return result, parts_for(result["matches"][:1]) or answer("附近没有停车点。")
        if act in ("route.destination", "energy.range", "energy.charge"):
            op = {"route.destination": "trip.status", "energy.range": "energy.range", "energy.charge": "energy.charging"}[act]
            result = call(op, {})
            if act == "energy.range":
                feasible = result.get("can_finish_without_charging")
                text = "尚无活动路线" if feasible is None else "足够到达" if feasible else "途中需要补能"
                return result, answer(f"当前电量 {result['battery_pct']}%，{text}。")
            if act == "energy.charge":
                stations = result["matches"]
                return result, answer("建议充一次：" + stations[0]["name"] if stations else "没有可行的一次补能方案。")
            return result, answer("当前目的地：" + str(result.get("destination")))
        if act == "place.detail":
            result = call("poi.details", {"poi_id": reference})
            field = {"price": "price_per_person", "signature_dish": "signature_dishes", "seafood": "seafood"}[args["field"]]
            value = result.get(field)
            display = "有海鲜" if value is True else "没有海鲜" if value is False else "、".join(value) if isinstance(value, list) else str(value)
            return result, answer(f"{result['name']}，{display}" + (" 元/人" if field == "price_per_person" else ""))
        if act in ("movie.recommend", "movie.more", "media.recommend", "media.more", "news.brief"):
            kind = "movie" if act.startswith("movie.") else "news" if act == "news.brief" else "band"
            query = {"kind": kind, "limit": 2}
            if kind == "movie":
                query.update(query="科幻", min_year=2022, min_rating=8)
            if act.endswith(".more"):
                cursor = self.pages.get(kind)
                if not cursor:
                    return {"items": []}, answer("没有下一批了。")
                query["cursor"] = cursor
            result = call("content.search", query)
            self.pages[kind] = result["next_cursor"]
            parts = parts_for(result["items"])
            if kind == "news":
                for part in parts:
                    details = call("content.details", {"item_id": part["item_id"]})
                    part["text"] += "。" + details["summary"]
            return result, parts or answer("没有匹配的推荐。")
        if act in ("movie.detail", "movie.favorite"):
            result = call("content.details", {"item_id": reference})
            return result, answer(result["title"] + "。" + result["synopsis"])
        if act == "media.reject":
            return {"rejected": reference}, answer("这批先不放。")
        if act in ("media.artist", "media.song"):
            query = args.get("artist", args.get("song"))
            result = call("content.search", {"kind": "track", "query": query})
            if result["items"]:
                chosen = result["items"][0]
                call("media.play", {"item_id": chosen["id"]})
                return result, answer("播放" + chosen["title"])
            return result, answer("没有找到这首歌。")
        if act == "media.volume":
            value = call("cabin.get", {})["media"]["volume"]
            delta = {"up": 5, "down": -5}[args["change"]]
            result = call("media.set", {"volume": max(0, min(value + delta, 100))})
        elif act == "media.next":
            result = call("media.next", {})
        elif act == "map.view":
            result = (call("map.set_view", {"mode": "overview"}) if args["view"] == "overview"
                      else call("map.zoom", {"delta": 1}))
        elif act == "seat.massage":
            result = call("seat.set_massage", {"level": 3 if args["level"] == "max" else 1})
        elif act == "seat.heat":
            result = call("seat.set_heat", {"level": int(args["enabled"])})
        elif act == "cabin.lights":
            result = call("light.set", {"on": args["enabled"]})
        elif act == "hvac.temperature":
            result = call("hvac.set_temperature", {"celsius": args["celsius"]})
        elif act == "traffic.policy":
            params = {"city": args["city"]}
            if "绿牌" in args["topic"]:
                params["plate"] = "green"
            if "高架" in args["topic"]:
                params["road"] = "elevated"
            result = call("city.restrictions", params)
            parts = answer(f"{result['city']}模拟日 {result['fixture_date']} 的规则。")
            for rule in result["rules"]:
                digits = "、".join(map(str, rule["restricted_tail_digits"])) or "无限制尾号"
                parts.extend(answer(f"{rule['plate']} / {rule['road']}：{digits}"))
            return result, parts
        elif act == "weather.query":
            result = call("city.weather", {"city": args["city"]})
            return result, answer(f"{result['city']}模拟天气：{result['condition']}，{result['low_c']} 至 {result['high_c']} 度。")
        else:
            raise ValueError("未注册的合成交互动作 " + act)
        return result, answer(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
