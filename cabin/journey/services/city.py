"""Explicitly fictional city information for the frozen benchmark day."""

from .schema import CITY, numeric, operation, text_arg


DAY = "2026-06-17"
WEATHER = {"杭州": ("多云", 21, 28), "宁波": ("阵雨", 20, 25), "上海": ("晴", 23, 30)}
# City -> restricted trailing digits in (blue surface, blue elevated, green surface, green elevated).
# These values are invented, including where a green plate is restricted.
RULES = {"杭州": ((1, 6), (1, 6, 9), (), (9,)),
         "宁波": ((2, 7), (), (), ()),
         "上海": ((3, 8), (0, 3, 8), (), (0, 8))}

OPS = {
    "city.restrictions": operation("读取模拟日的虚构限行情形。只需车牌颜色、道路类别、可选尾号一位。",
        {"city": CITY, "plate": text_arg(values=("blue", "green")), "road": text_arg(values=("surface", "elevated")),
         "tail_digit": numeric("integer", 0, 9)}, ["city"]),
    "city.weather": operation("查模拟日该城市的固定天气。", {"city": CITY}, ["city"]),
}


def resolve(op, args, state, seat):
    city = args["city"]
    header = {"source": "fixture", "fixture_date": DAY, "city": city}
    if op == "city.weather":
        condition, low, high = WEATHER[city]
        return {}, {**header, "condition": condition, "low_c": low, "high_c": high}
    rows = []
    for i, (plate, road) in enumerate((("blue", "surface"), ("blue", "elevated"),
                                       ("green", "surface"), ("green", "elevated"))):
        if args.get("plate", plate) != plate or args.get("road", road) != road:
            continue
        tails = list(RULES[city][i])
        rows.append({"plate": plate, "road": road, "restricted_tail_digits": tails,
                     "restricted_in_window": args["tail_digit"] in tails if "tail_digit" in args else None,
                     "local_windows": ["07:00–09:00", "17:00–19:00"] if tails else []})
    return {}, {**header, "rules": rows}
