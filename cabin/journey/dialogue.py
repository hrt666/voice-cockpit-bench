"""Values crossing the passenger, assistant and experiment boundaries."""

from dataclasses import dataclass
from typing import Callable, Protocol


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
