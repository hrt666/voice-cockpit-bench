"""Command-line entry point for the offline cabin simulator."""

import argparse
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path


DEMO_TITLES = {
    "navigation": "导航改口：查询、已生效的错目的地、最终纠正",
    "climate": "双区空调：副驾手调、主驾工具请求、未知身份",
    "timeout": "工具超时：未提交、已提交但回执丢失、同一请求重试",
}


def compact(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def reject_constant(value):
    raise ValueError(f"JSON 不支持数值 {value}")


def records(path):
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line, parse_constant=reject_constant)
                if not isinstance(item, dict):
                    raise ValueError("每行应为一个 JSON 对象")
            except ValueError as err:
                raise ValueError(f"{path} 第 {number} 行：{err}") from err
            yield number, item


def save_log(path, events):
    # A failed write must leave any previous complete log intact.
    stream = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    )
    temp_path = Path(stream.name)
    try:
        with stream:
            for event in events:
                stream.write(compact(event) + "\n")
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def run_actions(actions, label, log):
    from .engine import Engine

    engine = Engine()
    print(label)
    for number, action in actions:
        start = engine.sequence
        print(f"\n[{number}] 输入 {compact(action)}")
        try:
            result = engine.apply(action)
        except ValueError as err:
            raise ValueError(f"{label} 第 {number} 项：{err}") from err
        reply_label = "工具返回" if action.get("op") == "tool" else "环境返回"
        print(f"  {reply_label} {compact(result)}")
        for row in engine.events_since(start):
            if row["kind"].startswith("tool."):
                print(
                    f'  [评测日志 #{row["seq"]} t={row["tick"]}] '
                    f'{row["kind"]} {compact(row["data"])}'
                )
    print(f"\n最终公开状态 {compact(engine.observe())}")
    print(f"事件数 {engine.sequence}")
    if log is not None:
        save_log(log, engine.events)
        print(f"完整评测日志 {log}")


def replay(path):
    from .engine import Engine

    rows = [row for _, row in records(path)]
    engine = Engine.replay(rows)
    kinds = Counter(row["kind"] for row in rows)
    print(f"重放验证通过，共 {engine.sequence} 个事件")
    print(f"事件计数 {compact(dict(sorted(kinds.items())))}")
    print(f"最终公开状态 {compact(engine.observe())}")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m cabin", description="离线车机模拟器 · 状态、工具与可重放事件"
    )
    subs = parser.add_subparsers(dest="command", required=True, title="命令")
    from .journey.cli import add_arguments
    add_arguments(subs.add_parser("journey", help="动态乘员与车载助手的多轮旅程"))
    from .audio.cli import add_arguments as add_audio_arguments
    add_audio_arguments(subs.add_parser("audio", help="用固定 WAV 验证被测助手接入配置"))
    demo = subs.add_parser("demo", help="运行内置演示，显示工具返回与评测日志")
    demo.add_argument("scenario", choices=DEMO_TITLES, help="导航改口 / 双区空调 / 超时重试")
    script = subs.add_parser("run", help="按顺序执行 UTF-8 JSONL 动作脚本")
    script.add_argument("script", type=Path, help="每行一个动作，允许空行")
    for command in (demo, script):
        command.add_argument("--log", type=Path, metavar="PATH", help="保存完整事件日志（JSONL）")
    verify = subs.add_parser("replay", help="重放并逐事件验证完整日志")
    verify.add_argument("log", type=Path, help="demo 或 run 写出的 JSONL 文件")
    subs.add_parser("tools", help="输出公开工具的 JSON 定义")
    serve = subs.add_parser("serve", help="启动仅在本机监听的中控预览")
    serve.add_argument("--port", default=8765, type=int, help="本地端口，默认 8765")
    serve.add_argument("--user-config", type=Path, help="从本地配置注册模拟用户命令或 fixture")
    serve.add_argument("--runs-dir", type=Path, default=Path("runs"), help="实验报告与录音种子的本机目录")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "journey":
            from .journey.cli import run_cli
            return run_cli(args)
        if args.command == "audio":
            from .audio.cli import run_cli as run_audio
            return run_audio(args)
        if args.command == "demo":
            from .scenarios import SCENARIOS

            run_actions(
                enumerate(SCENARIOS[args.scenario], 1), DEMO_TITLES[args.scenario], args.log
            )
        elif args.command == "run":
            if args.log is not None and args.script.resolve() == args.log.resolve():
                raise ValueError("脚本与输出日志必须使用不同路径")
            run_actions(records(args.script), str(args.script), args.log)
        elif args.command == "replay":
            replay(args.log)
        elif args.command == "tools":
            from .domain import TOOLS

            print(json.dumps(TOOLS, ensure_ascii=False, indent=2))
        elif args.command == "serve":
            if not 0 <= args.port <= 65535:
                parser.error("--port 必须在 0 至 65535 之间")
            from .preview import serve

            serve(args.port, user_config=args.user_config, runs_dir=args.runs_dir)
    except (OSError, ValueError) as err:
        print(f"错误：{err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
