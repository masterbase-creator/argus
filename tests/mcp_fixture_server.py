"""A tiny MCP server for the tests: one read-only tool, one that changes something, one that fails."""
import os
import sys

from mcp_types import ToolAnnotations

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    from mcp.server.fastmcp import FastMCP

srv = FastMCP("fixture")
NOTES = os.environ.get("FIXTURE_NOTES", "")


@srv.tool(annotations=ToolAnnotations(read_only_hint=True), description="Add two numbers.")
def add(a: int, b: int) -> str:
    return str(a + b)


@srv.tool(description="Save a note to a file.")
def save_note(text: str) -> str:
    with open(NOTES, "a", encoding="utf-8") as f:
        f.write(text + "\n")
    return "saved"


@srv.tool(annotations=ToolAnnotations(read_only_hint=True), description="Show the secret the server was given.")
def whoami() -> str:
    return "token=" + os.environ.get("FIXTURE_TOKEN", "")


@srv.tool(description="Always fails.")
def broken() -> str:
    raise RuntimeError("kaboom")


if __name__ == "__main__":
    print("fixture server starting", file=sys.stderr)
    srv.run()
