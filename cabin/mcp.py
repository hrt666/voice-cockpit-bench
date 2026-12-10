"""MCP 2025-11-25 tools server, one JSON-RPC message per stdio line."""

import argparse
import json
import math
import sys
from pathlib import Path

from .__main__ import save_log
from .engine import Engine
from .registry import dispatch, export_tools


PROTOCOL_VERSION = "2025-11-25"
SERVER_INFO = {"name": "cabin-sim", "version": "2.0"}


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def error_response(rpc_id, code, message):
    return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": message}}


def fields(params, *, required=(), optional=()):
    if not set(required) <= params.keys() <= {"_meta", *required, *optional}:
        raise RpcError(-32602, "缺少方法所需字段，或包含未知字段")


class Session:
    def __init__(self, view, seat, profile):
        self.view = view
        self.engine = Engine(profile=profile, seat=seat)
        self.tools = export_tools(view)
        self.tool_names = {tool["name"] for tool in self.tools}
        self.phase = "new"

    def initialize(self, params):
        if self.phase != "new":
            raise RpcError(-32600, "连接已经初始化")
        fields(params, required=("protocolVersion", "clientInfo", "capabilities"))
        info = params["clientInfo"]
        if (
            not isinstance(params["protocolVersion"], str) or not params["protocolVersion"]
            or not isinstance(params["capabilities"], dict) or not isinstance(info, dict)
            or not all(isinstance(info.get(k), str) for k in ("name", "version"))
        ):
            raise RpcError(-32602, "initialize 需要协议版本、客户端名称、软件版本和能力对象")
        self.phase = "negotiated"
        # Offer the implemented revision even when the client asks for a different one.
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "serverInfo": SERVER_INFO,
            "capabilities": {"tools": {"listChanged": False}},
        }

    def request(self, method, params):
        if method == "ping":
            fields(params)
            return {}
        if method == "initialize":
            return self.initialize(params)
        if method not in ("tools/list", "tools/call"):
            raise RpcError(-32601, "未知的 RPC 方法")
        if self.phase != "ready":
            raise RpcError(-32002, "请先完成 initialize 并发送 notifications/initialized")
        if method == "tools/list":
            fields(params, optional=("cursor",))
            if "cursor" in params:
                raise RpcError(-32602, "工具清单为单页，没有可用游标")
            return {"tools": self.tools}
        fields(params, required=("name",), optional=("arguments",))
        name = params["name"]
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or name not in self.tool_names:
            raise RpcError(-32602, "工具不在本视图的公开清单中")
        if not isinstance(arguments, dict):
            raise RpcError(-32602, "arguments 必须是 JSON 对象")
        try:
            reply = dispatch(self.engine, self.view, name, arguments)
        except ValueError as err:
            reply = {"status": "rejected", "code": "invalid_args", "detail": str(err)}
        return {
            "isError": reply["status"] != "ok",
            "structuredContent": reply,
            "content": [{"type": "text", "text": json.dumps(reply, ensure_ascii=False, allow_nan=False)}],
        }

    def handle(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return error_response(None, -32600, "需要单个 JSON-RPC 2.0 对象")
        rpc_id = message.get("id")
        if "id" in message and type(rpc_id) not in (int, str):
            return error_response(None, -32600, "请求编号必须是整数或字符串")
        method = message.get("method")
        if not isinstance(method, str):
            # This server never initiates requests. An incoming response has no reply.
            if method is None and "id" in message and ("result" in message or "error" in message):
                return None
            return error_response(rpc_id, -32600, "方法名必须是字符串")
        params = message.get("params", {})
        valid_params = isinstance(params, dict) and isinstance(params.get("_meta", {}), dict)
        if "id" not in message:
            if method == "notifications/initialized" and self.phase == "negotiated" and valid_params:
                self.phase = "ready"
            return None  # Never execute request methods received as fire-and-forget notifications.
        try:
            if not valid_params:
                raise RpcError(-32602, "params 与其中的 _meta 必须是 JSON 对象")
            result = self.request(method, params)
            return {"jsonrpc": "2.0", "id": rpc_id, "result": result}
        except RpcError as err:
            return error_response(rpc_id, err.code, str(err))
        except Exception:
            # Transport boundary: implementation failures must not leak private engine state.
            return error_response(rpc_id, -32603, "服务端未能处理此请求")


def finite_number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("需要有限数值")
    return number


def run(session, source, sink):
    for line in source:
        try:
            message = json.loads(
                line.decode("utf-8"), parse_float=finite_number, parse_constant=finite_number
            )
        except (ValueError, RecursionError):
            response = error_response(None, -32700, "无效的 UTF-8 JSON")
        else:
            response = session.handle(message)
        if response is not None:
            # ASCII escapes are valid UTF-8 and also handle escaped surrogate input.
            frame = json.dumps(response, allow_nan=False, separators=(",", ":"))
            sink.write((frame + "\n").encode("utf-8"))
            sink.flush()


def main():
    parser = argparse.ArgumentParser(description="本地车机模拟器 MCP stdio 服务")
    parser.add_argument("--view", choices=("grouped", "flat"), default="grouped")
    parser.add_argument("--seat", choices=("driver", "passenger", "unknown"), default="unknown")
    parser.add_argument("--profile", choices=("standard", "basic"), default="standard")
    parser.add_argument("--log", type=Path, metavar="PATH", help="正常结束后保存操作员评测日志")
    args = parser.parse_args()
    session = Session(args.view, args.seat, args.profile)
    run(session, sys.stdin.buffer, sys.stdout.buffer)
    if args.log is not None:
        try:
            save_log(args.log, session.engine.events)
        except OSError as err:
            parser.exit(1, f"无法保存评测日志：{err}\n")


if __name__ == "__main__":
    main()
