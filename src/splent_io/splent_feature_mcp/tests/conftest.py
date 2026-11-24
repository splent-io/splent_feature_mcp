from splent_framework.fixtures.fixtures import *  # noqa: F401,F403

import pytest

from splent_framework.db import db
from splent_io.splent_feature_apikeys.services import ApiTokenService
from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_mcp import registry
from splent_io.splent_feature_mcp.registry import ToolError

READ = "mcptest:read"
WRITE = "mcptest:write"


def echo(user, text, times=1):
    """A tool that only reads: says back what it was given, and to whom."""
    return {"text": " ".join([text] * times), "user": user.email}


def refuse(user, why):
    raise ToolError(f"No: {why}")


def explode(user):
    raise RuntimeError("boom")


def rename(user, name):
    return {"renamed": name}


@pytest.fixture(autouse=True)
def test_tools(test_app, monkeypatch):
    """Tools of these tests' own, whatever the product under test declares,
    and the scopes they need offered by apikeys."""
    saved = dict(registry._tools)
    registry.clear_mcp_tools()
    test_app.extensions[registry.DISCOVERED] = True
    registry.register_mcp_tool(
        "mcptest_echo",
        "Says the text back.",
        echo,
        scope=READ,
        title="Echo",
        input_schema={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "times": {"type": "integer", "minimum": 1, "maximum": 3},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    )
    registry.register_mcp_tool(
        "mcptest_refuse",
        "Always refuses.",
        refuse,
        scope=READ,
        input_schema={
            "type": "object",
            "properties": {"why": {"type": "string"}},
            "required": ["why"],
        },
    )
    registry.register_mcp_tool("mcptest_explode", "Always fails.", explode, scope=READ)
    registry.register_mcp_tool(
        "mcptest_rename",
        "Changes a name.",
        rename,
        scope=WRITE,
        read_only=False,
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    )
    monkeypatch.setitem(test_app.config, "APIKEYS_SCOPES", [READ, WRITE, "read_spl"])
    monkeypatch.setitem(test_app.config, "APIKEYS_DEFAULT_SCOPES", [])
    monkeypatch.setitem(test_app.config, "APIKEYS_HEADER_ALIASES", [])
    monkeypatch.setitem(test_app.config, "MCP_TOOLS", "")
    monkeypatch.setitem(test_app.config, "SITE_NAME", "Test site")
    yield
    registry.clear_mcp_tools()
    registry._tools.update(saved)


@pytest.fixture
def person(test_client):
    with test_client.application.app_context():
        user = User(
            email="ada@example.com", password="correct horse battery", active=True
        )
        db.session.add(user)
        db.session.commit()
        db.session.refresh(user)
        db.session.expunge(user)
        return user


def _token(app, user, scopes):
    with app.app_context():
        return ApiTokenService().mint(user, "assistant", scopes, 30)[1]


@pytest.fixture
def reader_token(test_client, person):
    return _token(test_client.application, person, [READ])


@pytest.fixture
def other_token(test_client, person):
    """A usable token without any of these tools' scopes."""
    return _token(test_client.application, person, ["read_spl"])
