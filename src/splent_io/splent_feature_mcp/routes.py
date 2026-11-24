from flask import render_template
from splent_io.splent_feature_mcp import mcp_bp


@mcp_bp.route("/mcp", methods=["GET"])
def index():
    return render_template("mcp/index.html")
