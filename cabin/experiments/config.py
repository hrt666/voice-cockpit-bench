"""Resolve a bounded matrix into data-only snapshots before starting any runner."""

import re
from copy import deepcopy
from hashlib import sha256
from io import BytesIO

from ..__main__ import compact
from ..audio.config import ASSISTANT_ID_ERROR, ASSISTANT_ID_PATTERN, ROLES, read_config, validate_config
from ..audio.fixtures import FIXTURES
from ..audio.pcm import read_wav
from ..interaction.assistant import PRESETS as INTERACTION_PRESETS
from ..tasks import service as tasks
from ..tasks.schema import ENDINGS, choice, integer, object_fields, string, validate
from ..users.runtime import recording_info
from ..users.spec import AUDIO_ASSISTANTS, AUDIO_DIR, MAX_WAV_BYTES, VERSION, user_catalog, validate_user

MAX_ARMS = 8
DUPLICATE_ASSISTANT_ID = "同批助手的 id 必须唯一"
FIXTURE = AUDIO_DIR / "set-temperature.wav"
CREDENTIAL = re.compile(
    r"\b(?:sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}|"
    r"Bearer\s+[A-Za-z0-9._~+/-]{8,}|(?:api[_-]?key|access[_-]?token)\s*[=:]\s*[^\s,;]+)"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----", re.IGNORECASE)

AUDIO_SCENE = {"id": "own_zone_20c", "title": "当前座位设为 20 °C", "kind": "audio", "script": None}


def recording(wav, source):
    pcm = read_wav(BytesIO(wav))
    digest = sha256(wav).hexdigest()
    info = {**recording_info(pcm), "sha256_wav": digest, "bytes_wav": len(wav), "source": source,
            "id": "set-temperature" if source == "fixture" else digest}
    return info, pcm


def register_wav(store, wav):
    if not 0 < len(wav) <= MAX_WAV_BYTES:
        raise ValueError(f"WAV 文件上限为 {MAX_WAV_BYTES} 字节")
    info, _ = recording(wav, "upload")
    store.add_recording(info, wav)
    return info


def catalog(store, providers=None):
    task_catalog = tasks.catalog()
    builtin, _ = recording(FIXTURE.read_bytes(), "fixture")
    recordings = store.recordings()
    for index, item in enumerate(recordings):
        if "available" not in item:
            recordings[index], _ = recording(store.wav(item["id"]), "upload")
    return {"max_arms": MAX_ARMS, "audio_scene": AUDIO_SCENE, "tasks": task_catalog["examples"],
            "assistant_ids": {"pattern": ASSISTANT_ID_PATTERN, "format_error": ASSISTANT_ID_ERROR,
                              "duplicate_error": DUPLICATE_ASSISTANT_ID},
            "text_assistants": task_catalog["assistant_presets"], "default_persona": task_catalog["default_persona"],
            "interaction_assistants": INTERACTION_PRESETS,
            "adapters": {role: list(options) for role, options in FIXTURES.items()},
            "audio_presets": {name: read_config(AUDIO_DIR / (name + ".json")) for name in AUDIO_ASSISTANTS},
            "recordings": [builtin, *recordings], "users": user_catalog(providers or {})}


def resolve_assistant(value, family, text_model=None):
    if not isinstance(value, dict):
        raise ValueError("被测助手需要配置对象")
    if family == "task":
        if value.get("mode") != "text":
            raise ValueError("任务剧本需要文本助手；级联与 A2A 需要固定 WAV 音频场景")
        object_fields(value, ("mode", "id"), "文本助手")
        choice(value["id"], [*tasks.PRESETS, text_model] if text_model else tasks.PRESETS, "文本助手")
    else:
        if value.get("mode") not in ("cascade", "native"):
            raise ValueError("固定 WAV 场景需要级联或原生 A2A，无法运行文本助手")
        validate_config(value)
        if any(value[role] == "stdio" for role in ROLES[value["mode"]]):
            raise ValueError("工作台只运行已注册的本地夹具；stdio 需要独立协议对端")
    return deepcopy(value)


def text_input(selected, script, assistant, providers, text_model=None):
    mode = selected.get("mode")
    if mode == "dynamic":
        if "spec" in selected:
            object_fields(selected, ("mode", "seed", "spec"), "动态用户")
            spec = selected["spec"]
        else:
            # Requests saved with the early experiment contract still select the rules user.
            object_fields(selected, ("mode", "seed", "persona"), "动态用户")
            spec = {"version": VERSION, "channel": "text", "mode": mode, "preferences": selected["persona"]}
        integer(selected["seed"], 0, 2147483647, "用户种子")
        user = {"mode": mode, "seed": selected["seed"]}
    elif mode == "human":
        object_fields(selected, ("mode", "spec", "inputs"), "真人输入")
        items = selected["inputs"]
        if not isinstance(items, list) or not 1 <= len(items) <= script["max_turns"]:
            raise ValueError("请先在用户工作台完成真人会话，再将输入带入实验")
        for index, item in enumerate(items):
            if isinstance(item, dict) and "end" in item:
                object_fields(item, ("end",), "结束决定")
                choice(item["end"], ENDINGS, "end")
                if index != len(items) - 1:
                    raise ValueError("真人结束决定之后不能再有话轮")
            else:
                object_fields(item, ("text",), "真人输入")
                string(item["text"], "text", 4096)
        if "end" not in items[-1] and len(items) < script["max_turns"]:
            raise ValueError("真人会话仍等待输入，请在用户工作台结束后带入实验")
        spec = selected["spec"]
        user = {"mode": mode, "inputs": deepcopy(items)}
    else:
        raise ValueError("任务剧本需要动态文本乘员或已完成的真人输入")
    validated = validate_user(spec, assistant["id"], providers, text_model=text_model)
    if validated["mode"] != mode:
        raise ValueError("所选输入与用户 spec 的模式不符")
    user["spec"] = validated
    if mode == "dynamic" and validated["provider"] != "rules":
        user["provider_config_sha256"] = providers[validated["provider"]].config_sha256
    resolved = deepcopy(script)
    if mode == "dynamic":
        resolved["environment"]["seed"] = user["seed"]
    return {"kind": "task", "id": script["id"], "title": script["title"], "script": resolved}, user, None


def audio_input(selected, recordings, store):
    if selected.get("mode") != "fixed_wav":
        raise ValueError("音频场景需要已固定的 WAV 种子")
    object_fields(selected, ("mode", "seat", "recording_id"), "固定录音")
    choice(selected["seat"], ("driver", "passenger", "unknown"), "座位")
    key = selected["recording_id"]
    if not isinstance(key, str) or (key != "set-temperature" and not re.fullmatch("[0-9a-f]{64}", key)):
        raise ValueError("录音种子标识无效")
    builtin = key == "set-temperature"
    if key not in recordings:
        wav = FIXTURE.read_bytes() if builtin else store.wav(key)
        recordings[key] = recording(wav, "fixture" if builtin else "upload")
    info, pcm = recordings[key]
    if not info["available"]:
        raise ValueError(info["reason"])
    spec = validate_user({"version": VERSION, "mode": "recording", "channel": "audio",
                          "clip": "set-temperature" if builtin else "upload"}, "cascade", {})
    return AUDIO_SCENE, {**selected, "recording": info, "spec": spec}, pcm


def validate_request(request):
    object_fields(request, ("request_id", "scenario", "assistants", "inputs"), "实验请求")
    if CREDENTIAL.search(compact(request)):
        raise ValueError("实验配置中包含凭据，请移除后重试")
    if not isinstance(request["request_id"], str) or not re.fullmatch("[0-9a-f]{32}", request["request_id"]):
        raise ValueError("request_id 需要 32 位小写十六进制标识")
    return request["request_id"]


def prepare(request, store, providers, *, text_model=None):
    assistants, inputs = request["assistants"], request["inputs"]
    if not isinstance(assistants, list) or not isinstance(inputs, list) or not 1 <= len(assistants) * len(inputs) <= MAX_ARMS:
        raise ValueError(f"每次需要 1 至 {MAX_ARMS} 组助手 × 输入组合")
    scene = request["scenario"]
    if not isinstance(scene, dict):
        raise ValueError("场景需要对象")
    family = scene.get("kind")
    if family == "task":
        object_fields(scene, ("kind", "script"), "任务场景")
        script = validate(scene["script"])
    elif family == "audio":
        object_fields(scene, ("kind", "id"), "音频场景")
        choice(scene["id"], [AUDIO_SCENE["id"]], "音频场景")
    else:
        raise ValueError("场景需要选择 task 或 audio")
    interactive = family == "task" and "interaction" in script
    if text_model and not interactive:
        raise ValueError("模型工具选择需要交互剧本")
    arms = [resolve_assistant(a, family, text_model) for a in assistants]
    if interactive and any(a["id"] not in INTERACTION_PRESETS and a["id"] != text_model for a in arms):
        raise ValueError("交互场景需要选择本机交互助手或对应反例")
    if len({a["id"] for a in arms}) != len(arms):
        raise ValueError(DUPLICATE_ASSISTANT_ID)
    if len({tasks.fingerprint(v) for v in inputs}) != len(inputs):
        raise ValueError("存在重复的输入条件")
    recordings = {}
    configs = []
    for selected in inputs:
        if not isinstance(selected, dict):
            raise ValueError("用户输入需要配置对象")
        if family == "task":
            if interactive and selected.get("mode") != "dynamic":
                raise ValueError("交互场景目前只支持合成动态文本乘员")
            scenario, user, pcm = text_input(selected, script, arms[0], providers, text_model)
            if interactive and user["spec"]["provider"] != "rules":
                raise ValueError("交互场景目前只支持可复现的本地规则乘员")
        else:
            scenario, user, pcm = audio_input(selected, recordings, store)
        for assistant in arms:
            configs.append(({"scenario": scenario, "user": user, "assistant": assistant}, pcm))
    return configs
