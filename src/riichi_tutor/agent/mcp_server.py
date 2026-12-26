"""把教練的工具包成 MCP server（stdio，JSON-RPC 2.0，一行一則訊息）。

任何支援 MCP 的 agent都能直接呼叫評分、牌效、安全依據與技能檔：

  python3 -m riichi_tutor.agent.mcp_server            # 離線題庫
  RIICHI_AGENT_DATA=path/to/positions.json python3 -m ...  # 換成自己的題庫

只實作 MCP 的工具子集：initialize、tools/list、tools/call、ping。
"""
from __future__ import annotations

import json
import os
import sys

from .backend import FixtureBackend
from .learner import LearnerStore
from .tools import build_tools

PROTOCOL_VERSION = "2025-06-18"


class Server:
    def __init__(self, registry):
        self.registry = registry

    def handle(self, message: dict) -> dict | None:
        method, msg_id = message.get("method"), message.get("id")
        if msg_id is None:            # notification（例如 notifications/initialized）不回覆
            return None
        try:
            if method == "initialize":
                result = {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {"listChanged": False}},
                          "serverInfo": {"name": "riichi-tutor", "version": "0.2.0"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [{"name": s["name"], "description": s["description"], "inputSchema": s["input_schema"]}
                                    for s in self.registry.specs()]}
            elif method == "tools/call":
                params = message.get("params") or {}
                output = self.registry.call(params.get("name"), params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False)}],
                          "isError": isinstance(output, dict) and "error" in output}
            else:
                return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"未支援的方法：{method}"}}
        except Exception as error:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32603, "message": str(error)}}
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def serve(self, stdin=sys.stdin, stdout=sys.stdout) -> None:
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "無法解析的 JSON"}}
            else:
                reply = self.handle(message)
            if reply is not None:
                stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
                stdout.flush()


def main():
    path = os.getenv("RIICHI_AGENT_DATA")
    backend = FixtureBackend(path) if path else FixtureBackend()
    Server(build_tools(backend, LearnerStore(os.getenv("RIICHI_AGENT_DB", ":memory:")))).serve()


if __name__ == "__main__":
    main()
