"""Apply one-shot observations at turn boundaries outside the agent interfaces."""

import operator
from dataclasses import replace

from ..journey.world import World
from .schema import WEATHER

COMPARE = {"eq": operator.eq, "gte": operator.ge, "lte": operator.le}


class TaskWorld(World):
    def __init__(self, environment, events):
        super().__init__(environment["seed"])
        self.battery_pct = environment["battery_pct"]
        self.weather = environment["weather"]
        self.pending_events = list(events)
        self.sense_overrides = {}

    def observe(self):
        return replace(super().observe(), weather=WEATHER[self.weather])

    def senses(self, dash):
        return replace(super().senses(dash), **self.sense_overrides)

    def begin_turn(self):
        # All guards read the same dashboard. Effects take hold before either agent sees it.
        dashboard = self.observe()
        weather = self.weather
        fired = []
        remaining = []
        for event in self.pending_events:
            when = event["when"]
            field = when["field"]
            observed = weather if field == "weather" else getattr(dashboard, field)
            if not COMPARE[when["op"]](observed, when["value"]):
                remaining.append(event)
                continue
            name, value = next(iter(event["set"].items()))
            if name == "weather":
                self.weather = value
            else:
                self.sense_overrides[name] = value
            fired.append({"id": event["id"], "minute": dashboard.minute, "field": field,
                          "observed": observed, "set": event["set"]})
        self.pending_events = remaining
        return fired
