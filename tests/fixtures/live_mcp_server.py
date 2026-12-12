"""Local protocol test fixture; no external network or ticket booking."""
import sys
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("local-protocol-test", host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8000)


@mcp.tool()
def safe_echo(value: str) -> str:
    return value


@mcp.tool()
def book_ticket() -> str:
    raise AssertionError("A non-allow-listed tool must never be called")


if __name__ == "__main__":
    mcp.run(transport="streamable-http" if len(sys.argv) > 1 else "stdio")
