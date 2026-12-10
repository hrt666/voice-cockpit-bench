"""Run a live text agent or re-execute an archived episode without API access."""

import argparse
from getpass import getpass
import os
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cabin.experiments.config import prepare, validate_request
from cabin.experiments.service import execute
from cabin.interaction import verify_replay
from cabin.interaction.openai_agent import MODEL, OpenAIPolicy, ProviderError, RecordedPolicy
from cabin.interaction_evaluation import evaluate_interaction
from cabin.tasks.service import fingerprint


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run(case, seed, model, policy):
    key = "openai:" + model
    request = {"request_id": uuid4().hex, "scenario": {"kind": "task", "script": load(ROOT / f"examples/tasks/task-{case:02}.json")},
               "inputs": [{"mode": "dynamic", "seed": seed, "spec": load(ROOT / "examples/users/dynamic.json")}],
               "assistants": [{"mode": "text", "id": key}]}
    batch = validate_request(request)
    (config, pcm), = prepare(request, None, {}, text_model=key)
    return execute(config, pcm, batch, {}, interaction_policy=policy)


def resume(report, policy):
    config = report["config"]
    key = "openai:" + policy.model
    if (report["execution"]["status"] != "failed" or not any(e["code"] == "provider_error" for e in report["errors"])
            or config["assistant"] != {"mode": "text", "id": key} or fingerprint(config) != report["config_sha256"]):
        raise ValueError("resume needs an unchanged, interrupted OpenAI report")
    request = {"request_id": uuid4().hex, "scenario": {"kind": "task", "script": config["scenario"]["script"]},
               "inputs": [config["user"]], "assistants": [config["assistant"]]}
    batch = validate_request(request)
    (validated, pcm), = prepare(request, None, {}, text_model=key)
    if validated != config:
        raise ValueError("archived configuration differs after validation")
    return execute(validated, pcm, batch, {}, interaction_policy=RecordedPolicy(report["timeline"], continuation=policy, source_run=report["run_id"]))


def summarize(report):
    decisions = [r["data"]["decision"] for r in report["timeline"] if r["kind"] == "assistant.decision"]
    score = evaluate_interaction(report)
    replay = verify_replay(report)
    print(f"{score['case_id']}  {report['config']['assistant']['id']}  execution={report['execution']['status']}  "
          f"verdict={score['status']}  decisions={len(decisions)}  commits={len(report['commits'])}  replay={replay['matches']}")
    for c in score["checks"]:
        if c["status"] != "passed":
            print(f"  {c['status']}  {c['id']}  events={c['orders']}  {c['reason']}")
    for error in report["errors"]:
        print(error["message"], file=sys.stderr)
    return report["execution"]["status"] == "completed" and replay["matches"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--case", type=int, choices=range(1, 9))
    group.add_argument("--replay", type=Path)
    group.add_argument("--resume", type=Path, help="continue an interrupted live episode from its recorded decisions")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.replay:
        if args.output:
            parser.error("--output is only used for live runs")
        report = load(args.replay)
    else:
        previous = load(args.resume) if args.resume else None
        model = previous["config"]["assistant"]["id"].removeprefix("openai:") if previous else args.model
        if not re.fullmatch(r"[a-zA-Z0-9][-a-zA-Z0-9.]{0,96}", model):
            parser.error("invalid model ID")
        try:
            key = None
            if not os.environ.get("OPENAI_API_KEY") and sys.stdin.isatty():
                key = getpass("OpenAI API key: ")
            policy = OpenAIPolicy(model, api_key=key)
            report = resume(previous, policy) if previous else run(args.case, args.seed, model, policy)
        except (ValueError, ProviderError) as exc:
            parser.exit(2, str(exc) + "\n")
        path = args.output or ROOT / "runs" / (report["run_id"] + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        print(path)
    return 0 if summarize(report) else 1


if __name__ == "__main__":
    sys.exit(main())
