"""splent_feature_mcp: the product as a Model Context Protocol server.

An assistant that speaks MCP (Claude and others) connects to ``/mcp`` with
an apikeys token and uses the tools the other features of the product
declare in their ``mcp_tools.py`` (registry.py), each as the account the
token belongs to.
"""

from flask_babel import lazy_gettext as _l
from splent_framework.blueprints.base_blueprint import create_blueprint
from splent_framework.nav.menu_registry import register_menu_item

mcp_bp = create_blueprint(__name__)


def init_feature(app):
    from splent_io.splent_feature_mcp import routes  # noqa: F401
    from splent_io.splent_feature_mcp.registry import DISCOVERED, discover

    csrf = app.extensions.get("splent_csrf")
    if csrf is not None:
        # A machine endpoint: the token rides in a header, never on the
        # session cookie.
        csrf.exempt(routes.endpoint)

    # The tools are found once every feature has loaded, at the app's first
    # request: the token form then offers their scopes from the start.
    @app.before_request
    def _discover_mcp_tools():
        if not app.extensions.get(DISCOVERED):
            discover(app)

    register_menu_item(
        "mcp_connect",
        _l("Connect an assistant"),
        endpoint="mcp.connect",
        # A name Feather and Lucide both have: a shell that draws Feather in
        # the browser stops at the first name it lacks ("bot" was one), and
        # every icon after it in the menu goes blank.
        icon="link",
        section="developer",
        order=40,
    )


def inject_context_vars(app):
    return {}
