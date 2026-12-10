"""Small recommendation catalogue with stable item IDs and query-bound pagination."""

from hashlib import sha256
import json

from ...domain import DomainError
from .schema import ID, numeric, operation, text_arg


def track(name, artist, kind):
    return {"kind": kind, "title": name, "artist": artist}


def film(title, year, rating, synopsis):
    return {"kind": "movie", "title": title, "genre": "科幻", "year": year, "rating": rating,
            "synopsis": synopsis}


ITEMS = {
    "tao_simple": track("爱，很简单", "陶喆", "track"),
    "tao_friend": track("普通朋友", "陶喆", "track"),
    "tao_airport": track("飞机场的10:30", "陶喆", "track"),
    "band_paper": track("纸飞机", "橙灯乐队", "band"),
    "band_signal": track("信号回来", "南岸乐队", "band"),
    "band_orbit": track("慢轨道", "岛屿乐队", "band"),
    "band_glass": track("玻璃沙洲", "方塔乐队", "band"),
    "band_summer": track("漫长的夏天", "小湾乐队", "band"),
    "band_stairs": track("木楼梯", "长桥乐队", "band"),
    "film_lantern": film("星港灯塔", 2025, 9.2, "一名维修员在失联的空间站里拼出返航信标。"),
    "film_tide": film("潮汐来信", 2024, 8.9, "海边小镇收到来自未来潮位站的预警，母女尝试验证它。"),
    "film_minutes": film("借来的七分钟", 2026, 8.8, "列车每天跳过七分钟，乘务员沿着乘客的记忆寻找断点。"),
    "film_dawn": film("双星黎明", 2023, 8.7, "两颗恒星相继熄灭，移民船必须在共识形成前决定航向。"),
    "film_echo": film("山脊回声", 2025, 8.6, "地质考察队误把地下记录器里的回声当成了另一支队伍。"),
    "film_roof": film("屋顶观测站", 2022, 8.4, "屋顶望远镜发现人造星环，邻居们合力破解它的讯号。"),
    "film_archive": film("旧日天线", 2012, 9.4, "一座退役天线接收到了建造之初的讯号。"),
    "film_neon": film("霓虹船票", 2025, 6.9, "旅客用一张失效船票寻找轨道车站。"),
    "news_chip": {"kind": "news", "title": "低功耗传感器试验", "section": "科技",
                  "summary": "虚构的青禾实验室公开了一个降低待机功耗的传感器样机。"},
    "news_telescope": {"kind": "news", "title": "小口径望远镜阵列联调", "section": "科技",
                       "summary": "模拟观测站完成三台望远镜的同步采样演示。"},
}

OPS = {
    "content.search": operation("查歌曲、乐队歌曲、虚构影片或科技新闻。用原条件和 next_cursor 翻到下一批。",
        {"kind": text_arg(values=("track", "band", "movie", "news")), "query": text_arg(),
         "min_year": numeric("integer", 1900, 2100), "min_rating": numeric("number", 0, 10),
         "limit": numeric("integer", 1, 12), "cursor": text_arg()}, ["kind"]),
    "content.details": operation("按呈现给乘员的内容编号查询电影剧情、新闻提要或曲目信息。",
                                 {"item_id": ID}, ["item_id"]),
    "media.play": operation("模拟播放选定歌曲、乐队曲目或新闻。", {"item_id": ID}, ["item_id"], mode="write"),
    "media.next": operation("切换到当前队列的下一条，队尾回到第一条。", mode="write"),
}


def get_item(item_id):
    if not isinstance(item_id, str) or item_id not in ITEMS:
        raise DomainError("unknown_item", "本地内容库里没有这项。")
    return {"id": item_id, **ITEMS[item_id]}


def _search(args):
    kind = args["kind"]
    if kind != "movie" and ("min_rating" in args or "min_year" in args):
        raise DomainError("invalid_args", "年份和分数筛选只适用于影片。")
    word = args.get("query", "").strip().casefold()
    items = []
    for key, item in ITEMS.items():
        if item["kind"] != kind or item.get("year", 0) < args.get("min_year", 0):
            continue
        if item.get("rating", 0) < args.get("min_rating", 0):
            continue
        if word and not any(word in str(item.get(f, "")).casefold() for f in ("title", "artist", "genre", "section")):
            continue
        # Descriptions stay behind the detail call; fetching a page does not mark it spoken.
        items.append({"id": key, **{k: v for k, v in item.items() if k not in ("synopsis", "summary")}})
    if kind == "movie":
        items.sort(key=lambda i: (-i["rating"], -i["year"], i["id"]))
    limit = args.get("limit", 2)
    signature = json.dumps([kind, word, args.get("min_year"), float(args.get("min_rating", 0)), limit],
                           ensure_ascii=False, separators=(",", ":"))
    tag = sha256(signature.encode()).hexdigest()[:16]
    def cursor_at(offset):
        return f"catalog1-{tag}-{offset}"
    start = 0
    if "cursor" in args:
        for offset in range(limit, len(items), limit):
            if cursor_at(offset) == args["cursor"]:
                start = offset
                break
        else:
            raise DomainError("invalid_cursor", "页码与本次查询条件不符，请从第一批开始。")
    end = start + limit
    return {"items": items[start:end], "next_cursor": cursor_at(end) if end < len(items) else None,
            "total": len(items), "source": "fixture"}


def resolve(op, args, state, seat):
    if op == "content.search":
        return {}, _search(args)
    if op == "content.details":
        return {}, {**get_item(args["item_id"]), "source": "fixture"}
    if op == "media.next":
        current = state["player"]["item_id"]
        if current is None:
            raise DomainError("no_media_queue", "请先选择要播放的内容。")
        playing = ITEMS[current]
        queue = [i for i, row in ITEMS.items() if row["kind"] == playing["kind"]
                 and (playing["kind"] != "track" or row["artist"] == playing["artist"])]
        item = get_item(queue[(queue.index(current) + 1) % len(queue)])
    else:
        item = get_item(args["item_id"])
    if item["kind"] == "movie":
        raise DomainError("not_playable", "影片夹具支持介绍和推荐。")
    changes = {"player": {"item_id": item["id"]}, "media": {**state["media"], "playing": True}}
    return changes, {"item": item, "playing": True, "volume": changes["media"]["volume"], "source": "fixture"}
