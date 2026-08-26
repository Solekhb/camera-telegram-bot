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

ALLOWED_USER_IDS = {
    8526567415,
    1300817834,
    5253414967,
    6952713984,
}


BOT_TOKEN = os.getenv(
    "BOT_TOKEN",
    "PUT_TELEGRAM_BOT_TOKEN_HERE"
)

CHANNEL_ID = os.getenv(
    "CHANNEL_ID",
    "@my_camera_channel"
)


# ============================================================
# TWO PHONES
# ============================================================

PHONE_1_WEBHOOK = os.getenv(
    "PHONE_1_WEBHOOK",
    "https://trigger.macrodroid.com/"
    "6285ddcd-232e-46db-8a3d-8fa4d27543b9/kamera"
)

PHONE_2_WEBHOOK = os.getenv(
    "PHONE_2_WEBHOOK",
    "https://trigger.macrodroid.com/"
    "4e278e25-33c2-4d36-b10c-5d3b366cb464/kamera"
)

PHONES = {
    "phone1": {
        "name": "📱 Phone 1",
        "webhook": PHONE_1_WEBHOOK,
    },

    "phone2": {
        "name": "📱 Phone 2",
        "webhook": PHONE_2_WEBHOOK,
    },
}


PHONE_UPLOAD_SECRET = os.getenv(
    "PHONE_UPLOAD_SECRET",
    "imtihon_rasm"
)


# ============================================================
# GEMINI
# ============================================================

GEMINI_API_KEY = os.getenv(
    "GEMINI_API_KEY",
    "PUT_GEMINI_API_KEY_HERE"
)

GEMINI_MODEL = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.7-flash"
)


DEFAULT_PROMPT = os.getenv(
    "GEMINI_PROMPT",
    """
Analyze this photograph carefully.

Describe what is visible in the image.
Identify important objects, people, text, surroundings,
and any other relevant details.

Be concise but informative.
""".strip()
)


MAX_IMAGE_BYTES = 15 * 1024 * 1024


# ============================================================
# FLASK
# ============================================================

app = Flask(__name__)

app.config["MAX_CONTENT_LENGTH"] = MAX_IMAGE_BYTES


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("camera_bot")


# ============================================================
# NETWORK
# ============================================================

http = requests.Session()

executor = ThreadPoolExecutor(
    max_workers=8
)

TELEGRAM_API = (
    f"https://api.telegram.org/bot{BOT_TOKEN}"
)


# ============================================================
# USER STATE
# ============================================================

# Which phone each Telegram user selected.
USER_SELECTED_PHONE = {}

# Custom prompt for each Telegram user.
USER_PROMPTS = {}

# Users currently entering a new prompt.
WAITING_FOR_PROMPT = set()


def get_selected_phone(user_id):

    return USER_SELECTED_PHONE.get(
        user_id,
        "phone1"
    )


def get_user_prompt(user_id):

    return USER_PROMPTS.get(
        user_id,
        DEFAULT_PROMPT
    )


# ============================================================
# SECURITY
# ============================================================

def is_allowed(user_id):

    return user_id in ALLOWED_USER_IDS


# ============================================================
# TELEGRAM REQUEST
# ============================================================

def telegram_request(
    method,
    *,
    data=None,
    files=None,
    timeout=(5, 45)
):

    response = http.post(
        f"{TELEGRAM_API}/{method}",
        data=data,
        files=files,
        timeout=timeout
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):

        raise RuntimeError(
            f"Telegram error: {result}"
        )

    return result


# ============================================================
# TELEGRAM KEYBOARD
# ============================================================

def main_keyboard():

    return {
        "keyboard": [

            [
                {
                    "text": "📱 Phone 1"
                },

                {
                    "text": "📱 Phone 2"
                }
            ],

            [
                {
                    "text": "📸 Take Photo"
                }
            ],

            [
                {
                    "text": "✏️ Change Prompt"
                },

                {
                    "text": "🧠 Show Prompt"
                }
            ],

            [
                {
                    "text": "♻️ Reset Prompt"
                },

                {
                    "text": "ℹ️ Help"
                }
            ],
        ],

        "resize_keyboard": True,

        "one_time_keyboard": False,

        "is_persistent": True,

        "input_field_placeholder":
            "Choose an action..."
    }


