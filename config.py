from __future__ import annotations

import base64
import json
import os

from dotenv import load_dotenv

load_dotenv()

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
GOOGLE_SHEET_ID = os.environ["GOOGLE_SHEET_ID"]

ALLOWED_USER_IDS = [
    int(x.strip())
    for x in os.environ["ALLOWED_USER_IDS"].split(",")
    if x.strip()
]


def _load_service_account_info() -> dict:
    raw = os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"].strip()
    if raw.startswith("{"):
        return json.loads(raw)
    return json.loads(base64.b64decode(raw))


GOOGLE_SERVICE_ACCOUNT_INFO = _load_service_account_info()

GROQ_MODEL = "llama-3.3-70b-versatile"
