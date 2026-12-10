"""Fictional sites on the one-dimensional journey corridor, in metres."""

from ..domain import DomainError


LEGACY_PLACES = {
    "reed_lake": ("芦光湖", "苇岸路1号", "游玩", 75600, 0, None),
    "lantern_house": ("纸灯工坊", "灯溪路9号", "游玩", 79800, 0, None),
    "cloud_terrace": ("云墨台", "云梯路3号", "游玩", 98000, 0, None),
    "brook_rest": ("溪口休息区", "合成走廊35公里", "卫生间", 35000, 0, None),
    "pine_charge": ("松桥补能站", "合成走廊52公里", "充电站", 52500, 0, None),
}


def place(name, category, x):
    return (name, f"模拟走廊 {x} 米", category, x, 0, None)


LANDMARKS = {
    "qiandao_lake": place("千岛湖", "景区", 140000),
    "ningbo_zoo": place("宁波野生动物园", "景区", -96000),
    "west_lake": place("杭州西湖", "景区", 7000),
    "hangzhou_government": place("杭州市政府", "政务", 18000),
    "company": place("公司", "预设工作地点", 9600),
    "qdl_exit": place("湖湾高速出口", "高速出口", 108000),
    "service_coffee": place("晴川咖啡", "咖啡", 3200),
    "service_city_charge": place("林港充电站", "充电站", 11500),
    "service_city_rest": place("竹桥卫生间", "卫生间", 15500),
    "service_lake_charge": place("长杉补能站", "充电站", 84000),
}

# Stable ID, display label, corridor position, city, cuisine, score, yuan/person,
# local specialty, seafood, signature dishes and optional nearby highway exit.
_DINING = (
    ("hz_river_table", "蒲桥小馆", 800, "杭州", "家常菜", 4.6, 108, True, False, ["藕夹"], None),
    ("hz_sea_pot", "潮湾砂锅", 1250, "杭州", "海鲜", 4.8, 158, True, True, ["虾蟹砂锅"], None),
    ("hz_lotus", "荷岸灶台", 7160, "杭州", "杭帮菜", 4.6, 168, True, False, ["笋干烧肉"], None),
    ("hz_tea_house", "茶影里", 7850, "杭州", "杭帮菜", 4.9, 228, True, True, ["茶香河虾", "葱油海鲈"], None),
    ("qdl_farm", "湖湾农家院", 108280, "杭州", "农家乐", 4.8, 128, True, False, ["砂锅鱼头"], "qdl_exit"),
    ("qdl_hillside", "山下农庄", 108700, "杭州", "农家乐", 4.6, 112, True, False, ["小炒春笋"], "qdl_exit"),
    ("nb_tide_house", "潮汐甬味馆", -23600, "宁波", "宁波菜", 4.7, 268, True, True, ["苔香黄鱼", "雪菜海鲜羹"], None),
    ("nb_home", "石桥家宴", -34000, "宁波", "宁波菜", 4.6, 200, True, False, ["芋艿烧肉"], None),
    ("nb_market", "市集海宴", -41500, "宁波", "宁波菜", 4.5, 400, True, True, ["葱香白蟹"], None),
    ("nb_banquet", "蓝湾宴", -50500, "宁波", "宁波菜", 4.8, 401, True, True, ["清蒸海鱼"], None),
    ("nb_bistro", "牧野小厅", -68000, "宁波", "西餐", 4.9, 298, False, False, ["炖牛肉"], None),
)

DINING = {}
PLACES = {**LEGACY_PLACES, **LANDMARKS}
for pid, name, x, city, cuisine, rating, price, local, seafood, dishes, exit_id in _DINING:
    PLACES[pid] = place(name, "餐厅", x)
    parking_id = pid + "_parking"
    PLACES[parking_id] = place(name + "停车点", "停车场", x + 80)
    DINING[pid] = {"city": city, "cuisine": cuisine, "rating": rating, "price_per_person": price,
                   "local_specialty": local, "seafood": seafood, "signature_dishes": dishes,
                   "parking_poi_ids": [parking_id], "exit_poi_id": exit_id,
                   "exit_distance_m": abs(x - PLACES[exit_id][3]) if exit_id else None,
                   "source": "fixture"}


def place_catalog():
    """Return detached display metadata keyed by stable, routable POI IDs."""
    return {poi_id: {"id": poi_id, "title": row[0], "category": row[2]}
            for poi_id, row in PLACES.items()}


def coordinate(poi_id):
    if not isinstance(poi_id, str) or poi_id not in PLACES:
        raise DomainError("unknown_poi", "夹具中没有这个地点编号。")
    return PLACES[poi_id][3]


def remaining_legs(trip, progress):
    """Return insertion index, next place and endpoints using World.advance's corridor."""
    if trip["status"] == "idle":
        return []
    start = progress["position_m"]
    stops = trip["stops"]
    legs = []
    for index, poi_id in enumerate([*stops, trip["destination"]]):
        if index < len(stops) and poi_id in progress["visited"]:
            continue
        end = coordinate(poi_id)
        legs.append((index, poi_id, start, end))
        start = end
    return legs


def distance_to_leg(x, start, end):
    return max(0, min(start, end) - x, x - max(start, end))