# ============================================================
# SEND MESSAGE
# ============================================================

def send_message(
    chat_id,
    text,
    keyboard=True
):

    data = {
        "chat_id": str(chat_id),
        "text": text
    }

    if keyboard:

        data["reply_markup"] = json.dumps(
            main_keyboard()
        )

    return telegram_request(
        "sendMessage",
        data=data
    )


# ============================================================
# LONG TELEGRAM MESSAGE
# ============================================================

def send_long_message(
    chat_id,
    text
):

    chunk_size = 3900

    for i in range(
        0,
        len(text),
        chunk_size
    ):

        send_message(
            chat_id,
            text[
                i:i + chunk_size
            ]
        )


# ============================================================
# SEND PHOTO
# ============================================================

def send_photo_bytes(
    chat_id,
    image_bytes,
    caption=None
):

    data = {
        "chat_id": str(chat_id)
    }

    if caption:

        data["caption"] = caption

    file_obj = io.BytesIO(
        image_bytes
    )

    file_obj.name = "camera.jpg"

    return telegram_request(

        "sendPhoto",

        data=data,

        files={
            "photo": (
                "camera.jpg",
                file_obj,
                "image/jpeg"
            )
        },

        timeout=(5, 90)
    )


# ============================================================
# GEMINI ANALYSIS
# ============================================================

def analyze_photo_bytes(
    image_bytes,
    prompt
):

    encoded = base64.b64encode(
        image_bytes
    ).decode("utf-8")


    payload = {

        "contents": [

            {

                "parts": [

                    {
                        "text": prompt
                    },

                    {

                        "inline_data": {

                            "mime_type":
                                "image/jpeg",

                            "data":
                                encoded
                        }
                    }
                ]
            }
        ]
    }


    response = http.post(

        (
            "https://generativelanguage.googleapis.com/"
            f"v1beta/models/"
            f"{GEMINI_MODEL}:generateContent"
        ),

        headers={

            "x-goog-api-key":
                GEMINI_API_KEY,

            "Content-Type":
                "application/json"
        },

        json=payload,

        timeout=(5, 120)
    )


    response.raise_for_status()

    result = response.json()


    try:

        return (
            result["candidates"][0]
            ["content"]
            ["parts"][0]
            ["text"]
        )

    except (
        KeyError,
        IndexError,
        TypeError
    ):

        raise RuntimeError(
            "Unexpected Gemini response: "
            f"{result}"
        )


# ============================================================
# TRIGGER SELECTED PHONE
# ============================================================

def trigger_camera(
    user_id,
    phone_id
):

    try:

        phone = PHONES[
            phone_id
        ]

        webhook = phone[
            "webhook"
        ]

        response = http.get(

            webhook,

            params={

                "request_user_id":
                    user_id,

                "phone_id":
                    phone_id
            },

            timeout=(4, 15)
        )


        logger.info(

            "MacroDroid trigger | "
            "user=%s | "
            "phone=%s | "
            "status=%s | "
            "response=%s",

            user_id,
            phone_id,
            response.status_code,
            response.text[:200]
        )


        if response.status_code != 200:

            send_message(

                user_id,

                f"❌ {phone['name']} "
                "did not accept the request."
            )


    except Exception:

        logger.exception(
            "MacroDroid trigger failed"
        )

        try:

            send_message(
                user_id,
                "❌ Could not contact the phone."
            )

        except Exception:

            pass


# ============================================================
# REQUEST PHOTO
# ============================================================

def request_photo(
    user_id
):

    phone_id = get_selected_phone(
        user_id
    )

    phone = PHONES[
        phone_id
    ]


    send_message(

        user_id,

        f"📸 Taking photo from "
        f"{phone['name']}..."
    )


    executor.submit(

        trigger_camera,

        user_id,

        phone_id
    )


# ============================================================
# PROCESS UPLOADED PHOTO
# ============================================================

