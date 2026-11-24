"""The tools the MCP endpoint offers, declared by the features that own them.

A tool belongs to the feature whose domain it reaches, the way a scope of
apikeys belongs to the feature whose routes check it. So this feature holds
no tool of its own: it finds the ones the other features of the product
declare, and answers for them.

A feature declares its tools as data in a module of its own,
``<feature>/mcp_tools.py``, which imports nothing from this feature::

    from flask_babel import lazy_gettext as _l

    def free_rooms(user, day):
        return {"day": day, "rooms": [...]}

    MCP_TOOLS = [
        {
            "name": "rooms_free",
            "title": _l("Free rooms"),
            "description": "The rooms free on a day, by name.",
            "input_schema": {
                "type": "object",
                "properties": {"day": {"type": "string", "format": "date"}},
                "required": ["day"],
            },
            "scope": "rooms:read",
            "scope_label": _l("See the rooms and their bookings"),
            "read_only": True,
            "handler": free_rooms,
        },
    ]

A product without this feature never imports the module, and the feature
that declares it does not depend on this one: the UVL model needs no
constraint for it.

``handler`` is called with the account the token belongs to and the
arguments the client sent, by name, once they have passed the checks of
``input_schema`` (see protocol.py). It answers something JSON can carry: a
dict is also given to the client as structured content. A handler that
refuses what it was asked raises ValueError (or :class:`ToolError`, one of
them) with a message for the person, and the client gets it as a tool
error, not as a failure of the server.

``scope`` is what the token has to carry, registered with apikeys from
``scope_label`` when the tool is found. A tool that only reads registers a
default scope; one that changes things (``read_only`` False) a scope that
writes, which a token gets only when someone asks for it.

The tools are found once per app, at its first request, when every feature
has loaded: the token form then offers their scopes from the start.
:func:`register_mcp_tool` declares one from code, for a feature that does
depend on this one.
"""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import logging
import re
from typing import Any, Callable

logger = logging.getLogger(__name__)

#: The module a feature declares its tools in, and the name of the list.
TOOLS_MODULE = "mcp_tools"
TOOLS_ATTRIBUTE = "MCP_TOOLS"

#: What MCP lets a tool be called: letters, digits, _ and -, up to 64.
NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

#: app.extensions key that says the tools of that app were found.
DISCOVERED = "splent_mcp_discovered"


class ToolError(ValueError):
    """A tool refused what it was asked, with a message for the person.

    Any ValueError says the same: a feature that declares its tools without
    importing this one raises ValueError."""


@dataclasses.dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict
    handler: Callable[..., Any]
    scope: str
    title: Any = None
    scope_label: Any = None
    read_only: bool = True
    destructive: bool = False
    idempotent: bool | None = None
    feature: str = ""

    def definition(self) -> dict:
        """The tool as tools/list describes it."""
        annotations = {
            "readOnlyHint": self.read_only,
            "destructiveHint": False if self.read_only else self.destructive,
            "openWorldHint": False,
        }
        if self.idempotent is not None or self.read_only:
            annotations["idempotentHint"] = (
                True if self.read_only else bool(self.idempotent)
            )
        item = {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": annotations,
        }
        if self.title:
            item["title"] = str(self.title)
            annotations["title"] = str(self.title)
        return item


_tools: dict[str, Tool] = {}


def register_mcp_tool(
    name: str,
    description: str,
    handler: Callable[..., Any],
    *,
    scope: str,
    input_schema: dict | None = None,
    title=None,
    scope_label=None,
    read_only: bool = True,
    destructive: bool = False,
    idempotent: bool | None = None,
    feature: str = "",
) -> Tool:
    """Declare a tool. A second declaration of a name replaces the first,
    so an app built again in the same process (the tests) keeps one."""
    if not isinstance(name, str) or not NAME.match(name):
        raise ValueError(
            f"An MCP tool name is 1 to 64 letters, digits, _ or -: {name!r}"
        )
    if not callable(handler):
        raise ValueError(f"The handler of the MCP tool {name!r} is not callable")
    if not scope or not isinstance(scope, str):
        raise ValueError(f"The MCP tool {name!r} needs the scope a token must carry")
    schema = input_schema or {"type": "object", "properties": {}}
    if schema.get("type") != "object":
        raise ValueError(f"The input schema of the MCP tool {name!r} is not an object")
    tool = Tool(
        name=name,
        description=str(description or "").strip(),
        input_schema=schema,
        handler=handler,
        scope=scope,
        title=title,
        scope_label=scope_label,
        read_only=bool(read_only),
        destructive=bool(destructive),
        idempotent=idempotent,
        feature=feature,
    )
    _tools[name] = tool
    _register_scope(tool)
    return tool


def _register_scope(tool: Tool) -> None:
    from splent_io.splent_feature_apikeys.scopes import register_api_scope

    register_api_scope(
        tool.scope,
        tool.scope_label,
        default=tool.read_only,
        writes=not tool.read_only,
    )


def feature_of(import_name: str) -> str | None:
    """The feature package (``splent_io.splent_feature_rooms``) a module or
    blueprint belongs to, None for anything else."""
    parts = (import_name or "").split(".")
    if len(parts) >= 2 and parts[1].startswith("splent_feature_"):
        return f"{parts[0]}.{parts[1]}"
    return None


def discover(app) -> list[Tool]:
    """Find the tools the features of ``app`` declare, once per app.

    Each feature is known by the blueprints it registered. One whose
    ``mcp_tools`` module cannot be imported, or declares a tool that is not
    well formed, is logged and left out: the others are still offered.
    """
    if app.extensions.get(DISCOVERED):
        return tools()
    seen: set[str] = set()
    for blueprint in list(app.blueprints.values()):
        package = feature_of(getattr(blueprint, "import_name", ""))
        if package is None or package in seen:
            continue
        seen.add(package)
        module_name = f"{package}.{TOOLS_MODULE}"
        try:
            if importlib.util.find_spec(module_name) is None:
                continue
            module = importlib.import_module(module_name)
        except Exception:
            logger.exception("MCP: could not import %s", module_name)
            continue
        for item in getattr(module, TOOLS_ATTRIBUTE, None) or []:
            try:
                declared = dict(item)
                register_mcp_tool(
                    declared.pop("name"),
                    declared.pop("description", ""),
                    declared.pop("handler"),
                    feature=package,
                    **declared,
                )
            except Exception:
                logger.exception(
                    "MCP: %s declares a tool that is not well formed", module_name
                )
    app.extensions[DISCOVERED] = True
    return tools()


def tools() -> list[Tool]:
    """Every tool declared, in the order they were."""
    return list(_tools.values())


def offered(app) -> list[Tool]:
    """The tools the product offers: every one, or the ones MCP_TOOLS names."""
    names = app.config.get("MCP_TOOLS") or []
    if isinstance(names, str):
        names = [n.strip() for n in names.split(",") if n.strip()]
    found = discover(app)
    if not names:
        return found
    wanted = set(names)
    return [t for t in found if t.name in wanted]


def clear_mcp_tools() -> None:
    """Forget every tool (tests)."""
    _tools.clear()
