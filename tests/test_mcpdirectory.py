"""The app directory: registry entries become ready-to-fill Add forms, with an honest publisher label."""
import pytest

from argus import mcpdirectory as d

NOTION = {"server": {"name": "com.notion/mcp", "title": "Mcp", "description": "Notion", "version": "1.2.0",
                     "remotes": [{"type": "sse", "url": "https://mcp.notion.com/sse"},
                                 {"type": "streamable-http", "url": "https://mcp.notion.com/mcp"}]},
          "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active"}}}
WRAPPER = {"server": {"name": "io.github.someone/notion", "title": "Notion", "version": "0.1.0",
                      "packages": [{"registryType": "npm", "identifier": "@someone/notion-mcp", "version": "0.1.0",
                                    "transport": {"type": "stdio"},
                                    "environmentVariables": [{"name": "NOTION_TOKEN", "description": "Your token",
                                                              "isRequired": True, "isSecret": True},
                                                             {"name": "LOG_LEVEL", "isRequired": False}]}]}}
HOSTED = {"server": {"name": "ai.smithery/notion", "title": "Notion (hosted)", "version": "1",
                     "remotes": [{"type": "streamable-http", "url": "https://server.smithery.ai/notion/mcp",
                                  "headers": [{"name": "Authorization", "value": "Bearer {api_key}", "isRequired": True,
                                               "isSecret": True, "description": "Smithery key"}]}]}}
PY = {"server": {"name": "com.example/tool", "version": "2.0",
                 "packages": [{"registryType": "pypi", "identifier": "example-mcp", "version": "2.0",
                               "transport": {"type": "stdio"},
                               "packageArguments": [{"type": "named", "name": "--mode", "value": "safe"}]}]}}
SSE_ONLY = {"server": {"name": "com.old/sse", "remotes": [{"type": "sse", "url": "https://old.com/sse"}]}}
DELETED = {"server": {"name": "com.gone/x", "remotes": [{"type": "streamable-http", "url": "https://gone.com/mcp"}]},
           "_meta": {"io.modelcontextprotocol.registry/official": {"status": "deleted"}}}


@pytest.fixture
def registry(monkeypatch):
    calls = []

    def fake(params):
        calls.append(params)
        return {"servers": [WRAPPER, HOSTED, NOTION, PY, SSE_ONLY, DELETED], "metadata": {"nextCursor": "c2"}}

    monkeypatch.setattr(d, "_get", fake)
    d._CACHE.clear()
    return calls


def test_search_builds_forms_and_ranks_the_official_server_first(registry):
    out = d.search("notion")
    assert registry[0] == {"limit": 30, "version": "latest", "search": "notion"}
    ids = [e["id"] for e in out["items"]]
    assert ids[0] == "com.notion/mcp"  # exact match on its own verified domain
    assert "com.old/sse" not in ids and "com.gone/x" not in ids  # can't run SSE-only; deleted entries hidden
    assert out["next"] == "c2"

    notion = out["items"][0]
    assert notion["title"] == "Notion" and notion["official"] and notion["by"] == "notion.com"
    assert notion["spec"] == {"url": "https://mcp.notion.com/mcp"} and notion["need"] == []

    wrapper = next(e for e in out["items"] if e["id"] == WRAPPER["server"]["name"])
    assert not wrapper["official"] and wrapper["by"] == "GitHub: someone"
    assert wrapper["spec"] == {"command": "npx", "args": ["-y", "@someone/notion-mcp@0.1.0"]}
    assert wrapper["need"][0][:3] == ["NOTION_TOKEN", "Your token", "env"]
    assert wrapper["need"][0][4] == {"optional": False, "secret": True}
    assert wrapper["need"][1][4]["optional"] is True

    hosted = next(e for e in out["items"] if e["id"] == "ai.smithery/notion")
    assert hosted["need"][0][:4] == ["Authorization", "Smithery key", "header", "Bearer "]
    assert not hosted["official"]

    py = next(e for e in out["items"] if e["id"] == "com.example/tool")
    assert py["spec"] == {"command": "uvx", "args": ["example-mcp==2.0", "--mode", "safe"]}
    assert py["runtime"] == "uvx"


def test_results_are_cached_and_errors_are_readable(registry, monkeypatch):
    d.search("notion")
    d.search("notion")
    assert len(registry) == 1

    def down(params):
        raise OSError("offline")

    monkeypatch.setattr(d, "_get", down)
    with pytest.raises(ValueError, match="MCP Registry"):
        d.search("something else")


def test_publisher_needs_the_server_on_its_own_domain():
    assert d.publisher("com.figma.mcp/mcp", ["https://mcp.figma.com/mcp"])["official"]
    assert not d.publisher("com.figma.mcp/mcp", ["https://figma-proxy.example.com/mcp"])["official"]
    assert d.publisher("uk.co.shop/x", ["https://mcp.shop.co.uk/mcp"])["official"]
    assert not d.publisher("com.npmthing/x", [])["official"]  # a local package: nothing to compare


def test_directory_form_saves_as_a_server(isolated, registry):
    from argus import mcpclient

    e = next(x for x in d.search("")["items"] if x["id"] == WRAPPER["server"]["name"])
    saved = mcpclient.save_server({"name": e["suggested_name"], **e["spec"], "env": {"NOTION_TOKEN": "secret-token-123456"}})
    assert saved["command"] == "npx" and saved["args"] == ["-y", "@someone/notion-mcp@0.1.0"]
