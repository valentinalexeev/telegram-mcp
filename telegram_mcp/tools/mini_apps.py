"""Open a bot's Mini App and hand its signed URL to a browser."""

from telegram_mcp.runtime import *
from telegram_mcp.tools.messages import (
    _WEB_APP_KINDS,
    _choose_button,
    _int_or_error,
    _keyboard_message,
)

_SOURCES = ("main", "menu", "app", "button")


@mcp.tool(
    annotations=ToolAnnotations(title="Open Mini App", openWorldHint=True, destructiveHint=True)
)
@with_account(readonly=False)
@validate_id("chat_id")
@flood_category("send")
async def open_mini_app(
    chat_id: Union[int, str],
    source: str = "main",
    app: Optional[str] = None,
    start_param: Optional[str] = None,
    message_id: Optional[Union[int, str]] = None,
    button_text: Optional[str] = None,
    button_index: Optional[int] = None,
    platform: str = "web",
    account: Optional[str] = None,
) -> str:
    """
    Open a bot's Mini App and return JSON with its signed web_app_url for a browser.

    Keep web_app_url private: it signs the browser in as this account. If
    web_app_query_id is returned, call prolong_web_view with it and bot_id every
    60 seconds while the app is open.

    Args:
        chat_id: The bot.
        source: "main" (the bot's main app), "menu" (its menu button), "app" (a
            named app, t.me/BOT/APP) or "button" (a button in the bot chat).
        app: The app's short name, for source "app".
        start_param: Start parameter, for "main" and "app".
        message_id: Message with the button, for "button"; latest if omitted.
        button_text: Exact button text (case-insensitive), for "button".
        button_index: Zero-based button index, for "button".
        platform: Client platform reported to the app.
    """
    try:
        if source not in _SOURCES:
            return "source must be main, menu, app or button."
        if source == "app" and not app:
            return 'Provide app, the short name, for source "app".'
        if source == "button" and not button_text and button_index is None:
            return "Provide button_text or button_index to choose a button."
        message_id, error = _int_or_error(message_id, "message_id")
        if error:
            return error
        button_index, error = _int_or_error(button_index, "button_index")
        if error:
            return error

        cl = get_client(account)
        await ensure_connected(cl)
        entity = await resolve_entity(chat_id, cl)
        if not getattr(entity, "bot", False):
            return "The target is not a bot."
        if isinstance(chat_id, str):
            # A username that is not found can resolve to a chat with that title.
            names = [entity.username] + [u.username for u in entity.usernames or []]
            if chat_id.lstrip("@").lower() not in [name.lower() for name in names if name]:
                return "The bot found does not have that username."

        if source == "button":
            _, keyboard = await _keyboard_message(cl, entity, message_id, limit=20)
            if not keyboard:
                return "No message with buttons found."
            button, error = _choose_button(keyboard.buttons, button_text, button_index)
            if error:
                return error
            if button.kind not in _WEB_APP_KINDS:
                return f"The selected button ({button.kind}) does not open a mini app."
            url = button.raw.type.url
            if button.kind == "web_app":
                request = functions.messages.RequestSimpleWebViewRequest(
                    bot=entity, platform=platform, url=url
                )
            else:
                request = functions.messages.RequestWebViewRequest(
                    peer=entity, bot=entity, platform=platform, url=url
                )
        elif source == "menu":
            full = await cl(functions.users.GetFullUserRequest(id=entity))
            menu = getattr(full.full_user.bot_info, "menu_button", None)
            if not isinstance(menu, types.BotMenuButton):
                return "This bot's menu button does not open a mini app."
            request = functions.messages.RequestWebViewRequest(
                peer=entity, bot=entity, platform=platform, from_bot_menu=True, url=menu.url
            )
        elif source == "app":
            # Telethon does not resolve the bot nested in InputBotAppShortName.
            request = functions.messages.RequestAppWebViewRequest(
                peer=entity,
                app=types.InputBotAppShortName(utils.get_input_user(entity), app),
                platform=platform,
                start_param=start_param,
            )
        else:
            request = functions.messages.RequestMainWebViewRequest(
                peer=entity, bot=entity, platform=platform, start_param=start_param
            )

        # Looked up first, so that a failure here does not waste a signed URL.
        account_id = (await cl.get_me(input_peer=True)).user_id
        view = await cl(request)
        result = {
            "status": "ok",
            "web_app_url": view.url,
            "bot_id": entity.id,
            "bot_username": entity.username,
            "account_id": account_id,
        }
        if view.query_id is not None:
            # A string keeps the signed 64-bit ID exact in JavaScript clients.
            result["web_app_query_id"] = str(view.query_id)
        return json.dumps(result, ensure_ascii=False)
    except Exception as error:
        return log_and_format_error("open_mini_app", error, chat_id=chat_id, source=source)


__all__ = ["open_mini_app"]
