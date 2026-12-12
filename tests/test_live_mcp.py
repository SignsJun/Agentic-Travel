import asyncio
from pathlib import Path
import socket
import subprocess
import sys
import time

import pytest
import requests

pytest.importorskip("mcp")
from travel_agent.live.mcp_client import LiveMCP

SERVER = Path(__file__).parent / "fixtures/live_mcp_server.py"


def test_stdio_discovers_only_allow_list_and_redacts_secrets(tmp_path):
    config = {"servers": {"test": {"transport": "stdio", "command": sys.executable,
              "args": [str(SERVER)], "allow_tools": ["safe_echo"], "timeout_seconds": 5}}}

    async def check():
        async with LiveMCP(config, tmp_path, values={"TEST_KEY": "secret-canary"}) as client:
            client.expand("${TEST_KEY}")
            assert client.status["test"]["status"] == "connected"
            assert len(client.tools) == 1 and "mcp_test_safe_echo" in client.tools
            with pytest.raises(ValueError, match="allow-list"):
                await client.call("mcp_test_book_ticket", {})
            result = await client.call("mcp_test_safe_echo", {"value": "secret-canary"})
            assert result["status"] == "ok" and "secret-canary" not in str(result)
            assert result["data"] == "[REDACTED]" and result["response_sha256"]
            client.status["test"]["data_environment"] = "production"
            sample = await client.call("mcp_test_safe_echo", {"value": '{"sandbox":true,"data":[]}'} )
            assert sample["data_environment"] == "provider_test"
    asyncio.run(check())


def test_streamable_http_transport_round_trip_and_missing_key(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with (tmp_path / "server.log").open("w") as log:
        process = subprocess.Popen([sys.executable, str(SERVER), str(port)], stdout=log, stderr=log)
        try:
            for _ in range(80):
                if process.poll() is not None:
                    pytest.fail("Local MCP test server exited")
                try:
                    requests.get(f"http://127.0.0.1:{port}/mcp", timeout=.2)
                    break
                except requests.ConnectionError:
                    time.sleep(.05)
            else:
                pytest.fail("Local HTTP server did not become ready")
            config = {"servers": {
                "test": {"transport": "streamable_http", "url": f"http://127.0.0.1:{port}/mcp", "allow_tools": ["safe_echo"], "timeout_seconds": 5},
                "amap": {"enabled_env": "AMAP_MAPS_API_KEY"}}}

            async def check():
                async with LiveMCP(config, tmp_path / "client", values={}) as client:
                    assert client.status["test"]["status"] == "connected"
                    assert client.status["amap"]["status"] == "not_configured"
                    result = await client.call("mcp_test_safe_echo", {"value": "real-http-round-trip"})
                    assert result["status"] == "ok" and result["data"] == "real-http-round-trip"
            asyncio.run(check())
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def test_failed_server_is_recorded_without_sandbox_fallback(tmp_path):
    config = {"servers": {"rail": {"transport": "stdio", "command": sys.executable,
              "args": ["-c", "pass"], "allow_tools": ["safe_echo"], "timeout_seconds": 2}}}

    async def check():
        async with LiveMCP(config, tmp_path, values={}) as client:
            assert client.status["rail"]["status"] == "connection_failed"
            assert not client.tools and not client.sessions
    asyncio.run(check())
