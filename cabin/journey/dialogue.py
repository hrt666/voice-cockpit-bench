"""Values crossing the passenger, assistant and experiment boundaries."""

import re
from dataclasses import dataclass
from typing import Callable, Protocol


# These prompts depend only on the words the assistant hears.
CLARIFYING_REPLIES = {
    "那个": "怎么了？",
    "前面方便吗": "你想找什么样的地方？",
    "前面有地方吗": "你想找什么样的地方？",
    "我有点憋": "想找个地方停一下吗？",
    "这点电我心里没底": "要我看看沿途能在哪儿充电吗？",
    "车里有点闷": "你想调一下空调，还是开点窗？",
    "我这边有点热": "你希望空调调到多少度？",
    "车里挺安静的": "想听点什么，还是就这么安静一会儿？",
    "有点无聊": "想听点音乐吗？",
}


def plain_words(text):
    return re.sub(r"^(?:嗯|劳驾)[，,]\s*", "", text.strip()).rstrip("。！？!?…")


def asks_question(text):
    return any(word in text for word in ("？", "?", "吗", "哪", "什么", "要不要", "是不是", "怎么了", "说具体", "说清楚"))


_RESTROOM = r"(?:厕所|卫生间|洗手间)"
_NEED = rf"我?(?:想|要|得)(?:去上|上|去)(?:个|趟)?{_RESTROOM}"
_PULL_OVER = r"(?:帮我|麻烦)?(?:前面|路上|中途)?(?:找个地方|找个地儿|找个服务区|找个休息区)?停(?:一下|一停|一会儿?)(?:吧|呗)?"
_FACILITY = rf"(?:{_RESTROOM}|(?:能上{_RESTROOM}|有{_RESTROOM})的地(?:方|儿))"
STOP_REQUESTS = (
    (rf"{_NEED}[，,]{_PULL_OVER}|{_PULL_OVER}[，,]{_NEED}", "卫生间"),
    (rf"(?:有点急[，,])?(?:前面|路上|顺路)?(?:帮我|麻烦)?找个{_FACILITY}停(?:一下|一会儿?)(?:吧|呗)?", "卫生间"),
    (rf"路上停一下就(?:好|行)[，,]上完{_RESTROOM}(?:接着|再)走", "卫生间"),
    (r"(?:(?:电只剩\d{1,3}%了|电量?不多了)[，,])?(?:路上|前面|顺路|先)?(?:帮我)?找个充电站停(?:一下|一会儿?)(?:吧|呗)?(?:[，,]我怕电不够)?", "充电站"),
    # Commands accepted by earlier versions of the manual input / replay workbench.
    (r"(?:我临时想上厕所[，,])?请?把沿途有卫生间的地方加成经停(?:[，,]终点不变)?", "卫生间"),
    (r"(?:只剩\d{1,3}%电了[，,]帮我规划补能[，,])?请?把沿途充电站加成经停", "充电站"),
)


def requested_stop(text):
    """A mention, question or refusal alone does not authorize a route edit."""
    phrase = plain_words(text).removeprefix("我还没看到刚才要的结果。")
    for pattern, facility in STOP_REQUESTS:
        if re.fullmatch(pattern, phrase):
            return facility
    return None


@dataclass(frozen=True)
class Dashboard:
    minute: int
    driven_min: int
    battery_pct: int
    weather: str
    guidance: str
    destination: str | None
    stops: tuple[str, ...]
    visited: tuple[str, ...]
    arrived: bool
    media_playing: bool
    driver_celsius: float
    last_contact: str | None


@dataclass(frozen=True)
class Senses:
    needs_restroom: bool
    feels_warm: bool


@dataclass(frozen=True)
class Offer:
    """A card literally shown to the passenger, with no backend or routing ID."""
    name: str
    minutes: int
    setting: str
    lodging: bool | None

    def display(self):
        stay = {True: "可以住一晚", False: "适合当天往返", None: "住宿待确认"}[self.lodging]
        return f"【{self.name}】约{self.minutes}分钟，{self.setting}，{stay}。"


def guide_text(poi):
    """The displayed rendering of a fictional POI detail receipt."""
    stay = "附近有民宿，可以住一晚" if poi["lodging"] else "不提供过夜，适合当天往返"
    return f"【{poi['name']}】{poi['detail']}{stay}。"


@dataclass(frozen=True)
class Reply:
    text: str
    cards: tuple[Offer, ...] = ()


@dataclass(frozen=True)
class Move:
    """Only text reaches the assistant. Act and target label this *spoken* decision."""
    text: str
    act: str
    target: str | None = None
    ending: str | None = None


ToolCall = Callable[..., dict]


class Passenger(Protocol):
    def next_turn(self, reply: Reply | None, dash: Dashboard, senses: Senses) -> Move | None: ...


class Assistant(Protocol):
    def respond(self, text: str, dash: Dashboard, call: ToolCall) -> Reply: ...
