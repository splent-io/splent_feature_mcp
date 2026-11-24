"""The JSON-RPC answers, without HTTP."""

import importlib.machinery
import sys
import types

import pytest

from splent_io.splent_feature_mcp import protocol, registry
from splent_io.splent_feature_mcp.registry import Tool, ToolError


def _tool(name="t", handler=None, schema=None, scope="s:read"):
    return Tool(
        name=name,
        description="d",
        input_schema=schema or {"type": "object", "properties": {}},
        handler=handler or (lambda user, **kw: {"ok": True}),
        scope=scope,
    )


def _handle(message, tools=(), may_call=lambda t: True):
    return protocol.handle(
        message,
        server_info={"name": "x-mcp", "title": "X", "version": "1"},
        instructions="Hi",
        visible=list(tools),
        may_call=may_call,
        user=object(),
        missing_scope=lambda t: f"needs {t.scope}",
    )


def test_initialize_negotiates_the_version_and_says_it_has_tools():
    answer = _handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26"},
        }
    )
    assert answer["result"]["protocolVersion"] == "2025-03-26"
    assert answer["result"]["capabilities"] == {"tools": {"listChanged": False}}
    assert answer["result"]["serverInfo"]["name"] == "x-mcp"
    assert answer["result"]["instructions"] == "Hi"
    unknown = _handle(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "initialize",
            "params": {"protocolVersion": "1999-01-01"},
        }
    )
    assert unknown["result"]["protocolVersion"] == protocol.LATEST


def test_notifications_and_responses_need_no_answer():
    assert _handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert _handle({"jsonrpc": "2.0", "id": 9, "result": {}}) is None


def test_ping_unknown_method_and_bad_messages():
    assert _handle({"jsonrpc": "2.0", "id": "a", "method": "ping"}) == {
        "jsonrpc": "2.0",
        "id": "a",
        "result": {},
    }
    assert (
        _handle({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})["error"][
            "code"
        ]
        == protocol.METHOD_NOT_FOUND
    )
    assert (
        _handle({"id": 3, "method": "ping"})["error"]["code"]
        == protocol.INVALID_REQUEST
    )
    assert (
        _handle({"jsonrpc": "2.0", "id": 3, "method": "ping", "params": [1]})["error"][
            "code"
        ]
        == protocol.INVALID_PARAMS
    )


def test_tools_list_describes_each_tool():
    tool = Tool(
        name="echo",
        description="Says it back.",
        input_schema={"type": "object", "properties": {}},
        handler=lambda user: None,
        scope="s:read",
        title="Echo",
    )
    listed = _handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, [tool])[
        "result"
    ]["tools"]
    assert listed == [
        {
            "name": "echo",
            "description": "Says it back.",
            "inputSchema": {"type": "object", "properties": {}},
            "annotations": {
                "readOnlyHint": True,
                "destructiveHint": False,
                "openWorldHint": False,
                "idempotentHint": True,
                "title": "Echo",
            },
            "title": "Echo",
        }
    ]


def test_a_call_answers_text_and_structured_content():
    answer = _handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "t"}},
        [_tool()],
    )
    assert answer["result"]["isError"] is False
    assert answer["result"]["structuredContent"] == {"ok": True}
    assert '"ok": true' in answer["result"]["content"][0]["text"]


def test_a_refusal_a_failure_and_a_missing_scope():
    def refuse(user):
        raise ToolError("not today")

    def boom(user):
        raise RuntimeError("x")

    refused = _handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "t"}},
        [_tool(handler=refuse)],
    )
    assert refused["result"] == {
        "content": [{"type": "text", "text": "not today"}],
        "isError": True,
    }
    failed = _handle(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "t"}},
        [_tool(handler=boom)],
    )
    assert failed["error"]["code"] == protocol.INTERNAL_ERROR
    blocked = _handle(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "t"}},
        [_tool()],
        may_call=lambda t: False,
    )
    assert (
        blocked["result"]["isError"]
        and blocked["result"]["content"][0]["text"] == "needs s:read"
    )
    unknown = _handle(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nope"}},
        [_tool()],
    )
    assert unknown["error"]["code"] == protocol.INVALID_PARAMS


@pytest.mark.parametrize(
    "arguments, problem",
    [
        ([], "have to be an object"),
        ({}, "Missing argument: text"),
        ({"text": 1}, "text has to be a string"),
        ({"text": "a", "times": True}, "times has to be a integer"),
        ({"text": "a", "times": 9}, "at most 3"),
        ({"text": "a", "mode": "x"}, "Unknown argument: mode"),
        ({"text": "a", "unit": "km"}, "has to be one of"),
    ],
)
def test_arguments_are_checked_against_the_schema(arguments, problem):
    schema = {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "times": {"type": "integer", "maximum": 3},
            "unit": {"type": "string", "enum": ["m", "cm"]},
        },
        "required": ["text"],
        "additionalProperties": False,
    }
    assert problem in protocol.check_arguments(schema, arguments)
    assert (
        protocol.check_arguments(schema, {"text": "a", "times": 2, "unit": "m"}) is None
    )


def test_tool_names_and_schemas_are_checked_when_declared():
    with pytest.raises(ValueError):
        registry.register_mcp_tool("has space", "d", lambda user: None, scope="s")
    with pytest.raises(ValueError):
        registry.register_mcp_tool("ok", "d", "not callable", scope="s")
    with pytest.raises(ValueError):
        registry.register_mcp_tool("ok", "d", lambda user: None, scope="")
    with pytest.raises(ValueError):
        registry.register_mcp_tool(
            "ok", "d", lambda user: None, scope="s", input_schema={"type": "array"}
        )


def test_feature_of():
    assert (
        registry.feature_of("splent_io.splent_feature_rooms.routes")
        == "splent_io.splent_feature_rooms"
    )
    assert registry.feature_of("acme.splent_feature_x") == "acme.splent_feature_x"
    assert registry.feature_of("flask.app") is None


def test_discovery_finds_the_tools_a_feature_declares(test_app, monkeypatch):
    package = types.ModuleType("acme.splent_feature_rooms")
    package.__path__ = []
    package.__spec__ = importlib.machinery.ModuleSpec(
        "acme.splent_feature_rooms", None, is_package=True
    )
    tools = types.ModuleType("acme.splent_feature_rooms.mcp_tools")
    tools.__spec__ = importlib.machinery.ModuleSpec(
        "acme.splent_feature_rooms.mcp_tools", None
    )
    tools.MCP_TOOLS = [
        {
            "name": "rooms_free",
            "description": "Free rooms.",
            "handler": lambda user: [],
            "scope": "rooms:read",
        },
        {
            "name": "bad name",
            "description": "Left out.",
            "handler": lambda user: [],
            "scope": "rooms:read",
        },
    ]
    monkeypatch.setitem(sys.modules, "acme", types.ModuleType("acme"))
    monkeypatch.setitem(sys.modules, "acme.splent_feature_rooms", package)
    monkeypatch.setitem(sys.modules, "acme.splent_feature_rooms.mcp_tools", tools)
    fake = types.SimpleNamespace(
        blueprints={
            "rooms": types.SimpleNamespace(import_name="acme.splent_feature_rooms")
        },
        extensions={},
    )
    found = {t.name: t for t in registry.discover(fake)}
    assert (
        "rooms_free" in found
        and found["rooms_free"].feature == "acme.splent_feature_rooms"
    )
    assert "bad name" not in found
    assert fake.extensions[registry.DISCOVERED] is True
