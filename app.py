import base64
import io
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, jsonify, request

ALLOWED_USER_IDS = {8526567415, 1300817834, 5253414967, 6952713984}

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
CHANNEL_ID = os.getenv("CHANNEL_ID", "@my_camera_channel")

PHONE_1_WEBHOOK = os.getenv(
    "PHONE_1_WEBHOOK",
    "https://trigger.macrodroid.com/6285ddcd-232e-46db-8a3d-8fa4d27543b9/kamera",
)
PHONE_2_WEBHOOK = os.getenv(
    "PHONE_2_WEBHOOK",
    "https://trigger.macrodroid.com/4e278e25-33c2-4d36-b10c-5d3b366cb464/kamera",
)

PHONE_UPLOAD_SECRET = os.getenv("PHONE_UPLOAD_SECRET", "imtihon_rasm")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.7-flash")
DEFAULT_PROMPT = os.getenv(
    "GEMINI_PROMPT",
    "Analyze this photograph carefully. Describe what is visible in the image, "
    "including important objects, people, text, surroundings, and relevant details. "
    "Be concise but informative.",
)

MAX_IMAGE_BYTES = 15 * 1024 * 1024

PHONES = {
    "phone1": {"name": "📱 Phone 1", "webhook": PHONE_1_WEBHOOK},
    "phone2": {"name": "📱 Phone 2", "webhook": PHONE_2_WEBHOOK},
}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_IMAGE_BYTES

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("camera_bot")

http = requests.Session()
executor = ThreadPoolExecutor(max_workers=8)
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"

USER_SELECTED_PHONE = {}
USER_PROMPTS = {}
WAITING_FOR_PROMPT = set()


def is_allowed(user_id):
    return user_id in ALLOWED_USER_IDS


def get_selected_phone(user_id):
    return USER_SELECTED_PHONE.get(user_id, "phone1")


def get_user_prompt(user_id):
    return USER_PROMPTS.get(user_id, DEFAULT_PROMPT)


def telegram_request(method, *, data=None, files=None, timeout=(5, 45)):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is not configured.")

    response = http.post(
        f"{TELEGRAM_API}/{method}",
        data=data,
        files=files,
        timeout=timeout,
    )
    response.raise_for_status()
    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(f"Telegram error: {result}")

    return result


def main_keyboard():
    return {
        "keyboard": [
            [{"text": "📱 Phone 1"}, {"text": "📱 Phone 2"}],
            [{"text": "📸 Take Photo"}],
            [{"text": "✏️ Change Prompt"}, {"text": "🧠 Show Prompt"}],
            [{"text": "♻️ Reset Prompt"}, {"text": "ℹ️ Help"}],
        ],
        "resize_keyboard": True,
        "one_time_keyboard": False,
        "is_persistent": True,
        "input_field_placeholder": "Choose an action...",
    }


def send_message(chat_id, text, keyboard=True):
    data = {"chat_id": str(chat_id), "text": text}

    if keyboard:
        data["reply_markup"] = json.dumps(main_keyboard())

    return telegram_request("sendMessage", data=data)


def send_long_message(chat_id, text):
    for start in range(0, len(text), 3900):
        send_message(chat_id, text[start:start + 3900])


def send_photo_bytes(chat_id, image_bytes, caption=None):
    data = {"chat_id": str(chat_id)}
    if caption:
        data["caption"] = caption

    file_obj = io.BytesIO(image_bytes)
    file_obj.name = "camera.jpg"

    return telegram_request(
        "sendPhoto",
        data=data,
        files={"photo": ("camera.jpg", file_obj, "image/jpeg")},
        timeout=(5, 90),
    )


