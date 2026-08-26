import json
import os
import sys

import requests

BOT_TOKEN = os.environ["BOT_TOKEN"]

if len(sys.argv) != 2:
    raise SystemExit(
        "Usage: python setup_telegram.py https://YOUR-SERVICE.onrender.com"
    )

base_url = sys.argv[1].rstrip("/")
telegram_api = f"https://api.telegram.org/bot{BOT_TOKEN}"

commands = [
    {"command": "start", "description": "Open the camera controls"},
    {"command": "photo", "description": "Take a photo"},
    {"command": "menu", "description": "Show the keyboard"},
    {"command": "id", "description": "Show your Telegram ID"},
    {"command": "help", "description": "Show help"},
]

r = requests.post(
    f"{telegram_api}/setMyCommands",
    json={"commands": commands},
    timeout=20,
)
print("setMyCommands:", r.text)
r.raise_for_status()

r = requests.post(
    f"{telegram_api}/setWebhook",
    data={
        "url": f"{base_url}/telegram/webhook",
        "drop_pending_updates": "true",
        "allowed_updates": json.dumps(["message", "callback_query"]),
    },
    timeout=20,
)
print("setWebhook:", r.text)
r.raise_for_status()

r = requests.get(f"{telegram_api}/getWebhookInfo", timeout=20)
print("getWebhookInfo:", r.text)
r.raise_for_status()
