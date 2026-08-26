import base64
import io
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, jsonify, request


# ============================================================
# CONFIGURATION
# ============================================================

# Keep the users who are allowed to control the phone here.
ALLOWED_USER_IDS = {
    8526567415,
    1300817834,
    5253414967,
    6952713984,
}

# Values can be configured in Render -> Environment.
BOT_TOKEN = os.getenv("BOT_TOKEN", "PUT_TELEGRAM_BOT_TOKEN_HERE")
CHANNEL_ID = os.getenv("CHANNEL_ID", "@my_camera_channel")

MACRODROID_WEBHOOK = os.getenv(
    "MACRODROID_WEBHOOK",
    "https://trigger.macrodroid.com/YOUR_DEVICE_ID/kamera",
)

PHONE_UPLOAD_SECRET = os.getenv(
    "PHONE_UPLOAD_SECRET",
    "PUT_UPLOAD_SECRET_HERE",
)

GEMINI_API_KEY = os.getenv(
    "GEMINI_API_KEY",
    "PUT_GEMINI_API_KEY_HERE",
)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.7-flash")

GEMINI_PROMPT = os.getenv(
    "GEMINI_PROMPT",
    """Analyze this photograph carefully.

Describe what is visible in the image.
Identify important objects, people, text, surroundings,
and any other relevant details.

Be concise but informative."""
)

MAX_IMAGE_BYTES = 15 * 1024 * 1024


# ============================================================
# APP / NETWORK
# ============================================================

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_IMAGE_BYTES

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("camera_bot")

# Reuse TCP/TLS connections. This is noticeably faster than creating
# a fresh HTTP connection for every Telegram/Gemini/MacroDroid call.
http = requests.Session()

# Background work lets Telegram/MacroDroid webhooks return immediately.
executor = ThreadPoolExecutor(max_workers=6)

TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"


# ============================================================
# TELEGRAM HELPERS
# ============================================================

def telegram_request(method, *, data=None, files=None, timeout=(5, 45)):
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


def send_message(chat_id, text, reply_markup=None):
    data = {
        "chat_id": str(chat_id),
        "text": text,
    }

    if reply_markup is not None:
        data["reply_markup"] = json.dumps(reply_markup)

    return telegram_request("sendMessage", data=data)


def send_long_message(chat_id, text):
    # Telegram text messages are limited in size.
    chunk_size = 3900
    for start in range(0, len(text), chunk_size):
        send_message(chat_id, text[start:start + chunk_size])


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


def persistent_keyboard():
    return {
        "keyboard": [
            [{"text": "📸 Take Photo"}],
            [
                {"text": "🆔 My ID"},
                {"text": "ℹ️ Help"},
            ],
        ],
        "resize_keyboard": True,
        "one_time_keyboard": False,
        "is_persistent": True,
        "input_field_placeholder": "Choose an action",
    }


def send_control_panel(chat_id):
    send_message(
        chat_id,
        "📱 Phone camera control",
        reply_markup=persistent_keyboard(),
    )


def is_allowed(user_id):
    return user_id in ALLOWED_USER_IDS


# ============================================================
# GEMINI
# ============================================================

def analyze_photo_bytes(image_bytes):
    encoded = base64.b64encode(image_bytes).decode("utf-8")

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": GEMINI_PROMPT},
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
        (
            "https://generativelanguage.googleapis.com/"
            f"v1beta/models/{GEMINI_MODEL}:generateContent"
        ),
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
    except (KeyError, IndexError, TypeError):
        raise RuntimeError(f"Gemini returned an unexpected response: {result}")


# ============================================================
# CAMERA REQUEST
# ============================================================

def trigger_camera(user_id):
    """
    The Telegram user ID is passed to MacroDroid as a webhook variable.

    In MacroDroid create an Integer variable named:
        request_user_id

    Enable it in the Webhook trigger's Variable Whitelist.

    MacroDroid's upload URL then uses:
        ?user_id=[v=request_user_id]
    """
    try:
        response = http.get(
            MACRODROID_WEBHOOK,
            params={"request_user_id": user_id},
            timeout=(4, 10),
        )

        logger.info(
            "MacroDroid trigger user=%s status=%s body=%s",
            user_id,
            response.status_code,
            response.text[:200],
        )

        if response.status_code != 200:
            send_message(user_id, "❌ The phone did not accept the camera request.")

    except Exception:
        logger.exception("MacroDroid trigger failed for user=%s", user_id)
        try:
            send_message(user_id, "❌ Could not contact the phone.")
        except Exception:
            logger.exception("Could not send MacroDroid error to Telegram")


def request_photo(user_id):
    # Return control to Telegram immediately; trigger the phone in background.
    send_message(user_id, "📸 Taking photo…")
    executor.submit(trigger_camera, user_id)


