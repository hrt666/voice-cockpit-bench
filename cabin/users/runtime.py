"""run_user(request) is the common workbench and module 5 entry point."""

import base64
from copy import deepcopy
from io import BytesIO

from ..audio.config import read_config
from ..audio.fixtures import CLIP_SHA
from ..audio.pcm import describe, read_wav
from ..audio.runner import run_audio
from ..tasks.schema import choice, object_fields, validate
from ..tasks.service import fingerprint, rule_passenger, run_task
from .passengers import DynamicPassenger, HumanPassenger
from .spec import AUDIO_DIR, MAX_WAV_BYTES, validate_user

SNAPSHOT_VERSION = "cabin.user-run.v1"
# Also fits 200 text turns of up to 4096 characters in escaped JSON.
MAX_REQUEST_BYTES = 10 * 1024 * 1024


def uploaded_pcm(value):
    if not isinstance(value, str) or not 0 < len(value) <= 4 * ((MAX_WAV_BYTES + 2) // 3):
        raise ValueError("上传 WAV 为空或超出大小限制")
    try:
        data = base64.b64decode(value, validate=True)
    except ValueError as err:
        raise ValueError("wav_base64 不是有效的 Base64") from err
    if len(data) > MAX_WAV_BYTES:
        raise ValueError("上传 WAV 超出大小限制")
    return read_wav(BytesIO(data))


def recording_info(pcm):
    info = describe(pcm)
    available = info["sha256_pcm"] == CLIP_SHA
    return {**info, "available": available,
            "reason": "" if available else "本地音频助手夹具只识别随仓库提供的设温录音，此 PCM 未注册。"}


def run_pcm(config, pcm, seat, *, observe=None):
    """Execute a registered audio configuration on already resolved module-4 input."""
    choice(seat, ("driver", "passenger", "unknown"), "seat")
    info = recording_info(pcm)
    if not info["available"]:
        raise ValueError(info["reason"])
    return {"status": "completed", "seat": seat, "recording": info,
            "report": run_audio(config, pcm, seat=seat, observe=observe)}


def run_recording(request, user):
    fields = ["user", "assistant"]
    if "seat" in request:
        fields.append("seat")
    upload = user["clip"] == "upload"
    if upload:
        fields.append("wav_base64")
    object_fields(request, fields, "固定录音运行（单段 PCM）")
    seat = request.get("seat", "driver")
    choice(seat, ("driver", "passenger", "unknown"), "seat")
    pcm = uploaded_pcm(request["wav_base64"]) if upload else read_wav(AUDIO_DIR / "set-temperature.wav")
    config = read_config(AUDIO_DIR / (request["assistant"] + ".json"))
    return run_pcm(config, pcm, seat)


def run_user(request, *, providers=None, observer=None):
    """Return a JSON-serializable snapshot; a human run resumes from its input prefix."""
    providers = providers or {}
    if not isinstance(request, dict):
        raise ValueError("运行配置需要对象")
    assistant = request.get("assistant")
    user = validate_user(request.get("user"), assistant, providers)
    mode = user["mode"]
    snapshot = {"version": SNAPSHOT_VERSION, "user": user, "assistant": assistant, "script_sha256": None}
    if mode == "recording":
        return {**snapshot, **run_recording(request, user)}

    fields = ["user", "assistant", "script"]
    if mode == "human" and "inputs" in request:
        fields.append("inputs")
    object_fields(request, fields, "文本用户运行")
    script = validate(request["script"])
    snapshot["script_sha256"] = fingerprint(script)
    if mode == "human":
        inputs = request.get("inputs", [])
        if not isinstance(inputs, list) or len(inputs) > script["max_turns"]:
            raise ValueError("真人 inputs 需要列表，长度不得超过剧本轮数")
        passenger = HumanPassenger(inputs)
        _, report = run_task(script, assistant=assistant, passenger=passenger, persona=None, source="human",
                             observer=observer)
        if passenger.used != len(inputs):
            raise ValueError("真人输入在结束决定之后还有话轮")
        snapshot.update(inputs=deepcopy(inputs), observation=passenger.observation)
        if report is None:
            snapshot["script"] = deepcopy(script)
    else:
        provider = user["provider"]
        passenger = DynamicPassenger(script, user,
                                     rules=rule_passenger(script, user["preferences"]) if provider == "rules" else None,
                                     provider=providers.get(provider))
        _, report = run_task(script, assistant=assistant, passenger=passenger, persona=user["preferences"],
                             observer=observer)
    snapshot.update(status="completed" if report is not None else "awaiting_input", report=report)
    return snapshot
