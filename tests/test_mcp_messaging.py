"""message_send through the real server over stdio: opt-in, dialog confirmation, code confirmation."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import anyio
import mcp_types as t
import pytest
from conftest import add_test_account, make_settings
from fake_sites import FakeSites
from mcp import Client
from mcp.client.stdio import StdioServerParameters

CHANNEL = "chrome" if shutil.which("google-chrome") else ""


@pytest.fixture(scope="module")
def sites():
    with FakeSites() as s:
        yield s


def _params(tmp_path: Path, sites: FakeSites, **extra: str) -> StdioServerParameters:
    env = {
        "SOCIAL_VIDEO_MCP_CACHE_DIR": str(tmp_path / "cache"),
        "SOCIAL_VIDEO_MCP_CONFIG_DIR": str(tmp_path / "config"),
        "SOCIAL_VIDEO_MCP_LOG_LEVEL": "WARNING",
        "SOCIAL_VIDEO_MCP_MESSAGING": "1",
        "SOCIAL_VIDEO_MCP_BROWSER_CHANNEL": CHANNEL,
        "SOCIAL_VIDEO_MCP_BROWSER_TIMEOUT": "10",
        "SOCIAL_VIDEO_MCP__TEST_BASE_URL_INSTAGRAM": sites.instagram,
        "SOCIAL_VIDEO_MCP__TEST_BASE_URL_TIKTOK": sites.tiktok,
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
    }
    env.update(extra)
    return StdioServerParameters(command=sys.executable, args=["-m", "social_video_mcp"], env=env)


def _setup(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    add_test_account(settings, "instagram", "le_test")
    add_test_account(settings, "tiktok", "tt_test")


def _text(result) -> str:
    return "\n".join(c.text for c in result.content if c.type == "text")


def _log(tmp_path: Path) -> list[dict]:
    path = tmp_path / "config" / "messages.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _answer(action: str, send: bool | None = None, seen: list | None = None):
    async def callback(context, params):
        if seen is not None:
            seen.append(params.message)
        if action != "accept":
            return t.ElicitResult(action=action)
        return t.ElicitResult(action="accept", content={"send": send})

    return callback


def test_messaging_is_off_by_default(tmp_path):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "social_video_mcp"],
        env={"SOCIAL_VIDEO_MCP_CONFIG_DIR": str(tmp_path), "SOCIAL_VIDEO_MCP_LOG_LEVEL": "WARNING"},
    )

    async def go():
        async with Client(params) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            assert "message_send" not in names and "video_analyze" in names

    anyio.run(go)


def test_tool_schema_hides_the_confirmation(tmp_path, sites):
    async def go():
        async with Client(_params(tmp_path, sites)) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            schema = tools["message_send"].input_schema
            assert set(schema["properties"]) == {"platform", "to", "text", "account", "dry_run", "confirmation"}
            assert schema["required"] == ["platform", "to", "text"]
            assert tools["message_send"].annotations.read_only_hint is False

    anyio.run(go)


def test_dialog_accept_sends_once(tmp_path, sites):
    _setup(tmp_path)
    sites.sent.clear()
    seen: list[str] = []

    async def go():
        async with Client(_params(tmp_path, sites), elicitation_callback=_answer("accept", True, seen)) as client:
            res = await client.call_tool("message_send", {"platform": "instagram", "to": "@marie.d", "text": "Coucou Marie"})
            assert not res.is_error, _text(res)
            assert "sent. (1/20" in _text(res)
            # Same text, same person, right away: refused before any dialog.
            res = await client.call_tool("message_send", {"platform": "instagram", "to": "marie.d", "text": "Coucou Marie"})
            assert res.is_error and "Too soon" in _text(res)

    anyio.run(go)
    assert sites.sent == [("instagram", "thr_marie.d", "Coucou Marie")]
    assert len(seen) == 1 and 'from your account "le_test" to @marie.d' in seen[0] and "Coucou Marie" in seen[0]
    assert [e["status"] for e in _log(tmp_path)] == ["sent"]


@pytest.mark.parametrize(("action", "send", "expected"), [
    ("decline", None, "user declined"),
    ("cancel", None, "user declined"),
    ("accept", False, "was not checked"),
])
def test_dialog_refusals_send_nothing(tmp_path, sites, action, send, expected):
    _setup(tmp_path)
    sites.sent.clear()

    async def go():
        async with Client(_params(tmp_path, sites), elicitation_callback=_answer(action, send)) as client:
            res = await client.call_tool("message_send", {"platform": "tiktok", "to": "@lea_fit", "text": "Salut"})
            assert expected in _text(res)

    anyio.run(go)
    assert sites.sent == [] and _log(tmp_path) == []


def test_invalid_message_fails_before_any_dialog(tmp_path, sites):
    _setup(tmp_path)
    seen: list[str] = []

    async def go():
        async with Client(_params(tmp_path, sites), elicitation_callback=_answer("accept", True, seen)) as client:
            res = await client.call_tool("message_send", {"platform": "instagram", "to": "@a, @b", "text": "Hi"})
            assert res.is_error and "One recipient per message" in _text(res)
            res = await client.call_tool("message_send", {"platform": "instagram", "to": "a", "text": "Hi", "account": "nobody"})
            assert res.is_error and 'No Instagram account named "nobody"' in _text(res)

    anyio.run(go)
    assert seen == []


def test_code_confirmation_without_dialog(tmp_path, sites):
    _setup(tmp_path)
    sites.sent.clear()
    args = {"platform": "instagram", "to": "@marie.d", "text": "On se voit demain ?"}

    async def go():
        async with Client(_params(tmp_path, sites)) as client:  # this client has no dialogs
            res = await client.call_tool("message_send", args)
            assert not res.is_error
            preview = _text(res)
            assert preview.startswith("NOT SENT YET") and "On se voit demain ?" in preview
            code = preview.split('confirmation="')[1][:6]
            assert sites.sent == []

            wrong = await client.call_tool("message_send", {**args, "confirmation": "123456" if code != "123456" else "654321"})
            assert wrong.is_error and "invalid" in _text(wrong)
            changed = await client.call_tool("message_send", {**args, "text": "On se voit ce soir ?", "confirmation": code})
            assert changed.is_error and "different" in _text(changed)

            res = await client.call_tool("message_send", {**args, "confirmation": code})
            assert not res.is_error and "sent." in _text(res), _text(res)

    anyio.run(go)
    assert sites.sent == [("instagram", "thr_marie.d", "On se voit demain ?")]


def test_token_mode_forces_codes_even_with_dialogs(tmp_path, sites):
    _setup(tmp_path)
    seen: list[str] = []

    async def go():
        params = _params(tmp_path, sites, SOCIAL_VIDEO_MCP_MESSAGING_CONFIRM="token")
        async with Client(params, elicitation_callback=_answer("accept", True, seen)) as client:
            res = await client.call_tool("message_send", {"platform": "tiktok", "to": "lea_fit", "text": "Yo"})
            assert _text(res).startswith("NOT SENT YET")

    anyio.run(go)
    assert seen == []


def test_dry_run_needs_no_confirmation(tmp_path, sites):
    _setup(tmp_path)
    sites.sent.clear()
    seen: list[str] = []

    async def go():
        async with Client(_params(tmp_path, sites), elicitation_callback=_answer("accept", True, seen)) as client:
            res = await client.call_tool(
                "message_send", {"platform": "tiktok", "to": "@lea_fit", "text": "test", "dry_run": True}
            )
            assert not res.is_error and _text(res).startswith("Dry run, nothing sent.")
            res = await client.call_tool("accounts", {})
            assert "Messages: enabled" in _text(res) and "- TikTok: tt_test 0/20" in _text(res)

    anyio.run(go)
    assert seen == [] and sites.sent == [] and _log(tmp_path) == []


def test_several_accounts(tmp_path, sites):
    _setup(tmp_path)
    settings = make_settings(tmp_path)
    add_test_account(settings, "instagram", "pro_account")
    sites.sent.clear()
    seen: list[str] = []

    async def go():
        async with Client(_params(tmp_path, sites), elicitation_callback=_answer("accept", True, seen)) as client:
            res = await client.call_tool("message_send", {"platform": "instagram", "to": "@marie.d", "text": "Coucou"})
            assert res.is_error and "Several Instagram accounts are saved (le_test, pro_account)" in _text(res)
            assert seen == []
            res = await client.call_tool("message_send", {"platform": "instagram", "to": "@marie.d", "text": "Coucou",
                                                          "account": "pro_account"})
            assert not res.is_error, _text(res)
            assert "from all your Instagram accounts" in _text(res)
            res = await client.call_tool("message_send", {"platform": "instagram", "to": "@leo", "text": "Salut Leo",
                                                          "account": "le_test"})
            assert res.is_error and "from any of your accounts" in _text(res)
            res = await client.call_tool("accounts", {})
            assert "- Instagram: le_test 0/20, pro_account 1/20 — all together 1/50" in _text(res)

    anyio.run(go)
    assert len(seen) == 1 and 'from your account "pro_account" (not “le_test”)' in seen[0]
    assert "1/50 from all your Instagram accounts" not in seen[0] and "0/50 from all your Instagram accounts" in seen[0]
    assert sites.sent == [("instagram", "thr_marie.d", "Coucou")]


def test_prospects_are_not_messaged_from_here(tmp_path, sites):
    """Prospect messages are sent by the user, by hand: message_send refuses them before any dialog."""
    from social_video_mcp import prospects as pros

    _setup(tmp_path)
    store = pros.ProspectStore(make_settings(tmp_path))
    for handle, status in (("lu_nails", "drafted"), ("ines_nails", "replied")):
        p = store.upsert(pros.Prospect(platform="instagram", handle=handle, campaign="c",
                                       url=f"https://www.instagram.com/{handle}/"))
        p.status = status
    store.do_not_contact["instagram:no_thanks"] = 1.0
    store.save()
    seen: list[str] = []

    async def go():
        async with Client(_params(tmp_path, sites), elicitation_callback=_answer("accept", True, seen)) as client:
            res = await client.call_tool("message_send", {"platform": "instagram", "to": "@LU_NAILS", "text": "Salut"})
            assert res.is_error and "is in the prospect list (drafted)" in _text(res)
            res = await client.call_tool("message_send", {"platform": "instagram", "to": "no_thanks", "text": "Salut"})
            assert res.is_error and "asked not to be contacted" in _text(res)
            res = await client.call_tool("message_send", {"platform": "instagram", "to": "ines_nails", "text": "Merci !",
                                                          "dry_run": True})
            assert not res.is_error, _text(res)  # she answered: a conversation, not prospecting

    anyio.run(go)
    assert seen == [] and _log(tmp_path) == []
