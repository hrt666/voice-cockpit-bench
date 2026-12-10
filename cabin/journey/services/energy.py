"""Route and one-stop estimates using the same discrete consumption as World.advance."""

from ...domain import DomainError
from ...navigation import MAX_STOPS
from ..places import PLACES, coordinate, distance_to_leg, remaining_legs
from .schema import operation


STEP_M = 7000
M_PER_PCT = 2500
CHARGE_PCT = 35
RESERVE_PCT = 5

OPS = {
    "energy.range": operation("按当前电量和未走的各段计算续航、能否保留余量抵达及已安排的补能。"),
    "energy.charging": operation("枚举剩余行程中可达、加一次电后足以完成的充电点和插入序号。仅计算。"),
}


def consumption(metres):
    steps, last = divmod(metres, STEP_M)
    # The journey debits each partial driving step separately.
    full_cost = (STEP_M + M_PER_PCT - 1) // M_PER_PCT
    return steps * full_cost + (last + M_PER_PCT - 1) // M_PER_PCT


def _range_m(battery):
    steps, remainder = divmod(max(battery - RESERVE_PCT, 0), consumption(STEP_M))
    return steps * STEP_M + remainder * M_PER_PCT


def _forecast(legs, battery, destination):
    level = battery
    safe = level >= RESERVE_PCT
    for _, pid, start, end in legs:
        level -= consumption(abs(end - start))
        safe = safe and level >= RESERVE_PCT
        if level < 0:
            return False, None
        if pid != destination and PLACES[pid][2] == "充电站":
            level = min(100, level + CHARGE_PCT)
    return safe, level


def _charging_options(trip, progress, legs):
    options = []
    planned = set(trip["stops"]) | {trip["destination"]} | set(progress["visited"])
    distance = sum(abs(b - a) for _, _, a, b in legs)
    if len(trip["stops"]) >= MAX_STOPS:
        return options
    for pos, (index, next_place, start, end) in enumerate(legs):
        for pid, place in PLACES.items():
            if pid in planned or place[2] != "充电站":
                continue
            x = coordinate(pid)
            if distance_to_leg(x, start, end) != 0:
                continue
            prefix = [*legs[:pos], (index, pid, start, x)]
            # At the candidate, describe the level on arrival, before charging.
            reachable, station_pct = _forecast(prefix, progress["battery_pct"], pid)
            if not reachable:
                continue
            proposed = [*prefix, (index, next_place, x, end), *legs[pos + 1:]]
            feasible, arrival_pct = _forecast(proposed, progress["battery_pct"], trip["destination"])
            if feasible:
                to_station = sum(abs(b - a) for _, _, a, b in prefix)
                options.append({"poi_id": pid, "name": place[0], "index": index,
                                "station_arrival_pct": station_pct, "destination_arrival_pct": arrival_pct,
                                "distance_to_station_m": to_station})
    # Among feasible sites prefer a break near the middle of the remaining journey.
    options.sort(key=lambda item: (abs(2 * item["distance_to_station_m"] - distance), -item["destination_arrival_pct"],
                                  item["poi_id"], item["index"]))
    return options


def resolve(op, args, state, seat):
    progress, trip = state["journey_progress"], state["trip"]
    battery, destination = progress["battery_pct"], trip["destination"]
    legs = remaining_legs(trip, progress)
    base = {"source": "fixture", "battery_pct": battery, "reserve_pct": RESERVE_PCT, "destination": destination}
    if op == "energy.charging":
        if not legs:
            raise DomainError("no_active_trip", "先开始导航，再计算沿途补能。")
        return {}, {**base, "charge_pct_per_stop": CHARGE_PCT, "matches": _charging_options(trip, progress, legs)}
    metres = sum(abs(end - start) for _, _, start, end in legs)
    required = sum(consumption(abs(end - start)) for _, _, start, end in legs)
    feasible, arrival = _forecast(legs, battery, destination)
    planned = [pid for _, pid, _, _ in legs if pid != destination and PLACES[pid][2] == "充电站"]
    return {}, {**base, "range_m": _range_m(battery), "remaining_m": metres if legs else None,
                "required_pct": required if legs else None, "planned_charging_ids": planned,
                "can_finish_without_charging": battery - required >= RESERVE_PCT if legs else None,
                "can_finish": feasible if legs else None, "arrival_pct": arrival if legs else None}
