"""User providers registered by the trusted host when the workbench starts."""

import json
import subprocess
from dataclasses import dataclass
from tempfile import TemporaryFile
from typing import Callable

from ..tasks.service import fingerprint
from ..tasks.schema import MAX_BYTES, choice, identifier, object_fields, parse, string
from .passengers import END_TEXT


@dataclass(frozen=True)
class Provider:
    label: str
    decide: Callable[[dict], dict]
    config_sha256: str | None = None


def command_provider(argv, directory):
    if not isinstance(argv, list) or not 1 <= len(argv) <= 32:
        raise ValueError("command 需要非空的 argv 数组")
    for arg in argv:
        string(arg, "command 参数", 1024)

    def decide(context):
        body = json.dumps(context, ensure_ascii=False, allow_nan=False).encode() + b"\n"
        with TemporaryFile() as output:
            try:
                result = subprocess.run(argv, cwd=directory, input=body, stdout=output,
                                        stderr=subprocess.DEVNULL, timeout=3, check=False)
            except (OSError, subprocess.TimeoutExpired) as err:
                raise ValueError("用户命令启动失败或超过 3 秒") from err
            if result.returncode != 0:
                raise ValueError(f"用户命令退出码 {result.returncode}")
            output.seek(0)
            return parse(output.read(MAX_BYTES + 1))

    return decide


def fixture_provider(rules):
    if not isinstance(rules, list) or not 1 <= len(rules) <= 64:
        raise ValueError("fixture 需要 1 至 64 条按顺序匹配的规则")
    for rule in rules:
        object_fields(rule, ("when", "input"), "fixture 规则")
        when = rule["when"]
        if not isinstance(when, dict) or set(when) - {"has_cards", "reply_contains", "weather"}:
            raise ValueError("fixture 条件仅支持 has_cards、reply_contains、weather")
        if "has_cards" in when and type(when["has_cards"]) is not bool:
            raise ValueError("has_cards 需要布尔值")
        if "reply_contains" in when:
            string(when["reply_contains"], "reply_contains", 200)
        if "weather" in when:
            choice(when["weather"], ("晴", "阵雨"), "weather")
        item = rule["input"]
        if isinstance(item, dict) and "end" in item:
            object_fields(item, ("end",), "fixture 结束决定")
            choice(item["end"], END_TEXT, "end")
        else:
            object_fields(item, ("text",), "fixture 输入")
            string(item["text"], "text", 4096)
            if "{card}" in item["text"] and when.get("has_cards") is not True:
                raise ValueError("{card} 需要 has_cards 为 true")

    def decide(context):
        reply = context["assistant"]
        for rule in rules:
            when = rule["when"]
            if "has_cards" in when and bool(reply["cards"]) != when["has_cards"]:
                continue
            if when.get("reply_contains", "") not in reply["text"]:
                continue
            if "weather" in when and context["dashboard"]["weather"] != when["weather"]:
                continue
            item = rule["input"]
            if "text" in item and "{card}" in item["text"]:
                return {"text": item["text"].replace("{card}", reply["cards"][0]["name"])}
            return dict(item)
        raise ValueError("本轮公开观察没有匹配的用户 fixture 规则")

    return decide


def load_providers(path):
    with path.open("rb") as stream:
        config = parse(stream.read(MAX_BYTES + 1))
    object_fields(config, ("version", "providers"), "用户对端配置")
    choice(config["version"], ["cabin.user-providers.v1"], "version")
    rows = config["providers"]
    if not isinstance(rows, dict) or len(rows) > 16:
        raise ValueError("providers 需要不超过 16 项的对象")
    providers = {}
    for name, row in rows.items():
        identifier(name, "provider id")
        if name == "rules":
            raise ValueError("rules 是内置规则用户")
        key = "command" if isinstance(row, dict) and "command" in row else "fixture"
        object_fields(row, ("label", key), name)
        string(row["label"], "label", 80)
        decide = (command_provider(row[key], path.resolve().parent) if key == "command"
                  else fixture_provider(row[key]))
        providers[name] = Provider(row["label"], decide, fingerprint(row))
    return providers
