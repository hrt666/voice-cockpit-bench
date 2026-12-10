"""One PCM format on the adapter boundary. WAV is only the input container."""

import base64
import hashlib
import wave
from os import PathLike
from struct import error as StructError

RATE = 16_000
FORMAT = {"encoding": "pcm_s16le", "sample_rate_hz": RATE, "channels": 1}
MAX_SAMPLES = 30 * RATE
MAX_CHUNK_BYTES = 65_536


def read_wav(path):
    """Read the same WAV contract from a path or an uploaded binary stream."""
    try:
        with wave.open(str(path) if isinstance(path, PathLike) else path, "rb") as source:
            if (source.getnchannels(), source.getsampwidth(), source.getframerate(),
                    source.getcomptype()) != (1, 2, RATE, "NONE"):
                raise ValueError("输入须为 16 kHz 单声道 16 位 PCM WAV")
            frames = source.getnframes()
            if not 0 < frames <= MAX_SAMPLES:
                raise ValueError("输入 WAV 须含 1 个样本至 30 秒音频")
            raw = source.readframes(frames + 1)
            if len(raw) != frames * 2:
                raise ValueError("输入 WAV 的 PCM 数据不完整")
            return raw
    except (EOFError, wave.Error, StructError) as err:
        raise ValueError("无效的 PCM WAV") from err


def describe(pcm):
    return {**FORMAT, "samples": len(pcm) // 2, "sha256_pcm": hashlib.sha256(pcm).hexdigest()}


def encode(pcm):
    return base64.b64encode(pcm).decode("ascii")
