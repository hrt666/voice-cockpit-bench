"""Mode and assistant capabilities shared by the workbench and run validation."""

from pathlib import Path

from ..audio.pcm import MAX_SAMPLES
from ..journey.passenger import DEFAULT_PERSONA
from ..tasks.schema import choice, object_fields, string
from ..tasks.service import PRESETS
from .passengers import RULE_STYLE_KEYWORDS

# Allow WAV metadata as well as the bounded PCM body.
MAX_WAV_BYTES = MAX_SAMPLES * 2 + 65536
VERSION = "cabin.user.v1"
DEFAULT_STYLE = "自然表达。"
AUDIO_DIR = Path(__file__).resolve().parents[2] / "examples" / "assistants"
MODES = {
    "dynamic": {"label": "动态 Agent 用户", "channel": "text"},
    "human": {"label": "真人逐轮输入", "channel": "text"},
    "recording": {"label": "固定录音", "channel": "audio"},
}
CHANNELS = {"text": "文本", "audio": "音频"}
AUDIO_ASSISTANTS = {"cascade": "级联 · 低音夹具", "cascade-high": "级联 · 高音夹具",
                    "native": "原生 PCM 夹具"}
ASSISTANTS = {**{key: {"label": label, "channel": "text"} for key, label in PRESETS.items()},
              **{key: {"label": label, "channel": "audio"} for key, label in AUDIO_ASSISTANTS.items()}}


def user_catalog(providers):
    return {"version": VERSION, "modes": MODES, "channels": CHANNELS, "assistants": ASSISTANTS,
            "providers": {"rules": "可复现规则", **{k: v.label for k, v in providers.items()}},
            "rule_style_keywords": RULE_STYLE_KEYWORDS,
            "default_style": DEFAULT_STYLE, "default_preferences": DEFAULT_PERSONA, "max_wav_bytes": MAX_WAV_BYTES}


def validate_user(raw, assistant, providers, *, text_model=None):
    if not isinstance(raw, dict):
        raise ValueError("user 需要对象")
    choice(raw.get("version"), [VERSION], "user.version")
    mode = raw.get("mode")
    choice(mode, MODES, "user.mode")
    channel = MODES[mode]["channel"]
    if raw.get("channel") != channel:
        raise ValueError(f"{MODES[mode]['label']}只支持{CHANNELS[channel]}输入")
    capabilities = {**ASSISTANTS, text_model: {"label": "OpenAI", "channel": "text"}} if text_model else ASSISTANTS
    choice(assistant, capabilities, "assistant")
    if capabilities[assistant]["channel"] != channel:
        raise ValueError(f"{capabilities[assistant]['label']}不能接收{CHANNELS[channel]}输入")
    user = dict(raw)
    fields = ["version", "mode", "channel"]
    if mode == "dynamic":
        defaults = {"provider": "rules", "style": DEFAULT_STYLE, "preferences": DEFAULT_PERSONA}
        user = {**defaults, **raw}
        fields.extend(defaults)
        choice(user["provider"], ["rules", *providers], "user.provider")
        string(user["preferences"], "user.preferences")
        string(user["style"], "user.style", 160)
        if len(user["style"].splitlines()) != 1:
            raise ValueError("user.style 需要单行风格描述")
    if mode == "recording":
        fields.append("clip")
        choice(user.get("clip"), ("set-temperature", "upload"), "user.clip")
    object_fields(user, fields, "user")
    return user