def process_uploaded_photo(
    user_id,
    image_bytes,
    phone_id
):

    try:

        phone = PHONES.get(
            phone_id,
            {
                "name":
                    "📱 Phone"
            }
        )

        phone_name = phone[
            "name"
        ]


        # ================================================
        # SEND PHOTO TO USER
        # ================================================

        send_photo_bytes(

            user_id,

            image_bytes,

            f"📸 Captured from "
            f"{phone_name}"
        )


        # ================================================
        # SEND PHOTO TO CHANNEL
        # ================================================

        try:

            send_photo_bytes(

                CHANNEL_ID,

                image_bytes,

                f"📸 {phone_name}"
            )

        except Exception:

            logger.exception(
                "Could not send photo "
                "to channel"
            )


        # ================================================
        # ANALYZE
        # ================================================

        prompt = get_user_prompt(
            user_id
        )


        try:

            send_message(

                user_id,

                "🤖 Analyzing image..."
            )


            analysis = (
                analyze_photo_bytes(
                    image_bytes,
                    prompt
                )
            )


            send_long_message(

                user_id,

                "🤖 Analysis:\n\n"
                + analysis
            )


        except Exception as exc:

            logger.exception(
                "Image analysis failed"
            )


            send_message(

                user_id,

                "⚠️ Photo delivered, "
                "but image analysis failed.\n\n"
                f"{type(exc).__name__}: "
                f"{exc}"
            )


    except Exception:

        logger.exception(
            "Photo processing failed"
        )


# ============================================================
# TELEGRAM WEBHOOK
# ============================================================

@app.post(
    "/telegram/webhook"
)
def telegram_webhook():

    update = (
        request.get_json(
            silent=True
        )
        or {}
    )


    try:

        message = update.get(
            "message"
        )


        if not message:

            return jsonify(
                ok=True
            )


        user_id = (
            message
            .get(
                "from",
                {}
            )
            .get("id")
        )


        chat_id = (
            message
            .get(
                "chat",
                {}
            )
            .get("id")
        )


        text = (
            message
            .get(
                "text",
                ""
            )
            .strip()
        )


        if not user_id:

            return jsonify(
                ok=True
            )


        # ====================================================
        # AUTHORIZATION
        # ====================================================

        if not is_allowed(
            user_id
        ):

            send_message(

                chat_id,

                "⛔ Unauthorized.",

                keyboard=False
            )

            return jsonify(
                ok=True
            )


        # ====================================================
        # USER IS ENTERING NEW PROMPT
        # ====================================================

        if user_id in WAITING_FOR_PROMPT:

            if text == "/cancel":

                WAITING_FOR_PROMPT.discard(
                    user_id
                )

                send_message(
                    chat_id,
                    "❌ Prompt change cancelled."
                )

                return jsonify(
                    ok=True
                )


            if text.startswith("/"):

                send_message(

                    chat_id,

                    "Send the new prompt "
                    "as normal text.\n\n"
                    "Or use /cancel."
                )

                return jsonify(
                    ok=True
                )


            if len(text) < 3:

                send_message(

                    chat_id,

                    "❌ Prompt is too short."
                )

                return jsonify(
                    ok=True
                )


            USER_PROMPTS[
                user_id
            ] = text


            WAITING_FOR_PROMPT.discard(
                user_id
            )


            send_message(

                chat_id,

                "✅ Prompt updated successfully."
            )


            return jsonify(
                ok=True
            )


        # ====================================================
        # START / MENU
        # ====================================================

        if text in {
            "/start",
            "/menu"
        }:

            selected = (
                get_selected_phone(
                    user_id
                )
            )

            phone_name = (
                PHONES[
                    selected
                ]["name"]
            )


            send_message(

                chat_id,

                "📱 Camera Control\n\n"
                f"Selected device: "
                f"{phone_name}"
            )


        # ====================================================
        # PHONE 1
        # ====================================================

        elif text == "📱 Phone 1":

            USER_SELECTED_PHONE[
                user_id
            ] = "phone1"


            send_message(

                chat_id,

                "✅ Phone 1 selected."
            )


        # ====================================================
        # PHONE 2
        # ====================================================

        elif text == "📱 Phone 2":

            USER_SELECTED_PHONE[
                user_id
            ] = "phone2"


            send_message(

                chat_id,