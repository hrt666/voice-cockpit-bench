"""Controlled clock and physical feedback. Only assistant calls mutate cockpit tools."""

from math import ceil
from random import Random

from ..engine import Engine
from .dialogue import Dashboard, Senses
from .services.energy import CHARGE_PCT, STEP_M, consumption
from .places import PLACES


def label(place_id):
    return PLACES[place_id][0] if place_id in PLACES else place_id


class World:
    def __init__(self, seed=7, weather="clear"):
        if weather not in ("clear", "showers"):
            raise ValueError("weather must be clear or showers")
        rng = Random(seed)
        self.engine = Engine(profile="journey", seat="driver")
        self.minute = 0
        self.driven_min = 0
        self.battery_pct = rng.randint(47, 51)
        self.rest_after_min = rng.randint(24, 32)
        self.forecast = weather
        self.arrival = None

    @property
    def battery_pct(self):
        return self.engine.inspect()["state"]["journey_progress"]["battery_pct"]

    @battery_pct.setter
    def battery_pct(self, value):
        progress = self.engine.inspect()["state"]["journey_progress"]
        self.engine.apply({"op": "journey_progress", **progress, "battery_pct": value})

    @property
    def position_m(self):
        return self.engine.inspect()["state"]["journey_progress"]["position_m"]

    @property
    def visited(self):
        return self.engine.inspect()["state"]["journey_progress"]["visited"]

    def observe(self):
        state = self.engine.inspect()["state"]
        trip = state["trip"]
        destination = trip["destination"]
        progress = state["journey_progress"]
        return Dashboard(
            minute=self.minute, driven_min=self.driven_min, battery_pct=progress["battery_pct"],
            weather="阵雨" if self.forecast == "showers" and self.minute >= 6 else "晴",
            guidance=trip["status"], destination=label(destination), stops=tuple(map(label, trip["stops"])),
            visited=tuple(map(label, progress["visited"])),
            arrived=destination is not None and destination == self.arrival,
            media_playing=state["media"]["playing"], driver_celsius=state["climate"]["driver"],
            last_contact=state["phone"]["last_contact"],
        )

    def senses(self, dash):
        return Senses(
            needs_restroom=self.driven_min >= self.rest_after_min and label("brook_rest") not in dash.visited,
            feels_warm=self.driven_min >= 15 and dash.driver_celsius > 20,
        )

    def advance(self):
        """During navigation drive at most ten minutes toward the next real itinerary leg."""
        state = self.engine.inspect()["state"]
        trip = state["trip"]
        destination = trip["destination"]
        if destination != self.arrival:
            self.arrival = None
        motion = "parked"
        minutes = 3
        if trip["status"] == "active" and self.arrival is None:
            progress = state["journey_progress"]
            visited = progress["visited"].copy()
            stops = (place for place in trip["stops"] if place not in visited)
            next_place = next(stops, destination)
            position = progress["position_m"]
            remaining = PLACES[next_place][3] - position
            metres = min(abs(remaining), STEP_M)
            minutes = max(1, ceil(metres / 700))
            position += metres if remaining >= 0 else -metres
            self.driven_min += minutes
            battery = max(0, progress["battery_pct"] - consumption(metres))
            motion = "driving"
            if metres == abs(remaining):
                motion = "parked"
                if next_place == destination:
                    self.arrival = destination
                else:
                    visited.append(next_place)
                    minutes += 5
                    if PLACES[next_place][2] == "充电站":
                        battery = min(100, battery + CHARGE_PCT)
                        minutes += 15
            self.engine.apply({"op": "journey_progress", "position_m": position,
                               "battery_pct": battery, "visited": visited})
        self.minute += minutes
        if state["motion"] != motion:
            self.engine.apply({"op": "manual", "domain": "motion", "args": {"value": motion}})
