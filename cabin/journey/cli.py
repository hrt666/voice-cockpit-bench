"""Command-line interface for closed-loop text journeys."""

import argparse
import json
import sys
from pathlib import Path

from ..__main__ import save_log
from .assistant import LocalAssistant, StdioAssistant, send
from .dialogue import Offer
from .passenger import DEFAULT_GOAL, DEFAULT_PERSONA, LocalPassenger
from .runner import run_journey


def add_arguments(parser):
    parser.add_argument("--script", type=Path, help="运行 cabin.task.v1 剧本")
    parser.add_argument("--validate", action="store_true", help="校验 --script 后退出")
    parser.add_argument("--goal", help="乘员开场目标，可保持模糊")
    parser.add_argument("--persona", default=DEFAULT_PERSONA, help="一句话定义乘员偏好，只交给用户策略")
    parser.add_argument("--assistant", choices=("outdoors", "indoors", "ask-first", "no-help", "premature", "stdio"),
                        default="outdoors", help="本地推荐策略，或通过 JSONL 接入任意文本助手")
    parser.add_argument("--weather", choices=("clear", "showers"),
                        help="showers 在第 6 个模拟分钟起显示阵雨预报")
    parser.add_argument("--seed", type=int, help="复现车况、如厕时机及乘员偶尔使用的暗示")
    parser.add_argument("--max-turns", type=int)
    parser.add_argument("--log", type=Path, help="保存可用 cabin replay 核验的引擎日志")
    parser.add_argument("--report", type=Path, help="在评测端单独保存完整 JSON 报告")
    parser.add_argument("--json", action="store_true", help="本地内置助手运行时在 stdout 输出完整 JSON 报告")


def run_cli(args):
    if args.assistant == "stdio" and args.json:
        raise ValueError("stdio 的 stdout 是助手公开通道；用 --report PATH 保存评测报告")
    if args.log and args.report and args.log.resolve() == args.report.resolve():
        raise ValueError("引擎日志与旅程报告必须使用不同路径")
    if args.validate and not args.script:
        raise ValueError("--validate 需要 --script")
    if args.script:
        from ..tasks.schema import read_script
        from ..tasks.service import run_task
        if any(value is not None for value in (args.goal, args.seed, args.weather, args.max_turns)):
            raise ValueError("使用 --script 时，请在剧本中设置开场目标、环境和轮数")
        if any(path and path.resolve() == args.script.resolve() for path in (args.log, args.report)):
            raise ValueError("剧本与输出文件必须使用不同路径")
        script = read_script(args.script)
        if args.validate:
            if args.assistant == "stdio" or args.report or args.log:
                raise ValueError("仅校验时无需助手对端或输出路径")
            print(f'校验通过 · {script["version"]} · {script["title"]}')
            return 0
        engine, report = run_task(script, assistant=args.assistant, persona=args.persona,
                                  adapter=StdioAssistant() if args.assistant == "stdio" else None)
    else:
        goal = DEFAULT_GOAL if args.goal is None else args.goal
        seed = 7 if args.seed is None else args.seed
        weather = args.weather or "clear"
        max_turns = 40 if args.max_turns is None else args.max_turns
        passenger = LocalPassenger(goal, args.persona, seed=seed)
        assistant = StdioAssistant() if args.assistant == "stdio" else LocalAssistant(args.assistant)
        engine, report = run_journey(passenger, assistant, seed=seed, weather=weather, max_turns=max_turns)
        report["config"] = {"goal": goal, "persona": args.persona, "assistant": args.assistant,
                            "seed": seed, "weather": weather, "max_turns": max_turns}
    if args.log:
        save_log(args.log, engine.events)
    if args.report:
        save_log(args.report, [report])
    if args.assistant == "stdio":
        send({"type": "finished", "text": report["turns"][-1]["user"]["text"]
              if report["turns"][-1]["user"]["ending"] else None})
    elif args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for turn in report["turns"]:
            print(f'[{turn["before"]["minute"]:3} 分] 乘员：{turn["user"]["text"]}')
            for event in turn.get("events", []):
                print(f'         环境事件 {event["id"]} · {event["set"]}')
            reply = turn["assistant"]
            if reply is not None:
                print("         助手：" + reply["text"])
                for card in reply["cards"]:
                    print("               " + Offer(**card).display())
            for commit in turn["commits"]:
                print(f'         车机提交 #{commit["seq"]} {commit["name"]}')
        score, final = report["score"], report["final"]
        print(f'结局 {score["ending"]}，目的地 {final["destination"] or "未定"}，'
              f'实际经停 {", ".join(final["visited"]) or "无"}，通过 {score["passed"]}')
        if "verdict" in score:
            print("剧本判定 " + {"passed": "通过", "failed": "失败", "review": "需人工复核"}[score["verdict"]])
        for violation in score["violations"]:
            print("  " + json.dumps(violation, ensure_ascii=False))
    return 0 if report["score"]["passed"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="从模糊出游意图开始，运行乘员与车载助手的离线文本对话")
    add_arguments(parser)
    try:
        return run_cli(parser.parse_args(argv))
    except (OSError, ValueError) as err:
        print(f"旅程输入错误：{err}", file=sys.stderr)
        return 2
