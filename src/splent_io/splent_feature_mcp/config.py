"""Settings of the MCP endpoint, all optional.

MCP_TOOLS         the tools the product offers, comma separated; empty
                  offers every tool its features declare.
MCP_SERVER_NAME   the name the server gives itself; empty is
                  ``<SPLENT_APP>-mcp``.
MCP_INSTRUCTIONS  what the server tells the assistant when it connects;
                  empty says whose tools they are and that each acts as the
                  token's account.
"""

import os


def inject_config(app):
    app.config.update(
        {
            "MCP_TOOLS": os.getenv("MCP_TOOLS", ""),
            "MCP_SERVER_NAME": os.getenv("MCP_SERVER_NAME", ""),
            "MCP_INSTRUCTIONS": os.getenv("MCP_INSTRUCTIONS", ""),
        }
    )
