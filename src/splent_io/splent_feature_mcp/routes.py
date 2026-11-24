"""The MCP endpoint, and the page that says how to connect an assistant.

``POST /mcp`` takes one JSON-RPC message (or, from clients of the older
revisions, a batch) and answers it in the body. ``GET`` and ``DELETE``,
which a client uses for a stream of the server's own messages and to end a
session, are 405: this server opens no stream and keeps no session.

Every request carries an apikeys token, ``Authorization: Bearer <token>``.
Without one, or with one that is not usable, the answer is apikeys'
refusal with its status (401 or 403) and a ``WWW-Authenticate`` challenge,
before any message is read. A token sees, and can call, only the tools
whose scope it carries.
"""

from __future__ import annotations

import json
import os
from importlib import metadata
from urllib.parse import urlparse

from flask import current_app, g, jsonify, make_response, render_template, request
from flask_babel import gettext as _
from flask_login import current_user, login_required

from splent_io.splent_feature_mcp import mcp_bp
from splent_io.splent_feature_mcp import protocol
from splent_io.splent_feature_mcp.registry import offered


def _version() -> str:
    try:
        return metadata.version("splent_feature_mcp")
    except metadata.PackageNotFoundError:
        return "0.0.0"


def server_info() -> dict:
    app = current_app
    product = app.config.get("SPLENT_APP") or os.getenv("SPLENT_APP") or "splent"
    site = app.config.get("SITE_NAME") or product
    name = app.config.get("MCP_SERVER_NAME") or (str(product) + "-mcp")
    return {"name": name, "title": str(site), "version": _version()}


def instructions() -> str:
    configured = current_app.config.get("MCP_INSTRUCTIONS")
    if configured:
        return str(configured)
    site = current_app.config.get("SITE_NAME") or "this site"
    return (
        f"Tools of {site}. Every tool acts as the account the token belongs "
        "to, and sees what that account sees on the site."
    )


def _same_origin(origin: str) -> bool:
    """A browser page of another site must not reach the endpoint with the
    visitor's network (DNS rebinding): an Origin, when sent, is this host."""
    parsed = urlparse(origin)
    return bool(parsed.netloc) and parsed.netloc.lower() == request.host.lower()


def _refused(status: int, code: str, message: str):
    response = make_response(jsonify(error=message, code=code), status)
    if status == 401:
        response.headers["WWW-Authenticate"] = 'Bearer realm="mcp"'
    elif code == "insufficient_scope":
        response.headers["WWW-Authenticate"] = (
            'Bearer realm="mcp", error="insufficient_scope"'
        )
    else:
        response.headers["WWW-Authenticate"] = (
            'Bearer realm="mcp", error="invalid_token"'
        )
    return response


@mcp_bp.route("/mcp", methods=["POST"])
def endpoint():
    """MCP over Streamable HTTP: one JSON-RPC message in, its answer out."""
    origin = request.headers.get("Origin")
    if origin and not _same_origin(origin):
        return _refused(
            403, "forbidden_origin", _("This origin may not call the MCP endpoint.")
        )

    from splent_io.splent_feature_apikeys.decorators import check_token

    api_token, refusal = check_token(None)
    if refusal is not None:
        return _refused(refusal.status, refusal.code, refusal.message)

    asked = request.headers.get("MCP-Protocol-Version")
    if asked and asked not in protocol.PROTOCOL_VERSIONS:
        return make_response(
            jsonify(
                protocol.error(
                    None,
                    protocol.INVALID_REQUEST,
                    f"Unsupported MCP-Protocol-Version: {asked}",
                )
            ),
            400,
        )

    if not request.is_json:
        return make_response(
            jsonify(
                protocol.error(
                    None,
                    protocol.INVALID_REQUEST,
                    "The body has to be application/json.",
                )
            ),
            415,
        )
    try:
        payload = json.loads(request.get_data(as_text=True) or "null")
    except ValueError:
        return make_response(
            jsonify(protocol.error(None, protocol.PARSE_ERROR, "Parse error.")), 400
        )

    user = getattr(g, "api_user", None)
    callable_tools = [t for t in offered(current_app) if api_token.has_scope(t.scope)]

    def may_call(tool):
        return api_token.has_scope(tool.scope)

    def missing_scope(tool):
        return _(
            "This token cannot use %(tool)s: it needs the scope %(scope)s.",
            tool=tool.name,
            scope=tool.scope,
        )

    def answer(message):
        return protocol.handle(
            message,
            server_info=server_info(),
            instructions=instructions(),
            visible=callable_tools,
            may_call=may_call,
            user=user,
            missing_scope=missing_scope,
        )

    if isinstance(payload, list):
        if not payload:
            return make_response(
                jsonify(protocol.error(None, protocol.INVALID_REQUEST, "Empty batch.")),
                400,
            )
        answers = [a for a in (answer(m) for m in payload) if a is not None]
        if not answers:
            return "", 202
        return jsonify(answers)

    response = answer(payload)
    if response is None:
        return "", 202
    return jsonify(response)


@mcp_bp.route("/mcp", methods=["GET", "DELETE"])
def no_stream():
    """No stream of the server's own messages, and no session to end."""
    response = make_response(
        jsonify(
            error=_("This MCP server answers POST only."), code="method_not_allowed"
        ),
        405,
    )
    response.headers["Allow"] = "POST"
    return response


@mcp_bp.route("/mcp/connect", methods=["GET"])
@login_required
def connect():
    """How to connect an assistant: the address, a token, the command."""
    tools = offered(current_app)
    return render_template(
        "mcp/connect.html",
        endpoint_url=request.url_root.rstrip("/") + "/mcp",
        server_name=server_info()["name"],
        tools=tools,
        user=current_user,
    )
