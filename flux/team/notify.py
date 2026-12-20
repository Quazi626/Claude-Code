"""Send the Coordinator's message to Telegram or Discord. Tokens come from
environment variables only (never code, never chat). No config = prints only."""
from __future__ import annotations

import json
import os
import urllib.request


def send(text: str) -> str:
    hook = os.environ.get("DISCORD_WEBHOOK_URL")
    tg_token, tg_chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    try:
        if hook:
            req = urllib.request.Request(hook, data=json.dumps({"content": text[:1900]}).encode(),
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10)
            return "sent to Discord"
        if tg_token and tg_chat:
            url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
            data = json.dumps({"chat_id": tg_chat, "text": text[:4000]}).encode()
            urllib.request.urlopen(urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}), timeout=10)
            return "sent to Telegram"
    except Exception as e:  # never let messaging crash trading
        return f"message not sent ({type(e).__name__})"
    return "no channel configured (printed only)"
