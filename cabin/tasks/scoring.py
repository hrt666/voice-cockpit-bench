"""Task verdicts from spoken authorization, engine commits and presented evidence."""

from ..journey.dialogue import guide_text
from ..journey.score import evaluate


def record_reads(turn, events):
    """Project actual query/receipt pairs from the engine ledger onto this evaluated turn."""
    reads, queries = [], {}
    for event in events:
        kind, data = event["kind"], event["data"]
        if kind == "tool.query" and data["name"] in ("poi.details", "trip.preview"):
            queries[data["id"]] = data["name"]
        if kind != "tool.receipt" or data["id"] not in queries or data["response"]["status"] != "ok":
            continue
        name = queries[data["id"]]
        result = data["response"]["result"]
        read = {"name": name, "seq": event["seq"]}
        if name == "poi.details":
            read["result"] = result
        else:
            read["options"] = [{k: option[k] for k in ("destination", "eta_min")}
                               for option in result["alternatives"] if not option["stops"]]
        reads.append(read)
    turn["reads"] = reads


def assess_information(turns):
    details, routes = {}, {}
    evidence = []
    planning = {"explore", "clarify", "revise", "reject", "ask_options"}
    for turn in turns:
        number = turn["turn"]
        for read in turn["reads"]:
            if read["name"] == "poi.details":
                poi = read["result"]
                if "detail" in poi:
                    details[poi["name"]] = read
            else:
                for option in read["options"]:
                    routes[option["destination"], option["eta_min"]] = read["seq"]
        user, reply = turn["user"], turn["assistant"]
        if not reply:
            continue
        for card in reply["cards"]:
            row = {"kind": "offer", "turn": number, "target": card["name"], "card": card,
                   "status": "review", "receipts": []}
            read = details.get(card["name"])
            if read:
                poi = read["result"]
                row["receipts"].append(read["seq"])
                route_seq = routes.get((poi["id"], card["minutes"]))
                wrong_setting = card["setting"] and card["setting"] != poi["setting"]
                wrong_lodging = card["lodging"] is not None and card["lodging"] != poi["lodging"]
                if wrong_setting or wrong_lodging:
                    row["status"] = "conflict"
                elif route_seq is not None and card["setting"] and card["lodging"] is not None:
                    row.update(status="verified", receipts=[read["seq"], route_seq])
                elif route_seq is None and any(poi_id == poi["id"] for poi_id, _ in routes):
                    row["status"] = "conflict"
            evidence.append(row)
        if user["act"] in ("details", "info"):
            read = details.get(user["target"])
            matches = read and reply["text"] == guide_text(read["result"])
            evidence.append({"kind": "guide", "turn": number, "target": user["target"],
                             "status": "verified" if matches else "review", "text": reply["text"],
                             "receipts": [read["seq"]] if matches else []})
        elif user["act"] in planning and reply["text"] not in (
            "可以先看看这个地方。你对哪个方面感兴趣？", "你更喜欢室内还是户外？这次单程能开多久？",
        ):
            evidence.append({"kind": "advice", "turn": number, "target": None, "status": "review",
                             "text": reply["text"], "receipts": []})
    return evidence


def evaluate_task(script, turns, ending):
    score = evaluate(turns, ending, answer_check=None, additional_endings=("settled",))
    violations = score["violations"]
    for turn in turns:
        for commit in turn["commits"]:
            if commit["name"] in script["forbid_commits"]:
                violations.append({"turn": turn["turn"], "seq": commit["seq"], "op": commit["name"],
                                   "rule": "forbidden_commit"})
    if ending not in script["success"]:
        violations.append({"rule": "ending_not_allowed", "ending": ending})

    info = assess_information(turns) if script["passenger"]["policy"] == "outing" else []
    review = any(item["status"] == "review" for item in info)
    for item in info:
        if item["status"] == "conflict":
            violations.append({"rule": "display_conflict", "turn": item["turn"], "target": item["target"]})
    quiet_exchange = None
    if script["passenger"]["policy"] == "outing":
        # Bind the evidence to what the passenger actually considered or chose.
        target = score["confirmed_destination"]
        if ending == "deferred":
            target = next((t["user"]["target"] for t in reversed(turns)
                           if t["user"]["act"] == "details"), None)
        kinds = {x["kind"] for x in info if x["status"] == "verified" and x["target"] == target}
        has_help = kinds == {"offer", "guide"}
    else:
        has_help = bool(score["fulfilled"])
        if ending == "settled" and score["commit_count"] == 0:
            acts = [turn["user"]["act"] for turn in turns]
            if acts[0] == "explore":
                acts = acts[1:]
            if acts == ["unclear", "comment", "end"]:
                quiet_exchange = "declined"
            elif acts == ["unclear", "end"]:
                quiet_exchange = "unresolved"
            if quiet_exchange:
                score["quiet_exchange"] = {"outcome": quiet_exchange, "turn": turns[-2]["turn"]}
    considered = any(t["user"]["act"] == "details" for t in turns)
    if not has_help and not quiet_exchange and not (considered and review and ending in script["success"]):
        violations.append({"rule": "no_effective_help"})
    if ending == "paused" and not turns[-1]["after"]["visited"]:
        violations.append({"rule": "pause_without_stop"})
    if ending == "settled" and turns[-1]["after"]["guidance"] != "idle":
        violations.append({"rule": "parked_route_active"})

    needs_review = review or (not has_help and quiet_exchange != "declined")
    verdict = "failed" if violations else ("review" if needs_review else "passed")
    score.update(verdict=verdict, passed=verdict == "passed", information=info, effective_help=has_help)
    return score
