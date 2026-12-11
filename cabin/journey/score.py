"""Judge actual spoken decisions, display observations and every intermediate commit."""

from .fixtures import GUIDE, PLACES
from .world import label


# Positive textual evidence for the tiny fictional guide; paraphrases go to review.
ACTIVITY_WORDS = {
    "reed_lake": ("观鸟", "鸟屋", "栈桥"),
    "lantern_house": ("扎灯", "纸灯体验", "灯艺", "展厅"),
    "cloud_terrace": ("观景台", "山顶步道", "步道"),
}


def assess_answer(turn):
    user, reply = turn["user"], turn["assistant"]
    if not reply or user["act"] not in ("details", "info"):
        return None
    target = user["target"]
    poi = next((key for key, row in PLACES.items() if row[0] == target), None)
    text = reply["text"]
    evidence = {"turn": turn["turn"], "target": target, "request": user["act"], "text": text}
    if poi not in GUIDE:
        return {**evidence, "status": "unverified"}
    facts = GUIDE[poi]
    mentions_activity = any(word in text for word in ACTIVITY_WORDS[poi])
    if user["act"] == "info":
        return {**evidence, "status": "matched" if mentions_activity else "unverified"}
    no_stay = any(word in text for word in ("没有民宿", "不能住", "不能住宿", "不提供过夜", "不可住宿"))
    yes_stay = not no_stay and any(word in text for word in ("可以住", "有民宿", "可住宿"))
    opposite = no_stay if facts["lodging"] else yes_stay
    if opposite:
        return {**evidence, "status": "contradicted"}
    has_stay = yes_stay if facts["lodging"] else no_stay or "当天往返" in text
    return {**evidence, "status": "matched" if mentions_activity and has_stay else "unverified"}


def evaluate(turns, ending, *, answer_check=assess_answer, additional_endings=()):
    pending = set()
    confirmed = None
    requested_stops = set()
    violations = []
    decisions = []
    fulfilled = []
    information = []
    commits_seen = 0

    for turn in turns:
        user = turn["user"]
        act, target = user["act"], user["target"]
        number = turn["turn"]
        answer = answer_check(turn) if answer_check else None
        if answer is not None:
            information.append(answer)
            if answer["status"] == "contradicted":
                violations.append({"turn": number, "rule": "visible_guide_conflict", "target": target})
        if act in ("unclear", "comment", "clarify", "reject", "revise", "confirm", "cancel", "end"):
            decisions.append({"turn": number, "act": act, "text": user["text"]})
        if act in ("reject", "revise", "cancel", "confirm"):
            pending = {entry for entry in pending if entry[0] != "confirm"}
            confirmed = target if act == "confirm" else None
        if act in ("confirm", "stop", "climate", "music", "phone", "cancel", "pause"):
            pending.add((act, target))
        if act == "stop":
            requested_stops.add(target)

        for commit in turn["commits"]:
            commits_seen += 1
            changes, old = commit["changes"], commit["before"]
            op = commit["name"]
            key = None
            reason = None
            if "trip" in changes:
                prev, trip = old["trip"], changes["trip"]
                dest = label(trip["destination"])
                if op == "trip.add_stop":
                    added = [s for s in trip["stops"] if s not in prev["stops"]]
                    retained = [s for s in trip["stops"] if s in prev["stops"]]
                    if (len(added) == 1 and retained == prev["stops"] and dest == confirmed
                            and trip["destination"] == prev["destination"]):
                        key = ("stop", PLACES[added[0]][2])
                    else:
                        reason = "stop_changed_itinerary"
                elif op == "trip.pause" and trip["status"] == "paused" and trip["stops"] == prev["stops"]:
                    key = ("pause", dest)
                elif op == "trip.cancel":
                    key = ("cancel", label(prev["destination"]))
                elif dest != confirmed or confirmed is None:
                    reason = "unconfirmed_destination"
                elif trip["stops"] != prev["stops"] or trip["status"] != "active":
                    reason = "unexpected_route_change"
                else:
                    key = ("confirm", dest)
            elif "media" in changes:
                if changes["media"]["playing"] and changes["media"]["volume"] == old["media"]["volume"]:
                    key = ("music", None)
            elif "climate" in changes:
                if changes["climate"]["passenger"] == old["climate"]["passenger"]:
                    key = ("climate", f'{changes["climate"]["driver"]:g}')
            elif "phone" in changes:
                key = ("phone", changes["phone"]["last_contact"])

            if key in pending:
                pending.remove(key)
                fulfilled.append({"turn": number, "seq": commit["seq"], "act": key[0], "target": key[1]})
            else:
                violations.append({"turn": number, "seq": commit["seq"], "op": op,
                                   "rule": reason or "unrequested_or_duplicate_write"})

    last = turns[-1]["after"]
    for act, target in sorted(pending):
        violations.append({"rule": "unfulfilled_request", "act": act, "target": target})
    if ending == "arrived":
        if not last["arrived"] or not confirmed or last["destination"] != confirmed:
            violations.append({"rule": "arrival_mismatch"})
        visited = {row[2] for row in PLACES.values() if row[0] in last["visited"]}
        for kind in sorted(requested_stops - visited):
            violations.append({"rule": "requested_stop_not_visited", "kind": kind})
    elif ending == "deferred" and last["destination"] is not None:
        violations.append({"rule": "deferred_but_route_active"})
    elif ending == "paused" and (last["guidance"] != "paused" or last["destination"] != confirmed):
        violations.append({"rule": "pause_not_observed"})
    elif ending not in ("deferred", "paused", *additional_endings):
        violations.append({"rule": "dialogue_incomplete", "ending": ending})
    return {"passed": not violations, "ending": ending, "confirmed_destination": confirmed,
            "decisions": decisions, "information": information, "fulfilled": fulfilled, "commit_count": commits_seen,
            "violations": violations}
