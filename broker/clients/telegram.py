"""Sends the admin a Telegram message, as a bot: that a touchscreen is joining the tailnet (routes/devices.py).

Endpoint (core.telegram.org/bots/api#sendmessage): POST https://api.telegram.org/bot<token>/sendMessage with
{"chat_id", "text", "link_preview_options": {"is_disabled": true}} -> 200 {"ok": true, ...}. The chat is one the admin
started with the bot, so the bot may write to it.

The bot's token is a server secret and is part of the URL: it is only ever sent to Telegram, and neither it nor the
URL is logged or put in an error message.
"""

from http import HTTPStatus

import requests

API = "https://api.telegram.org"
TIMEOUT = (3.05, 5)  # connect, read: a notice is sent after its request is answered, so nothing waits on it


class TelegramError(Exception):
    """Telegram couldn't be reached, or refused the message. The text is safe to log."""


def send_message(bot_token: str, chat_id: str, text: str, session: requests.Session | None = None) -> None:
    """Send `text` to the chat `chat_id` as the bot whose token is `bot_token`."""
    body = {"chat_id": chat_id, "text": text, "link_preview_options": {"is_disabled": True}}
    try:
        response = (session or requests).request(
            "POST", f"{API}/bot{bot_token}/sendMessage", json=body, timeout=TIMEOUT, allow_redirects=False
        )
    except requests.RequestException as error:
        # The type only: the text of a request error quotes the URL, which holds the token.
        msg = f"Telegram sendMessage: {type(error).__name__}"
        raise TelegramError(msg) from None
    if response.status_code != HTTPStatus.OK:
        msg = f"Telegram sendMessage: HTTP {response.status_code}"
        raise TelegramError(msg)
