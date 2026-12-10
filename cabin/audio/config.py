"""Validate the closed, versioned assistant configuration before starting a run."""

import json
import re

from ..__main__ import reject_constant
from .fixtures import FIXTURES

ASSISTANT_ID_PATTERN = r"[a-z0-9][a-z0-9_-]{0,63}"
ASSISTANT_ID_ERROR = "id 需要 1 至 64 个小写字母、数字、连字符或下划线，以字母或数字开始"
ROLES = {"cascade": ("asr", "llm", "tts"), "native": ("a2a",)}


def load_object(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"重复的 JSON 字段 {key}")
            result[key] = value
        return result

    value = json.loads(raw, object_pairs_hook=unique, parse_constant=reject_constant)
    if not isinstance(value, dict):
        raise ValueError("需要一个 JSON 对象")
    return value


def validate_config(config):
    if not isinstance(config, dict):
        raise ValueError("助手配置需要对象")
    if type(config.get("version")) is not int or config["version"] != 1:
        raise ValueError("配置需要 version 1")
    name = config.get("id")
    if not isinstance(name, str) or not re.fullmatch(ASSISTANT_ID_PATTERN, name):
        raise ValueError(ASSISTANT_ID_ERROR)
    mode = config.get("mode")
    if not isinstance(mode, str) or mode not in ROLES:
        raise ValueError("mode 须为 cascade 或 native")
    roles = ROLES[mode]
    if set(config) != {"version", "id", "mode", *roles}:
        raise ValueError(f"{mode} 配置只接收 version、id、mode 及 {'、'.join(roles)}")
    for role in roles:
        adapter = config[role]
        if not isinstance(adapter, str) or (adapter != "stdio" and adapter not in FIXTURES[role]):
            raise ValueError(f"{role} 适配器无效，可选 {', '.join([*FIXTURES[role], 'stdio'])}")
    return config


def read_config(path):
    try:
        return validate_config(load_object(path.read_text(encoding="utf-8")))
    except ValueError as err:
        raise ValueError(f"{path}：{err}") from err
