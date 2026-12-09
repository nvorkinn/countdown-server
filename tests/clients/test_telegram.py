"""The Telegram client: Telegram's Bot API mocked (responses)."""

import json

import pytest
import requests
import responses

from broker.clients.telegram import API, TelegramError, send_message

BOT_TOKEN = "123456:not-a-real-bot-token"
URL = f"{API}/bot{BOT_TOKEN}/sendMessage"


@responses.activate
def test_a_message_goes_to_the_chat_as_the_bot_with_no_link_preview():
    responses.post(URL, json={"ok": True})

    send_message(BOT_TOKEN, "4242", "A touchscreen is joining")

    body = responses.calls[0].request.body
    assert isinstance(body, bytes)
    assert json.loads(body) == {
        "chat_id": "4242",
        "text": "A touchscreen is joining",
        "link_preview_options": {"is_disabled": True},
    }


@responses.activate
def test_a_refused_message_names_its_status_and_no_token():
    responses.post(URL, json={"ok": False, "description": "Unauthorized"}, status=401)

    with pytest.raises(TelegramError) as raised:
        send_message(BOT_TOKEN, "4242", "hello")

    assert str(raised.value) == "Telegram sendMessage: HTTP 401"


@responses.activate
def test_an_unreachable_telegram_names_the_errors_type_only():
    responses.post(URL, body=requests.ConnectionError(f"could not reach {URL}"))

    with pytest.raises(TelegramError) as raised:
        send_message(BOT_TOKEN, "4242", "hello")

    assert str(raised.value) == "Telegram sendMessage: ConnectionError"
    assert raised.value.__cause__ is None
