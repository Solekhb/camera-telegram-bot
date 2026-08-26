# Camera Telegram Bot — Render deployment

## Files

- `app.py` — Flask webhook service
- `requirements.txt` — Python packages
- `render.yaml` — Render Blueprint
- `setup_telegram.py` — one-time Telegram webhook/command setup

## Telegram UI

Authorized users receive a persistent reply keyboard:

- 📸 Take Photo
- 🆔 My ID
- ℹ️ Help

They can also use `/photo`, `/menu`, `/id`, and `/help`.

## MacroDroid variables

Create a MacroDroid **Integer** variable:

`request_user_id`

In the **Webhook (URL)** trigger:

1. Identifier: `kamera`
2. Enable **Variable Whitelist**
3. Allow `request_user_id`

The server calls the MacroDroid webhook as:

`.../kamera?request_user_id=123456789`

## MacroDroid actions

1. **Take Picture**
   - save the image to a known location, for example `/storage/emulated/0/DCIM/latest_camera.jpg`
2. **Wait**
   - start with 1–2 seconds if the Take Picture action returns before the file is fully written
3. **HTTP Request**
   - Method: `POST`
   - URL: `https://YOUR-SERVICE.onrender.com/photo/upload`
   - Query parameter:
     - `user_id` = `[v=request_user_id]`
   - Header:
     - `X-Upload-Secret` = same value as `PHONE_UPLOAD_SECRET` in Render
   - Content-Type: `image/jpeg`
   - Body: existing file `/storage/emulated/0/DCIM/latest_camera.jpg`

## Render

Create a Web Service from the GitHub repository.

Build command:

`pip install -r requirements.txt`

Start command:

`gunicorn app:app --workers 1 --threads 8 --timeout 180 --bind 0.0.0.0:$PORT`

Health check:

`/health`

Add environment variables:

- `BOT_TOKEN`
- `CHANNEL_ID`
- `MACRODROID_WEBHOOK`
- `PHONE_UPLOAD_SECRET`
- `GEMINI_API_KEY`
- `GEMINI_MODEL`

After deployment, configure Telegram from a Render Shell or your own computer:

`BOT_TOKEN=... python setup_telegram.py https://YOUR-SERVICE.onrender.com`
