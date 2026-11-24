"""The Model Context Protocol, as much of it as a server of tools needs.

JSON-RPC 2.0 over Streamable HTTP, answered as plain JSON: every request a
client POSTs gets its response in the body of that same HTTP response, and
the server never opens a stream of its own. That is a conforming server
(the transport lets one answer ``application/json``), and it is stateless:
no session is kept between requests, so any worker of any process answers
any of them, and a restart loses nothing.

What it answers: ``initialize``, ``ping``, ``tools/list`` and
``tools/call``. A notification (no ``id``) is accepted and needs no answer.
Any other method is ``-32601``.

The functions here know nothing of Flask: :func:`handle` takes the decoded
message, the tools the caller may see and what it may call, and answers the
response to send, or None for a notification.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Iterable

from splent_io.splent_feature_mcp.registry import Tool

logger = logging.getLogger(__name__)

#: Newest first. A client that asks for one of these gets it; one that asks
#: for another gets the newest, and decides whether it can go on.
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST = PROTOCOL_VERSIONS[0]

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
}


def negotiate(asked: Any) -> str:
    return asked if asked in PROTOCOL_VERSIONS else LATEST


def error(id_, code: int, message: str, data: Any = None) -> dict:
    body = {"code": code, "message": message}
    if data is not None:
        body["data"] = data
    return {"jsonrpc": "2.0", "id": id_, "error": body}


def result(id_, value: dict) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "result": value}


def check_arguments(schema: dict, arguments: Any) -> str | None:
    """What is wrong with ``arguments`` for ``schema``, or None.

    The part of JSON Schema the tools here use: an object, the properties it
    requires, the type of each property given (``integer`` is never a
    boolean), ``enum``, and no properties it does not know when
    ``additionalProperties`` is false. Anything subtler is the handler's to
    refuse.
    """
    if not isinstance(arguments, dict):
        return "The arguments have to be an object."
    properties = schema.get("properties") or {}
    for name in schema.get("required") or []:
        if name not in arguments or arguments[name] is None:
            return f"Missing argument: {name}."
    if schema.get("additionalProperties") is False:
        unknown = sorted(set(arguments) - set(properties))
        if unknown:
            return "Unknown argument: " + ", ".join(unknown) + "."
    for name, value in arguments.items():
        spec = properties.get(name)
        if not spec or value is None:
            continue
        kind = spec.get("type")
        expected = _TYPES.get(kind) if isinstance(kind, str) else None
        if expected is not None:
            if isinstance(value, bool) and kind in ("integer", "number"):
                return f"{name} has to be a {kind}."
            if not isinstance(value, expected):
                return f"{name} has to be a {kind}."
        if "enum" in spec and value not in spec["enum"]:
            return (
                f"{name} has to be one of: " + ", ".join(map(str, spec["enum"])) + "."
            )
        if kind in ("integer", "number"):
            if "minimum" in spec and value < spec["minimum"]:
                return f"{name} has to be at least {spec['minimum']}."
            if "maximum" in spec and value > spec["maximum"]:
                return f"{name} has to be at most {spec['maximum']}."
    return None


def tool_result(value: Any, *, is_error: bool = False) -> dict:
    """A tools/call result: the value as text, and as structured content
    when it is an object."""
    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, ensure_ascii=False, indent=1, default=str)
    out = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if isinstance(value, dict) and not is_error:
        out["structuredContent"] = json.loads(json.dumps(value, default=str))
    return out


def handle(
    message: Any,
    *,
    server_info: dict,
    instructions: str,
    visible: Iterable[Tool],
    may_call: Callable[[Tool], bool],
    user: Any,
    missing_scope: Callable[[Tool], str],
) -> dict | None:
    """Answer one JSON-RPC message. None for a notification or a response."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return error(None, INVALID_REQUEST, "Not a JSON-RPC 2.0 message.")
    method = message.get("method")
    if not isinstance(method, str):
        # A response to something the server asked: it never asks anything.
        return None
    id_ = message.get("id")
    if "id" not in message:
        return None
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return error(id_, INVALID_PARAMS, "params has to be an object.")

    if method == "initialize":
        answer = {
            "protocolVersion": negotiate(params.get("protocolVersion")),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": server_info,
        }
        if instructions:
            answer["instructions"] = instructions
        return result(id_, answer)

    if method == "ping":
        return result(id_, {})

    if method == "tools/list":
        return result(id_, {"tools": [t.definition() for t in visible]})

    if method == "tools/call":
        name = params.get("name")
        tool = next((t for t in visible if t.name == name), None)
        if tool is None:
            return error(id_, INVALID_PARAMS, f"Unknown tool: {name}")
        if not may_call(tool):
            return result(id_, tool_result(missing_scope(tool), is_error=True))
        arguments = params.get("arguments")
        arguments = {} if arguments is None else arguments
        problem = check_arguments(tool.input_schema, arguments)
        if problem:
            return result(id_, tool_result(problem, is_error=True))
        try:
            value = tool.handler(user, **arguments)
        except ValueError as refused:
            return result(id_, tool_result(str(refused), is_error=True))
        except TypeError as wrong:
            logger.warning(
                "MCP tool %s called with %s: %s", name, sorted(arguments), wrong
            )
            return result(
                id_, tool_result(f"Wrong arguments for {name}.", is_error=True)
            )
        except Exception:
            logger.exception("MCP tool %s failed", name)
            return error(id_, INTERNAL_ERROR, f"The tool {name} failed.")
        return result(id_, tool_result(value))

    return error(id_, METHOD_NOT_FOUND, f"Method not found: {method}")
