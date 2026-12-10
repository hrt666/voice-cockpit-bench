"""Stage conversations. Only the host executes tools and accepts output PCM."""

import base64
import sys
from contextlib import closing

from ..engine import checked_text
from ..journey.assistant import send
from .config import load_object
from .fixtures import FIXTURES
from .pcm import MAX_CHUNK_BYTES, encode


def fields(message, *names):
    if set(message) != {"type", *names}:
        raise ValueError(f"{message.get('type')} 消息字段无效，需要 {', '.join(('type', *names))}")


def stdio_stage(run_id, stage, start):
    header = {"v": 1, "run": run_id, "stage": stage}
    payload = dict(start)
    if "pcm" in payload:
        payload["pcm_b64"] = encode(payload.pop("pcm"))
    send({**header, "type": "start", **payload})
    while True:
        line = sys.stdin.readline(131_073)
        if not line or not line.endswith("\n") or len(line) > 131_072:
            raise ValueError(f"{stage} 通道提前结束或消息过长")
        message = load_object(line)
        if (type(message.get("v")) is not int or
                any(message.pop(key, None) != value for key, value in header.items())):
            raise ValueError(f"通道消息与当前运行 {run_id} 的 {stage} 阶段不符")
        if message.get("type") == "audio":
            fields(message, "pcm_b64")
            encoded = message.pop("pcm_b64")
            if not isinstance(encoded, str):
                raise ValueError("pcm_b64 须为 Base64 字符串")
            message["pcm"] = base64.b64decode(encoded, validate=True)
        reply = yield message
        if reply is not None:
            send({**header, **reply})


def run_stage(role, config, start, call, record, output):
    adapter = config[role]
    peer = (stdio_stage(config["id"], role, start) if adapter == "stdio"
            else FIXTURES[role][adapter](start))
    sent_audio = False
    response = None
    with closing(peer):
        for _ in range(512):
            try:
                message = peer.send(response)
            except StopIteration as err:
                raise ValueError(f"{role} 在终帧之前结束") from err
            response = None
            kind = message.get("type")
            if role in ("llm", "a2a") and kind == "tool":
                fields(message, "name", "args")
                name = checked_text(message["name"], "工具名称")
                if not isinstance(message["args"], dict):
                    raise ValueError("工具 args 须为对象")
                response = {"type": "receipt", "result": call(name, message["args"])}
            elif role == "asr" and kind == "transcript":
                fields(message, "text")
                text = checked_text(message["text"], "转写", 4096)
                record("asr.transcript", stage=role, adapter=adapter, text=text)
                return text
            elif role == "llm" and kind == "reply":
                fields(message, "text", "claimed_completion")
                text = checked_text(message["text"], "回复", 4096)
                if type(message["claimed_completion"]) is not bool:
                    raise ValueError("claimed_completion 须为布尔值")
                record("assistant.reply", stage=role, text=text)
                if message["claimed_completion"]:
                    record("assistant.claim", stage=role, text=text)
                return text
            elif role == "a2a" and kind == "claim":
                fields(message, "text")
                record("assistant.claim", stage=role, text=checked_text(message["text"], "完成声明", 4096))
            elif role in ("tts", "a2a") and kind == "audio":
                fields(message, "pcm")
                pcm = message["pcm"]
                if not isinstance(pcm, bytes) or not 0 < len(pcm) <= MAX_CHUNK_BYTES or len(pcm) % 2:
                    raise ValueError("输出块须为非空、样本完整、最多 65536 字节的 PCM")
                output(pcm)
                sent_audio = True
            elif role in ("tts", "a2a") and kind == "done":
                fields(message)
                if not sent_audio:
                    raise ValueError(f"{role} 结束前缺少输出音频")
                return
            else:
                raise ValueError(f"{role} 不接受 {kind!r} 消息")
    raise ValueError(f"{role} 超过单阶段 512 帧上限")
