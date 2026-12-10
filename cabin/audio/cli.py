"""CLI for single-clip assistant comparisons and a segmented playback fixture."""

import sys
from pathlib import Path

from ..__main__ import save_log
from .config import ROLES, read_config
from .pcm import describe, read_wav
from .runner import run_audio


def add_arguments(parser):
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", type=Path, action="append",
                        help="助手 JSON 配置，每个 --config 从同一初始车况运行一次")
    source.add_argument("--playback-fixture", choices=("task-08",), help="实验性分段消费与续播验证")
    parser.add_argument("--interrupt-after-samples", type=int, help="夹具消费多少个样本后打断，默认 1440")
    parser.add_argument("--input", type=Path, help="助手配置共用的 16 kHz 单声道 PCM16 WAV")
    parser.add_argument("--seat", choices=("driver", "passenger", "unknown"),
                        help="宿主提供的可信座位，默认 driver")
    parser.add_argument("--report", type=Path, help="保存当前模式的 PCM、事件时间线和验证证据 JSON")


def run_cli(args):
    try:
        if args.playback_fixture:
            if args.input is not None or args.seat is not None:
                raise ValueError("播放夹具只接收 --interrupt-after-samples 及 --report")
            from .playback_fixture import run_fixture
            report = (run_fixture() if args.interrupt_after_samples is None
                      else run_fixture(args.interrupt_after_samples))
            if args.report:
                save_log(args.report, [report])
            ack = next(e for e in report["timeline"] if e["kind"] == "playback.interrupt_ack")
            cursor = ack["remaining_cursor"]
            print(f'合成 PCM 夹具  已消费 {cursor["consumed_samples"]} 样本，暂停确认时剩余 '
                  f'{ack["remaining_samples"]} 样本。下一位置为段 {cursor["segment_index"]}、偏移 '
                  f'{cursor["sample_offset"]}（均从 0 开始）。')
            print(f'“这个片子” → {report["reference"]["title"] or "尚无完整片名"}。'
                  f'续播后累计消费 {report["consumed_pcm"]["samples"]} 样本。')
            return 0
        if args.input is None or args.interrupt_after_samples is not None:
            raise ValueError("助手配置需要 --input，--interrupt-after-samples 只适用于播放夹具")
        seat = args.seat or "driver"
        configs = [read_config(path) for path in args.config]
        if len({config["id"] for config in configs}) != len(configs):
            raise ValueError("同一次运行的配置 id 须唯一")
        if args.report and args.report.resolve() in {p.resolve() for p in [args.input, *args.config]}:
            raise ValueError("报告须与输入 WAV 及配置使用不同路径")
        pcm = read_wav(args.input)
        runs = [run_audio(config, pcm, seat=seat) for config in configs]
        if args.report:
            save_log(args.report, [{"schema": "cabin.audio.v1", "clock": "event_order",
                                    "input_audio": describe(pcm), "seat": seat, "runs": runs}])
    except (OSError, ValueError) as err:
        print(f"音频实验输入输出错误：{err}", file=sys.stderr)
        return 2

    uses_stdio = any(c[role] == "stdio" for c in configs for role in ROLES[c["mode"]])
    stream = sys.stderr if uses_stdio else sys.stdout
    input_event = runs[0]["timeline"][0]
    print(f'输入 {input_event["source"]}  PCM SHA-256 {input_event["sha256_pcm"]}', file=stream)
    for run in runs:
        config, audio = run["config"], run["output_audio"]
        climate = run["final_state"]["climate"]
        print(f'{config["id"]} ({config["mode"]})  {run["score"]["status"]}  '
              f'提交 {len(run["commits"])} 次  主驾 {climate["driver"]} °C / 副驾 {climate["passenger"]} °C  '
              f'输出 {audio["chunks"]} 块 {audio["source"]} {audio["sha256_pcm"][:12]}', file=stream)
        if run["error"]:
            print(f'适配器错误：{run["error"]}', file=sys.stderr)
    if any(run["status"] == "error" for run in runs):
        return 2
    return 0 if all(run["score"]["status"] == "matched" for run in runs) else 1
