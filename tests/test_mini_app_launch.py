"""open_mini_app and send_web_view_data, without Telegram connections."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telethon import errors, functions, types

from telegram_mcp import runtime
from telegram_mcp.tools import messages

BOT_ID = 4242
ACCOUNT_ID = 777
OTHER_CHAT = 999
QUERY_ID = -8765432109876543210
APP_URL = "https://example.test/mini#tgWebAppData=signed-secret"
BUTTON_URL = "https://example.test/button"
MENU_URL = "https://example.test/menu"


def _bot(**kwargs):
    fields = {"bot": True, "username": "some_bot", "access_hash": 5, **kwargs}
    return types.User(id=BOT_ID, **fields)


def _inline_markup():
    button = types.KeyboardInlineButton(
        text="Open", type=types.InlineButtonTypeWebView(url=BUTTON_URL)
    )
    return types.ReplyInlineMarkup(rows=[types.KeyboardInlineButtonRow(buttons=[button])])


def _reply_markup():
    button = types.KeyboardButton(
        text="Open form", type=types.ButtonTypeSimpleWebView(url=BUTTON_URL)
    )
    return types.ReplyKeyboardMarkup(rows=[types.KeyboardButtonRow(buttons=[button])])


def _client(monkeypatch, markup=None, menu=None, query_id=None, entity=None):
    """A client mock behind the real resolver, so the chat policy runs as in production."""

    async def call(request):
        if isinstance(request, functions.users.GetFullUserRequest):
            menu_button = menu or types.BotMenuButton(text="Menu", url=MENU_URL)
            bot_info = SimpleNamespace(menu_button=menu_button)
            return SimpleNamespace(full_user=SimpleNamespace(bot_info=bot_info))
        return types.WebViewResultUrl(url=APP_URL, query_id=query_id)

    client = AsyncMock(side_effect=call)
    bot = entity or _bot()
    client.get_entity.return_value = bot
    client.get_input_entity.return_value = types.InputPeerUser(BOT_ID, 5)
    client.get_me.return_value = types.InputPeerUser(ACCOUNT_ID, 1)
    message = SimpleNamespace(
        id=1, date=datetime.now(timezone.utc), reply_markup=markup or _inline_markup()
    )
    client.get_messages.return_value = [message]
    for module in (messages, runtime):
        monkeypatch.setattr(module, "get_client", lambda account=None: client)
        monkeypatch.setattr(module, "ensure_connected", AsyncMock())
    return client


async def _open(launch, **kwargs):
    return json.loads(await messages.open_mini_app(launch=launch, account="sample", **kwargs))


def _web_view_requests(client):
    return [
        c.args[0]
        for c in client.await_args_list
        if not isinstance(c.args[0], functions.users.GetFullUserRequest)
    ]


LAUNCHES = {
    "button": {"kind": "button", "chat_id": BOT_ID, "button_index": 0},
    "main": {"kind": "main", "bot": "some_bot"},
    "menu": {"kind": "menu", "bot": BOT_ID},
    "link": {"kind": "link", "url": "https://t.me/some_bot/app?startapp=x"},
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case, launch, expected",
    [
        ("inline", LAUNCHES["button"], functions.messages.RequestWebViewRequest),
        (
            "keyboard",
            {"kind": "button", "chat_id": BOT_ID, "button_text": "open FORM"},
            functions.messages.RequestSimpleWebViewRequest,
        ),
        (
            "main",
            {"kind": "main", "bot": "some_bot", "start_param": "x"},
            functions.messages.RequestMainWebViewRequest,
        ),
        ("menu", LAUNCHES["menu"], functions.messages.RequestWebViewRequest),
        ("app link", LAUNCHES["link"], functions.messages.RequestAppWebViewRequest),
        (
            "main link",
            {"kind": "link", "url": "https://telegram.me/some_bot?startapp=x"},
            functions.messages.RequestMainWebViewRequest,
        ),
    ],
)
async def test_launch_uses_the_right_request(case, launch, expected, monkeypatch):
    markup = _reply_markup() if case == "keyboard" else None
    client = _client(monkeypatch, markup=markup)

    data = await _open(launch, platform="android")

    assert data == {
        "status": "ok",
        "web_app_url": APP_URL,
        "bot_id": BOT_ID,
        "bot_username": "some_bot",
        "account": "sample",
        "account_id": ACCOUNT_ID,
        "kind": launch["kind"],
        "keyboard_button_text": "Open form" if case == "keyboard" else None,
    }
    [request] = _web_view_requests(client)
    assert type(request) is expected
    assert request.platform == "android"
    await request.resolve(client, messages.utils)
    assert bytes(request)  # the request serializes, nested InputUser included
    if case == "inline":
        assert request.url == BUTTON_URL
        assert not request.from_bot_menu
    elif case == "menu":
        assert request.from_bot_menu is True
        assert request.url == MENU_URL
    elif case == "app link":
        assert isinstance(request.app.bot_id, types.InputUser)
        assert request.app.short_name == "app"
        assert request.start_param == "x"
    elif case.startswith("main"):
        assert request.start_param == "x"


@pytest.mark.asyncio
async def test_query_id_is_a_string(monkeypatch):
    _client(monkeypatch, query_id=QUERY_ID)
    data = await _open(LAUNCHES["button"])
    assert data["web_app_query_id"] == "-8765432109876543210"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "https://evil.test/a/b",
        "https://t.me/some_bot",
        "https://t.me.evil.test/a/b",
        "http://t.me/some_bot/app",
        "https://t.me@evil.test/some_bot/app",
        "https://evil.test@t.me/some_bot/app",
        "https://t.me:8443/some_bot/app",
        "https://t.me/some_bot/app/more",
        "https://t.me/12345/app",
        "https://t.me/+79990000000/app",
        "https://[t.me/some_bot/app",
        "tg://resolve?domain=some_bot&startapp=x",
    ],
)
async def test_link_must_be_a_telegram_app_link(url, monkeypatch):
    client = _client(monkeypatch)
    data = await _open({"kind": "link", "url": url})
    assert data["status"] == "error"
    assert client.await_count == 0
    client.get_entity.assert_not_awaited()


@pytest.mark.asyncio
async def test_menu_without_web_app(monkeypatch):
    client = _client(monkeypatch, menu=types.BotMenuButtonDefault())
    data = await _open(LAUNCHES["menu"])
    assert data["status"] == "error"
    assert "menu button" in data["message"]
    assert _web_view_requests(client) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["main", "menu", "link"])
async def test_launch_needs_a_bot(kind, monkeypatch):
    client = _client(monkeypatch, entity=_bot(bot=False))
    data = await _open(LAUNCHES[kind])
    assert data["status"] == "error"
    assert "not a bot" in data["message"]
    assert client.await_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "launch",
    [
        {},
        {"kind": "inline"},
        {"kind": "button"},
        {"kind": "button", "chat_id": BOT_ID},
        {"kind": "button", "chat_id": BOT_ID, "button_index": "first"},
        {"kind": "button", "chat_id": BOT_ID, "button_index": 3},
        {"kind": "button", "chat_id": BOT_ID, "button_text": 7},
        {"kind": "main"},
        {"kind": "main", "bot": True},
        {"kind": "main", "bot": "some_bot", "start_param": 1},
        {"kind": "menu"},
        {"kind": "link"},
    ],
)
async def test_malformed_launch_is_a_json_error(launch, monkeypatch):
    client = _client(monkeypatch)
    data = await _open(launch)
    assert data["status"] == "error" and data["message"]
    assert client.await_count == 0


@pytest.mark.asyncio
async def test_button_must_be_a_mini_app(monkeypatch):
    button = types.KeyboardInlineButton(text="Ok", type=types.InlineButtonTypeCallback(data=b"ok"))
    markup = types.ReplyInlineMarkup(rows=[types.KeyboardInlineButtonRow(buttons=[button])])
    client = _client(monkeypatch, markup=markup)
    data = await _open(LAUNCHES["button"])
    assert data["status"] == "error"
    assert "mini app" in data["message"]
    assert client.await_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(LAUNCHES))
async def test_launch_respects_chat_allowlist(kind, monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", str(OTHER_CHAT))
    data = await _open(LAUNCHES[kind])
    assert data["status"] == "error"
    assert "TELEGRAM_ALLOWED_CHAT_IDS" in data["message"]
    assert client.await_count == 0
    client.get_messages.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(LAUNCHES))
async def test_launch_of_an_allowed_bot(kind, monkeypatch):
    _client(monkeypatch)
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", str(BOT_ID))
    assert (await _open(LAUNCHES[kind]))["status"] == "ok"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(LAUNCHES))
async def test_launch_is_refused_for_a_topic_limited_chat(kind, monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", f"{BOT_ID}:7")
    data = await _open(LAUNCHES[kind])
    assert data["status"] == "error"
    assert "open_mini_app" in data["message"]
    assert client.await_count == 0


@pytest.mark.asyncio
async def test_launch_errors_do_not_leak_the_url(monkeypatch, caplog):
    client = _client(monkeypatch)
    client.get_me.side_effect = RuntimeError(APP_URL)
    result = await messages.open_mini_app(launch=LAUNCHES["main"], account="sample")
    assert json.loads(result)["status"] == "error"
    assert "signed-secret" not in result + caplog.text


@pytest.mark.asyncio
async def test_launch_reports_a_telegram_refusal_as_json(monkeypatch):
    client = _client(monkeypatch)
    client.side_effect = errors.FloodWaitError(request=None, capture=90)
    data = await _open(LAUNCHES["main"])
    assert data["status"] == "error"
    assert "90 seconds" in data["message"]


@pytest.mark.asyncio
async def test_send_web_view_data(monkeypatch):
    client = _client(monkeypatch)
    result = await messages.send_web_view_data(
        chat_id=BOT_ID, button_text="Open form", data='{"a":1}', account="sample"
    )
    assert json.loads(result) == {"status": "ok"}
    [request] = _web_view_requests(client)
    assert isinstance(request, functions.messages.SendWebViewDataRequest)
    assert (request.button_text, request.data) == ("Open form", '{"a":1}')
    assert request.bot.id == BOT_ID


@pytest.mark.asyncio
async def test_send_web_view_data_refuses_over_4096_bytes(monkeypatch):
    client = _client(monkeypatch)
    send = messages.send_web_view_data
    ok = await send(chat_id=BOT_ID, button_text="b", data="x" * 4096, account="sample")
    assert json.loads(ok)["status"] == "ok"
    refused = await send(chat_id=BOT_ID, button_text="b", data="é" * 2049, account="sample")
    assert json.loads(refused)["status"] == "error"
    assert client.await_count == 1


@pytest.mark.asyncio
async def test_send_web_view_data_error_is_json(monkeypatch):
    client = _client(monkeypatch)
    client.side_effect = errors.DataInvalidError(request=None)
    result = await messages.send_web_view_data(
        chat_id=BOT_ID, button_text="b", data="private-payload", account="sample"
    )
    assert json.loads(result)["status"] == "error"
    assert "private-payload" not in result


def _prolong(chat_id):
    return messages.prolong_web_view(chat_id=chat_id, query_id="6543", account="sample")


def _send_data(chat_id):
    return messages.send_web_view_data(
        chat_id=chat_id, button_text="b", data="x", account="sample"
    )


CHAT_TOOLS = [
    pytest.param(_prolong, "prolong_web_view", id="prolong"),
    pytest.param(_send_data, "send_web_view_data", id="send"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("call, tool", CHAT_TOOLS)
@pytest.mark.parametrize(
    "allowed, chat_id, expected",
    [
        (str(OTHER_CHAT), BOT_ID, "TELEGRAM_ALLOWED_CHAT_IDS"),
        (str(OTHER_CHAT), "some_bot", "TELEGRAM_ALLOWED_CHAT_IDS"),
        (f"{BOT_ID}:7", BOT_ID, None),  # topic-limited chat: the refusal names the tool
        (None, 2**70, "Invalid chat_id"),
        (None, 1.5, "Invalid chat_id"),
    ],
    ids=["other chat", "other username", "topic limit", "out of range", "wrong type"],
)
async def test_chat_refusals_are_json(call, tool, allowed, chat_id, expected, monkeypatch):
    client = _client(monkeypatch)
    if allowed:
        monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", allowed)

    data = json.loads(await call(chat_id))

    assert data["status"] == "error"
    assert (expected or tool) in data["message"]
    assert client.await_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("call, tool", CHAT_TOOLS)
async def test_chat_tools_run_for_an_allowed_bot(call, tool, monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", str(BOT_ID))
    assert json.loads(await call(BOT_ID))["status"] != "error"
    assert client.await_count == 1
