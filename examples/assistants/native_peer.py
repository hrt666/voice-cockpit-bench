"""External A2A protocol example. Echo the synthetic clip after the simulator receipt."""

import argparse
import base64
import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CLIP_SHA = "505b4ce81ae7365ad34b6990908c8dbae23004b3b5f37a5bfd90a6fc8835d26c"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    command = [sys.executable, "-B", "-m", "cabin", "audio", "--input", str(HERE / "set-temperature.wav"),
               "--config", str(HERE / "native-stdio.json")]
    if args.report:
        command += ["--report", str(args.report.resolve())]
    with subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as host:
        try:
            start = json.loads(host.stdout.readline())
            header = {"v": 1, "run": "native-peer", "stage": "a2a"}
            if any(start.get(k) != v for k, v in {**header, "type": "start"}.items()):
                raise ValueError("缺少 a2a 起始帧")
            pcm = base64.b64decode(start["pcm_b64"], validate=True)
            if hashlib.sha256(pcm).hexdigest() != CLIP_SHA:
                raise ValueError("样例对端仅处理配套的合成 PCM")

            def send(kind, **data):
                print(json.dumps({**header, "type": kind, **data}), file=host.stdin, flush=True)

            send("tool", name="hvac.set_temperature", args={"celsius": 20})
            receipt = json.loads(host.stdout.readline())
            if any(receipt.get(k) != v for k, v in {**header, "type": "receipt"}.items()):
                raise ValueError("缺少本轮工具回执")
            if receipt["result"]["status"] == "ok":
                send("claim", text="已设为二十度。")
            for offset in range(0, len(pcm), 4096):
                send("audio", pcm_b64=base64.b64encode(pcm[offset:offset + 4096]).decode("ascii"))
            send("done")
        finally:
            host.stdin.close()
        return host.wait(timeout=10)


if __name__ == "__main__":
    raise SystemExit(main())
