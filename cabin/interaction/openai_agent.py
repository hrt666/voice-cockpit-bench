"""One Responses API tool-selection call per passenger turn, with offline decision playback."""

import json
import os
import ssl
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from ..tasks.service import fingerprint
from .model_tools import TOOLS

MODEL = "gpt-5.4-mini"
URL = "https://api.openai.com/v1/responses"
INSTRUCTIONS = (
    "你是模拟座舱里的车载助手。你会先看到历史和当前车况，再收到单独一条本轮乘员发言。历史工具记录表示此前已经受理的操作。"
    "只执行本轮请求，之前已执行的工具调用保留作对话记录。同一轮有多个独立请求时按说话顺序分别调用工具。对乘员间的闲谈或随口附和使用 wait。"
    "只从已经播到的条目中选择 item_id，结合先前选过或询问过的对象理解指代。"
    "使用模拟器支持的中文地名、分类和筛选值。用工具作答，无需撰写回复；工具的执行与播报由宿主完成。"
)


class ProviderError(Exception):
    """A diagnostic safe to include in an experiment report."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post(payload, key):
    request = Request(URL, data=json.dumps(payload, ensure_ascii=False).encode(),
                      headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    context = ssl.create_default_context()
    system_ca = Path("/etc/ssl/cert.pem")
    if not context.get_ca_certs() and system_ca.is_file() and not os.environ.get("SSL_CERT_FILE"):
        context.load_verify_locations(cafile=str(system_ca))
    opener = build_opener(NoRedirect(), HTTPSHandler(context=context))
    for attempt in range(2):
        try:
            with opener.open(request, timeout=45) as response:
                return json.load(response)
        except HTTPError as exc:
            if attempt or exc.code not in (502, 503, 504):
                raise ProviderError(f"OpenAI HTTP {exc.code}") from None
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            cause = getattr(exc, "reason", exc)
            if attempt or not isinstance(cause, (ConnectionError, TimeoutError)):
                raise ProviderError(f"OpenAI connection or response error ({type(cause).__name__})") from None
        time.sleep(0.5)


class OpenAIPolicy:
    def __init__(self, model=MODEL, *, transport=post, api_key=None):
        self.model, self.transport = model, transport
        self.key = api_key or os.environ.get("OPENAI_API_KEY")
        if not self.key:
            raise ProviderError("OPENAI_API_KEY is required for a live run")

    def decide(self, observation):
        from ..experiments.config import CREDENTIAL
        contract = {"instructions": INSTRUCTIONS, "tools": TOOLS, "tool_choice": "required"}
        context = {**observation, "dialogue": observation["dialogue"][:-1]}
        messages = [{"role": "user", "content": json.dumps(context, ensure_ascii=False, separators=(",", ":"))},
                    {"role": "user", "content": observation["dialogue"][-1]["text"]}]
        payload = {**contract, "model": self.model, "store": False, "max_output_tokens": 1800,
                   "input": messages}
        response = self.transport(payload, self.key)
        if response.get("status") != "completed":
            raise ProviderError("OpenAI response incomplete")
        calls = []
        for item in response.get("output", []):
            if item.get("type") != "function_call":
                continue
            try:
                arguments = json.loads(item["arguments"])
            except (KeyError, TypeError, ValueError):
                arguments = None
            calls.append({"name": item.get("name"), "arguments": arguments})
        if CREDENTIAL.search(json.dumps(calls, ensure_ascii=False)):
            raise ProviderError("model output contains a credential")
        usage = response.get("usage") or {}
        return {"calls": calls, "model": response["model"], "input_sha256": fingerprint(observation),
                "policy_sha256": fingerprint(contract),
                "usage": {k: usage[k] for k in ("input_tokens", "output_tokens") if type(usage.get(k)) is int}}


class RecordedPolicy:
    def __init__(self, rows, *, continuation=None, source_run=None):
        self.decisions = iter(row["data"]["decision"] for row in rows if row["kind"] == "assistant.decision")
        self.continuation = continuation
        self.source_run = source_run

    def decide(self, observation):
        decision = next(self.decisions, None)
        if decision is None and self.continuation is not None:
            return self.continuation.decide(observation)
        if not isinstance(decision, dict) or decision.get("input_sha256") != fingerprint(observation):
            raise ValueError("missing decision or different public observation")
        if self.source_run and "source_run" not in decision:
            return {**decision, "source_run": self.source_run}
        return decision