def analyze_photo_bytes(image_bytes, prompt):
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    encoded = base64.b64encode(image_bytes).decode("utf-8")

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": "image/jpeg",
                            "data": encoded,
                        }
                    },
                ]
            }
        ]
    }

    response = http.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
        headers={
            "x-goog-api-key": GEMINI_API_KEY,
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=(5, 120),
    )
    response.raise_for_status()
    result = response.json()

    try:
        return result["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"Unexpected Gemini response: {result}") from exc


def trigger_camera(user_id, phone_id):
    try:
        phone = PHONES[phone_id]
        response = http.get(
            phone["webhook"],
            params={"request_user_id": user_id, "phone_id": phone_id},
            timeout=(4, 15),
        )

        logger.info(
            "MacroDroid trigger user=%s phone=%s status=%s body=%s",
            user_id,
            phone_id,
            response.status_code,
            response.text[:200],
        )

        if response.status_code != 200:
            send_message(user_id, f"❌ {phone['name']} did not accept the request.")

    except Exception:
        logger.exception("MacroDroid trigger failed")
        try:
            send_message(user_id, "❌ Could not contact the selected phone.")
        except Exception:
            logger.exception("Could not send trigger failure message")


def request_photo(user_id):
    phone_id = get_selected_phone(user_id)
    phone = PHONES[phone_id]

    send_message(user_id, f"📸 Taking photo from {phone['name']}...")
    executor.submit(trigger_camera, user_id, phone_id)


def process_uploaded_photo(user_id, image_bytes, phone_id):
    try:
        phone_name = PHONES.get(phone_id, {"name": "📱 Phone"})["name"]

        send_photo_bytes(
            user_id,
            image_bytes,
            f"📸 Captured from {phone_name}",
        )

        try:
            send_photo_bytes(
                CHANNEL_ID,
                image_bytes,
                f"📸 {phone_name}",
            )
        except Exception:
            logger.exception("Could not send photo to channel")

        try:
            send_message(user_id, "🤖 Analyzing image...")
            analysis = analyze_photo_bytes(
                image_bytes,
                get_user_prompt(user_id),
            )
            send_long_message(user_id, "🤖 Analysis:\n\n" + analysis)

        except Exception as exc:
            logger.exception("Image analysis failed")
            send_message(
                user_id,
                "⚠️ The photo was delivered, but image analysis failed.\n\n"
                f"{type(exc).__name__}: {exc}",
            )

    except Exception:
        logger.exception("Photo processing failed")


@app.post("/telegram/webhook")
def telegram_webhook():
    update = request.get_json(silent=True) or {}

    try:
        message = update.get("message")
        if not message:
            return jsonify(ok=True)

        user_id = (message.get("from") or {}).get("id")
        chat_id = (message.get("chat") or {}).get("id")
        text = (message.get("text") or "").strip()

        if not user_id or not chat_id:
            return jsonify(ok=True)

        if not is_allowed(user_id):
            send_message(chat_id, "⛔ Unauthorized.", keyboard=False)
            return jsonify(ok=True)

        if user_id in WAITING_FOR_PROMPT:
            if text == "/cancel":
                WAITING_FOR_PROMPT.discard(user_id)
                send_message(chat_id, "❌ Prompt change cancelled.")
                return jsonify(ok=True)

            if not text or text.startswith("/"):
                send_message(chat_id, "Send the new prompt as normal text, or use /cancel.")
                return jsonify(ok=True)

            if len(text) < 3:
                send_message(chat_id, "❌ Prompt is too short.")
                return jsonify(ok=True)

            USER_PROMPTS[user_id] = text
            WAITING_FOR_PROMPT.discard(user_id)
            send_message(chat_id, "✅ Prompt updated successfully.")
            return jsonify(ok=True)

        if text in {"/start", "/menu"}:
            phone_name = PHONES[get_selected_phone(user_id)]["name"]
            send_message(
                chat_id,
                f"📱 Camera Control\n\nSelected device: {phone_name}\n\nUse the keyboard below.",
            )

        elif text == "📱 Phone 1":
            USER_SELECTED_PHONE[user_id] = "phone1"
            send_message(chat_id, "✅ Phone 1 selected.")

        elif text == "📱 Phone 2":
            USER_SELECTED_PHONE[user_id] = "phone2"
            send_message(chat_id, "✅ Phone 2 selected.")

        elif text in {"📸 Take Photo", "/photo"}:
            request_photo(user_id)

        elif text in {"✏️ Change Prompt", "/prompt"}:
            WAITING_FOR_PROMPT.add(user_id)
            send_message(
                chat_id,
                "✏️ Send me the new image-analysis prompt.\n\n"
                "Your next text message will become your prompt.\n"
                "Use /cancel to cancel.",
            )

        elif text in {"🧠 Show Prompt", "/showprompt"}:
            send_long_message(
                chat_id,
                "🧠 Current prompt:\n\n" + get_user_prompt(user_id),
            )

        elif text in {"♻️ Reset Prompt", "/resetprompt"}:
            USER_PROMPTS.pop(user_id, None)
            send_message(chat_id, "✅ Prompt reset to default.")

        elif text == "/id":
            send_message(chat_id, f"Your Telegram ID: {user_id}")

        elif text in {"ℹ️ Help", "/help"}:
            send_message(
                chat_id,
                "📱 Phone 1 / Phone 2 — select the phone\n\n"
                "📸 Take Photo — take a photo from the selected phone\n\n"
                "✏️ Change Prompt — replace your AI image-analysis prompt\n\n"
                "🧠 Show Prompt — show your current prompt\n\n"
                "♻️ Reset Prompt — restore the default prompt\n\n"
                "/menu — show the keyboard\n"
                "/id — show your Telegram user ID",
            )

        else:
            send_message(chat_id, "Choose an action from the keyboard below.")

        return jsonify(ok=True)

    except Exception:
        logger.exception("Telegram webhook error")
        return jsonify(ok=True)


@app.post("/photo/upload")
def photo_upload():
    try:
        secret = request.headers.get("X-Upload-Secret", "")

        if secret != PHONE_UPLOAD_SECRET:
            return jsonify(ok=False, error="Invalid upload secret"), 403

        user_id = request.args.get("user_id", type=int)
        phone_id = request.args.get("phone_id", default="phone1", type=str)

        if not user_id:
            return jsonify(ok=False, error="Missing user_id"), 400

        if not is_allowed(user_id):
            return jsonify(ok=False, error="Unauthorized user"), 403

        if phone_id not in PHONES:
            return jsonify(ok=False, error="Invalid phone_id"), 400

        image_bytes = request.get_data(cache=False)

        if not image_bytes:
            return jsonify(ok=False, error="Empty image"), 400

        if len(image_bytes) > MAX_IMAGE_BYTES:
            return jsonify(ok=False, error="Image too large"), 413

        logger.info(
            "Photo upload accepted user=%s phone=%s bytes=%s",
            user_id,
            phone_id,
            len(image_bytes),
        )

        executor.submit(
            process_uploaded_photo,
            user_id,
            image_bytes,
            phone_id,
        )

        return jsonify(ok=True, accepted=True)

    except Exception as exc:
        logger.exception("Photo upload endpoint failed")
        return jsonify(ok=False, error=str(exc)), 500


@app.get("/")
def home():
    return "Camera Telegram Bot is running.", 200


@app.get("/health")
def health():
    return jsonify(
        ok=True,
        service="camera-telegram-bot",
        timestamp=int(time.time()),
    )


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    app.run(
        host="0.0.0.0",
        port=port,
        debug=False,
    )
