"""The endpoint over HTTP, with apikeys tokens."""

import json
from splent_framework.helpers.test_helpers_auth import login


def _post(client, token, message, **headers):
    if token:
        headers["Authorization"] = f"Bearer {token}"
    headers.setdefault("Accept", "application/json, text/event-stream")
    return client.post(
        "/mcp",
        data=json.dumps(message),
        content_type="application/json",
        headers=headers,
    )


def _call(client, token, name, arguments=None, id_=1):
    return _post(
        client,
        token,
        {
            "jsonrpc": "2.0",
            "id": id_,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        },
    )


def test_without_a_token_the_answer_is_401_with_a_challenge(test_client):
    response = _post(test_client, None, {"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Bearer")
    assert (
        _post(
            test_client, "nonsense", {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        ).status_code
        == 403
    )


def test_initialize_then_the_initialized_notification(test_client, reader_token):
    answer = _post(
        test_client,
        reader_token,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "1"},
            },
        },
    ).get_json()
    assert answer["result"]["protocolVersion"] == "2025-06-18"
    assert answer["result"]["serverInfo"]["title"] == "Test site"
    assert "tools" in answer["result"]["capabilities"]
    notified = _post(
        test_client,
        reader_token,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        **{"MCP-Protocol-Version": "2025-06-18"},
    )
    assert notified.status_code == 202 and notified.data == b""


def test_a_token_sees_only_the_tools_of_its_scopes(
    test_client, reader_token, other_token
):
    listed = _post(
        test_client, reader_token, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    ).get_json()
    names = {t["name"] for t in listed["result"]["tools"]}
    assert {"mcptest_echo", "mcptest_refuse", "mcptest_explode"} <= names
    assert "mcptest_rename" not in names
    other = _post(
        test_client, other_token, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    ).get_json()
    assert not {t["name"] for t in other["result"]["tools"]} & names
    assert (
        _call(test_client, other_token, "mcptest_echo", {"text": "hi"}).get_json()[
            "error"
        ]["code"]
        == -32602
    )


def test_a_call_acts_as_the_token_owner(test_client, reader_token):
    answer = _call(
        test_client, reader_token, "mcptest_echo", {"text": "hi", "times": 2}
    ).get_json()["result"]
    assert answer["isError"] is False
    assert answer["structuredContent"] == {"text": "hi hi", "user": "ada@example.com"}


def test_bad_arguments_refusals_and_failures(test_client, reader_token):
    missing = _call(test_client, reader_token, "mcptest_echo", {}).get_json()["result"]
    assert (
        missing["isError"] and "Missing argument: text" in missing["content"][0]["text"]
    )
    refused = _call(
        test_client, reader_token, "mcptest_refuse", {"why": "busy"}
    ).get_json()["result"]
    assert refused == {
        "content": [{"type": "text", "text": "No: busy"}],
        "isError": True,
    }
    failed = _call(test_client, reader_token, "mcptest_explode").get_json()
    assert failed["error"]["code"] == -32603


def test_a_batch_gets_a_list_of_answers(test_client, reader_token):
    answers = _post(
        test_client,
        reader_token,
        [
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        ],
    ).get_json()
    assert [a["id"] for a in answers] == [1, 2]


def test_the_product_can_narrow_the_tools(
    test_client, test_app, reader_token, monkeypatch
):
    monkeypatch.setitem(test_app.config, "MCP_TOOLS", "mcptest_echo")
    listed = _post(
        test_client, reader_token, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    ).get_json()
    assert [t["name"] for t in listed["result"]["tools"]] == ["mcptest_echo"]


def test_what_the_transport_refuses(test_client, reader_token):
    streamed = test_client.get("/mcp")
    assert streamed.status_code == 405 and streamed.headers["Allow"] == "POST"
    assert test_client.delete("/mcp").status_code == 405
    foreign = _post(
        test_client,
        reader_token,
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        Origin="https://evil.example",
    )
    assert foreign.status_code == 403
    old = _post(
        test_client,
        reader_token,
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        **{"MCP-Protocol-Version": "1999-01-01"},
    )
    assert old.status_code == 400
    text = test_client.post(
        "/mcp",
        data="ping",
        content_type="text/plain",
        headers={"Authorization": f"Bearer {reader_token}"},
    )
    assert text.status_code == 415
    broken = test_client.post(
        "/mcp",
        data="{",
        content_type="application/json",
        headers={"Authorization": f"Bearer {reader_token}"},
    )
    assert broken.status_code == 400 and broken.get_json()["error"]["code"] == -32700


def test_the_connect_page_needs_an_account(test_client):
    response = test_client.get("/mcp/connect")
    assert response.status_code == 302


def test_the_connect_page_warns_that_what_it_reads_leaves_the_site(
    test_client, person, test_app, monkeypatch
):
    monkeypatch.setitem(test_app.config, "BABEL_DEFAULT_LOCALE", "en")
    login(test_client, "ada@example.com", "correct horse battery")
    html = test_client.get("/mcp/connect").get_data(as_text=True)
    assert "What it reads leaves this site." in html
    assert "goes to the company that runs it" in html
    # Before the steps that connect it, whatever the shell puts above.
    assert html.index("leaves this site") < html.index("Create an API token")


def test_the_menu_entry_has_an_icon_every_shell_draws():
    """Feather (drawn in the browser by some shells) lacks Lucide's newer
    names, and stops at the first one: the icons after it go blank."""
    from splent_framework.nav import menu_registry

    entry = menu_registry._items["mcp_connect"]
    assert entry.icon == "link"
