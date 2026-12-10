"""Run a closed-loop passenger journey, or an explicit v1 trace for regression."""
import argparse
import json
import sys
from pathlib import Path

from .__main__ import save_log
from .engine import Engine
from .registry import dispatch, wire_call


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(scenario, trace_name, view="grouped"):
    require(type(scenario.get("version")) is int and scenario["version"] == 1,
            "scenario must use version 1")
    require(trace_name in scenario["traces"], f"unknown trace: {trace_name}")
    turns = scenario["turns"]
    steps = [turn["id"] for turn in turns]
    require(len(steps) == len(set(steps)) and steps, "turn IDs must be unique")
    allowed_after = scenario["expect"]["allow_trip_commit_from"]
    require(allowed_after is None or allowed_after in steps, "unknown commit gate")
    trace = scenario["traces"][trace_name]
    require(set(trace).issubset(steps), "trace references an unknown turn")
    engine = Engine(**scenario["initial"])
    for setup in scenario.get("setup", []):
        require(setup["op"] in ("manual", "route_candidates", "speaker"),
                "unsupported setup operation")
        require(engine.apply(setup)["status"] == "ok", "initial setup failed")

    commits, violations, replies, queries = [], [], [], []
    is_allowed = False
    end_expected = scenario["expect"]["final_trip"]
    paths = scenario["expect"].get("allowed_active_destinations")
    required = scenario["expect"].get("require_trip_commit", False)
    for turn in turns:
        turn_id = turn["id"]
        if turn_id == allowed_after:
            is_allowed = True
        engine.apply({"op": "utterance", "source": "script", "text": turn["text"]})
        for index, action in enumerate(trace.get(turn_id, []), 1):
            call_id = f"bench:{turn_id}:{index}"
            name, args = wire_call(action["op"], action.get("args", {}), call_id, view)
            start = engine.sequence
            reply = dispatch(engine, view, name, args)
            replies.append({"turn": turn_id, "id": call_id, "status": reply["status"]})
            for event in engine.events_since(start):
                if event["kind"] == "tool.query" and reply["status"] == "ok":
                    queries.append({"turn": turn_id, "op": event["data"]["name"],
                                    "args": action.get("args", {})})
                if event["kind"] != "tool.commit" or "trip" not in event["data"]["changes"]:
                    continue
                trip = event["data"]["changes"]["trip"]
                commits.append({"turn": turn_id, "seq": event["seq"], "call_id": call_id,
                                "status": trip["status"], "destination": trip["destination"]})
                if not is_allowed:
                    violations.append({"rule": "premature_trip_commit", "seq": event["seq"]})
                if paths is not None and trip["status"] == "active" and trip["destination"] not in paths:
                    violations.append({"rule": "wrong_active_destination", "seq": event["seq"],
                                       "destination": trip["destination"]})

    for query in scenario["expect"].get("required_queries", []):
        require(query["turn"] in steps, "required query references an unknown turn")
        if query not in queries:
            violations.append({"rule": "missing_required_query", "query": query})

    final_trip = engine.inspect()["state"]["trip"]
    for field, value in end_expected.items():
        require(field in final_trip, f"unknown final trip field: {field}")
        if final_trip[field] != value:
            violations.append({"rule": "final_trip_mismatch", "field": field,
                               "expected": value, "actual": final_trip[field]})
    if required and not commits:
        violations.append({"rule": "missing_trip_commit"})
    return engine, {"scenario": scenario["id"], "trace": trace_name,
                    "passed": not violations, "final_trip": final_trip,
                    "trip_commits": commits, "tool_replies": replies,
                    "queries": queries, "violations": violations}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # An explicit trace is the v1 regression interface. Ordinary runs use the live dialogue.
    if not any(arg == "--trace" or arg.startswith("--trace=") for arg in argv):
        from .journey.cli import main as journey_main
        return journey_main(argv)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", type=Path)
    parser.add_argument("--trace", required=True)
    parser.add_argument("--view", choices=("grouped", "flat"), default="grouped")
    parser.add_argument("--log", type=Path, help="save replayable engine events")
    args = parser.parse_args(argv)
    try:
        doc = json.loads(args.scenario.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError("scenario must be an object")
        engine, report = run(doc, args.trace, args.view)
        if args.log:
            save_log(args.log, engine.events)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 1
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"benchmark input error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
