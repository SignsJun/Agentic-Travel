"""Allow-listed MCP transports. The optional SDK is never imported by sandbox code."""

from contextlib import AsyncExitStack
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

import jsonschema

from travel_agent.client import local_config


def now_iso():
    return datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")


class LiveMCP:
    def __init__(self, config, output, *, values=None):
        self.config = deepcopy(config)
        self.output = Path(output)
        self.values = values if values is not None else local_config()
        self.sessions, self.tools, self.status = {}, {}, {}
        self.stack = AsyncExitStack()
        self.secrets = set()

    def expand(self, value):
        def replace(match):
            secret = self.values.get(match[1])
            if not secret:
                raise ValueError("Missing environment variable: " + match[1])
            self.secrets.add(secret)
            return secret
        return re.sub(r"\$\{([A-Z0-9_]+)\}", replace, value)

    def redact(self, value):
        text = json.dumps(value, ensure_ascii=False)
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        return json.loads(text)

    async def __aenter__(self):
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
            from mcp.client.streamable_http import streamable_http_client
            import httpx
        except ImportError:
            raise RuntimeError("Install optional MCP dependencies: pip install -e '.[live]'") from None
        self.output.mkdir(parents=True, exist_ok=True)
        for name, spec in self.config["servers"].items():
            required = spec.get("enabled_env")
            if spec.get("enabled") is False or required and not self.values.get(required):
                self.status[name] = {"status": "not_configured", "required_env": required}
                continue
            stack = AsyncExitStack()
            try:
                timeout = spec.get("timeout_seconds", 45)
                if spec["transport"] == "stdio":
                    log = stack.enter_context((self.output / (name + ".stderr.log")).open("a"))
                    params = StdioServerParameters(command=spec["command"], args=[self.expand(a) for a in spec.get("args", [])],
                                                   env={k: self.expand(v) for k, v in spec.get("env", {}).items()})
                    streams = await stack.enter_async_context(stdio_client(params, errlog=log))
                elif spec["transport"] == "streamable_http":
                    http = await stack.enter_async_context(httpx.AsyncClient(
                        headers={k: self.expand(v) for k, v in spec.get("headers", {}).items()}, timeout=timeout))
                    streams = await stack.enter_async_context(streamable_http_client(self.expand(spec["url"]), http_client=http))
                else:
                    raise ValueError("Unsupported MCP transport")
                session = await stack.enter_async_context(ClientSession(streams[0], streams[1],
                                                                        read_timeout_seconds=timedelta(seconds=timeout)))
                initialized = await session.initialize()
                cursor, discovered = None, []
                while True:
                    page = await session.list_tools(cursor=cursor)
                    discovered.extend(page.tools)
                    cursor = page.nextCursor
                    if not cursor:
                        break
                for tool in discovered:
                    if tool.name not in spec["allow_tools"]:
                        continue
                    alias = "mcp_" + name + "_" + tool.name.replace("-", "_")
                    if alias in self.tools:
                        raise ValueError("Colliding MCP tool aliases")
                    self.tools[alias] = {"server": name, "remote_name": tool.name,
                                         "schema": tool.inputSchema, "description": tool.description or tool.name}
                self.sessions[name] = session
                self.status[name] = {"status": "connected", "server_info": initialized.serverInfo.model_dump(),
                                     "protocol_version": initialized.protocolVersion,
                                     "discovered_tools": len(discovered),
                                     "enabled_tools": sum(t["server"] == name for t in self.tools.values())}
                environment_key = spec.get("environment_env")
                if environment_key:
                    key = self.values.get(required, "")
                    self.status[name]["data_environment"] = ("provider_test" if key.startswith(spec.get("test_key_prefix", "sand_"))
                        or self.values.get(environment_key) != "production" else "production")
                if not self.status[name]["enabled_tools"]:
                    self.status[name]["status"] = "no_compatible_tools"
                await self.stack.enter_async_context(stack)
            except Exception as exc:
                await stack.aclose()
                self.status[name] = {"status": "connection_failed", "error": self.redact(str(exc))[:500]}
        return self

    async def __aexit__(self, *args):
        return await self.stack.__aexit__(*args)

    def schemas(self):
        return [{"type": "function", "function": {"name": alias, "description": f"[{tool['server']} external data] " + tool["description"],
                                                    "parameters": deepcopy(tool["schema"])}}
                for alias, tool in self.tools.items()]

    async def call(self, alias, arguments):
        if alias not in self.tools:
            raise ValueError("Tool is not in the configured read-only allow-list")
        tool = self.tools[alias]
        jsonschema.validate(arguments, tool["schema"])
        started = now_iso()
        try:
            result = await self.sessions[tool["server"]].call_tool(tool["remote_name"], arguments)
            content = self.redact(result.model_dump(mode="json", exclude_none=True))
            texts = [b["text"] for b in content.get("content", []) if b.get("type") == "text"]
            data = content.get("structuredContent")
            if isinstance(data, dict) and set(data) == {"result"}:
                data = data["result"]  # FastMCP wraps primitive return values.
            if data is None and len(texts) == 1:
                try:
                    data = json.loads(texts[0])
                except json.JSONDecodeError:
                    data = texts[0]
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except json.JSONDecodeError:
                    pass
            provider_error = bool(content.get("isError") or any(t.lstrip().startswith("Error:") for t in texts))
            status = "provider_error" if provider_error else "empty" if data == [] else "ok"
            return {"status": status, "server": tool["server"], "tool": tool["remote_name"],
                    "arguments": self.redact(arguments), "requested_at": started, "observed_at": now_iso(),
                    "source_url": self.config["servers"][tool["server"]].get("source_url"),
                    "data_environment": "provider_test" if isinstance(data, dict) and data.get("sandbox") is True else self.status[tool["server"]].get("data_environment", "production"),
                    "data": data, "raw_result": content,
                    "response_sha256": hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()}
        except Exception as exc:
            return {"status": "transport_error", "server": tool["server"], "tool": tool["remote_name"],
                    "arguments": self.redact(arguments), "requested_at": started, "observed_at": now_iso(),
                    "error": self.redact(str(exc))[:500], "data": None}