# ============================================================
# PHOTO PROCESSING
# ============================================================

def process_uploaded_photo(user_id, image_bytes):
    try:
        # The user sees the photo first; AI analysis can take longer.
        send_photo_bytes(user_id, image_bytes, "📸 Photo captured.")

        # Channel failure should not prevent the user from getting analysis.
        try:
            send_photo_bytes(CHANNEL_ID, image_bytes, "📸 Phone camera")
        except Exception:
            logger.exception("Could not send photo to channel")

        try:
            send_message(user_id, "🤖 Analyzing image…")
            analysis = analyze_photo_bytes(image_bytes)
            send_long_message(user_id, "🤖 Analysis:\n\n" + analysis)
        except Exception as exc:
            logger.exception("Image analysis failed")
            send_message(
                user_id,
                "⚠️ The photo was delivered, but image analysis failed.\n"
                f"{type(exc).__name__}: {exc}",
            )

    except Exception:
        logger.exception("Photo processing failed for user=%s", user_id)


# ============================================================
# TELEGRAM WEBHOOK
# ============================================================

@app.post("/telegram/webhook")
def telegram_webhook():
    update = request.get_json(silent=True) or {}

    try:
        message = update.get("message")

        if message:
            user_id = (message.get("from") or {}).get("id")
            chat_id = (message.get("chat") or {}).get("id")
            text = (message.get("text") or "").strip()

            if not user_id or not chat_id:
                return jsonify(ok=True)

            if not is_allowed(user_id):
                send_message(chat_id, "⛔ Unauthorized.")
                return jsonify(ok=True)

            # Persistent keyboard / commands
            if text in {"/start", "/menu"}:
                send_control_panel(chat_id)

            elif text in {"/photo", "📸 Take Photo"}:
                request_photo(user_id)

            elif text in {"/id", "🆔 My ID"}:
                send_message(
                    chat_id,
                    f"Your Telegram ID: {user_id}",
                    reply_markup=persistent_keyboard(),
                )

            elif text in {"/help", "ℹ️ Help"}:
                send_message(
                    chat_id,
                    "Use 📸 Take Photo whenever you want a new photo.\n\n"
                    "/photo — take a photo\n"
                    "/menu — show the keyboard\n"
                    "/id — show your Telegram ID",
                    reply_markup=persistent_keyboard(),
                )

            else:
                send_message(
                    chat_id,
                    "Choose an action from the keyboard below.",
                    reply_markup=persistent_keyboard(),
                )

            return jsonify(ok=True)

        # Backward compatibility with the old inline button.
        callback = update.get("callback_query")
        if callback:
            user_id = (callback.get("from") or {}).get("id")
            callback_id = callback.get("id")
            data = callback.get("data")

            if not is_allowed(user_id):
                telegram_request(
                    "answerCallbackQuery",
                    data={
                        "callback_query_id": callback_id,
                        "text": "Unauthorized",
                        "show_alert": "true",
                    },
                )
                return jsonify(ok=True)

            telegram_request(
                "answerCallbackQuery",
                data={
                    "callback_query_id": callback_id,
                    "text": "Taking photo…",
                },
            )

            if data == "take_photo":
                request_photo(user_id)

            return jsonify(ok=True)

        return jsonify(ok=True)

    except Exception:
        logger.exception("Telegram webhook error")
        # Telegram should receive 200 so it does not aggressively resend
        # the same update while we inspect the Render logs.
        return jsonify(ok=True)


# ============================================================
# MACRODROID PHOTO UPLOAD
# ============================================================

@app.post("/photo/upload")
def photo_upload():
    try:
        secret = request.headers.get("X-Upload-Secret", "")

        if secret != PHONE_UPLOAD_SECRET:
            return jsonify(ok=False, error="Invalid upload secret"), 403

        user_id = request.args.get("user_id", type=int)

        if not user_id:
            return jsonify(ok=False, error="Missing user_id"), 400

        if not is_allowed(user_id):
            return jsonify(ok=False, error="Unauthorized user"), 403

        image_bytes = request.get_data(cache=False)

        if not image_bytes:
            return jsonify(ok=False, error="Empty image"), 400

        if len(image_bytes) > MAX_IMAGE_BYTES:
            return jsonify(ok=False, error="Image too large"), 413

        logger.info(
            "Photo upload accepted user=%s bytes=%s",
            user_id,
            len(image_bytes),
        )

        # Return to MacroDroid immediately, then do Telegram + AI in background.
        executor.submit(process_uploaded_photo, user_id, image_bytes)

        return jsonify(ok=True, accepted=True)

    except Exception as exc:
        logger.exception("Photo upload endpoint failed")
        return jsonify(ok=False, error=str(exc)), 500


# ============================================================
# HEALTH
# ============================================================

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
    # Local development only. Render starts the app with Gunicorn.
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=False)
