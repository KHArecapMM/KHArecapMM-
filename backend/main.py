
import os
import re
import json
import time
import hmac
import hashlib
import asyncio
import logging
import tempfile
import shutil
import subprocess

from pathlib import Path

import edge_tts
from google import genai

from fastapi import (
    FastAPI,
    Header,
    HTTPException,
    File,
    Form,
    UploadFile
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, Response
from pydantic import BaseModel, Field

from telegram_auth import verify_telegram_init_data
from dubbing import dub_video


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("kharecapmm")


app = FastAPI(
    title="KHArecapMM Backend",
    version="0.4.0"
)


# =========================
# CONFIGURATION
# =========================

MAX_UPLOAD_SIZE = 10 * 1024 * 1024
MAX_OUTPUT_SIZE = 20 * 1024 * 1024

ALLOWED_VIDEO_TYPES = {
    "video/mp4",
    "video/quicktime",
    "video/webm",
    "video/x-matroska"
}

VOICES = {
    "female": "my-MM-NilarNeural",
    "male": "my-MM-ThihaNeural"
}

dubbing_lock = asyncio.Semaphore(1)


# =========================
# REQUEST MODELS
# =========================

class TranslationRequest(BaseModel):
    text: str = Field(min_length=1, max_length=3000)


class TTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    voice: str = "female"


class TelegramAuthRequest(BaseModel):
    init_data: str = Field(
        min_length=1,
        max_length=8192
    )


# =========================
# TELEGRAM AUTHENTICATION
# =========================

def get_allowed_user_ids():
    raw_ids = os.getenv("ALLOWED_USER_IDS", "")

    allowed_ids = set()

    for item in raw_ids.split(","):
        item = item.strip()

        if not item:
            continue

        if not re.fullmatch(r"[0-9]+", item):
            logger.error("Invalid ALLOWED_USER_IDS configuration")
            raise HTTPException(
                status_code=503,
                detail="Invalid user authorization configuration"
            )

        user_id = int(item)

        if user_id <= 0:
            raise HTTPException(
                status_code=503,
                detail="Invalid user authorization configuration"
            )

        allowed_ids.add(user_id)

    return allowed_ids


def authenticate_telegram(init_data: str):
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")

    if not bot_token:
        raise HTTPException(
            status_code=503,
            detail="Telegram authentication not configured"
        )

    try:
        user = verify_telegram_init_data(
            init_data,
            bot_token,
            max_age=86400
        )

    except ValueError:
        raise HTTPException(
            status_code=401,
            detail="Invalid Telegram authentication"
        ) from None

    allowed_ids = get_allowed_user_ids()

    if not allowed_ids:
        raise HTTPException(
            status_code=403,
            detail="No authorized users configured"
        )

    if user["id"] not in allowed_ids:
        raise HTTPException(
            status_code=403,
            detail="Access denied"
        )

    return user


def get_user_from_header(authorization: str):
    if not authorization.startswith("tma "):
        raise HTTPException(
            status_code=401,
            detail="Telegram authentication required"
        )

    init_data = authorization[4:].strip()

    if not init_data:
        raise HTTPException(
            status_code=401,
            detail="Missing Telegram authentication data"
        )

    return authenticate_telegram(init_data)


def get_request_user(
    authorization: str = "",
    init_data: str = ""
):
    # Support Telegram Authorization header.
    if authorization:
        return get_user_from_header(authorization)

    # Backward compatibility for multipart forms.
    if init_data:
        return authenticate_telegram(init_data)

    raise HTTPException(
        status_code=401,
        detail="Telegram authentication required"
    )


# =========================
# CONFIGURATION STATUS
# =========================

def dubbing_is_configured():
    try:
        allowed_ids = get_allowed_user_ids()
    except HTTPException:
        return False

    required_settings = (
        "TELEGRAM_BOT_TOKEN",
        "ASSEMBLYAI_API_KEY",
        "GEMINI_API_KEY"
    )

    return (
        all(os.getenv(name) for name in required_settings)
        and bool(allowed_ids)
        and bool(shutil.which("ffmpeg"))
    )


# =========================
# BASIC ENDPOINTS
# =========================

@app.get("/")
def root():
    return {
        "app": "KHArecapMM",
        "status": "online",
        "version": "0.4.0",
        "dubbing_enabled": dubbing_is_configured()
    }


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/status")
def status():
    return {
        "dubbing_enabled": dubbing_is_configured(),
        "translation_configured": bool(
            os.getenv("GEMINI_API_KEY")
            and os.getenv("TELEGRAM_BOT_TOKEN")
            and os.getenv("ALLOWED_USER_IDS")
        ),
        "tts_available": True
    }


# =========================
# TELEGRAM LOGIN
# =========================

@app.post("/api/auth/telegram")
def telegram_auth(request: TelegramAuthRequest):

    user = authenticate_telegram(request.init_data)

    return {
        "authenticated": True,
        "user_id": user["id"]
    }


# =========================
# TRANSLATION
# =========================

@app.post("/api/translate")
def translate(
    request: TranslationRequest,
    authorization: str = Header(default="")
):
    get_user_from_header(authorization)

    gemini_key = os.getenv("GEMINI_API_KEY")

    if not gemini_key:
        raise HTTPException(
            status_code=503,
            detail="Gemini API not configured"
        )

    try:
        with genai.Client(api_key=gemini_key) as client:
            response = client.models.generate_content(
                model=os.getenv(
                    "GEMINI_MODEL",
                    "gemini-2.5-flash"
                ),
                contents=(
                    "Translate the following text into "
                    "natural Myanmar (Burmese). "
                    "Return only the translation:\n"
                    + request.text
                )
            )

        translation = response.text

        if not translation:
            raise ValueError("Empty translation")

        return {"translation": translation}

    except Exception:
        logger.exception("Translation failed")

        raise HTTPException(
            status_code=502,
            detail="Translation provider error"
        ) from None


# =========================
# TEXT TO SPEECH
# =========================

@app.post("/api/tts")
async def text_to_speech(
    request: TTSRequest,
    authorization: str = Header(default="")
):
    get_user_from_header(authorization)

    if request.voice not in VOICES:
        raise HTTPException(
            status_code=400,
            detail="Voice must be female or male"
        )

    voice = VOICES[request.voice]

    async def audio_stream():
        communicate = edge_tts.Communicate(
            request.text,
            voice
        )

        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                yield chunk["data"]

    return StreamingResponse(
        audio_stream(),
        media_type="audio/mpeg",
        headers={
            "Content-Disposition":
            'attachment; filename="myanmar-voice.mp3"',
            "Cache-Control": "no-store"
        }
    )


# =========================
# VIDEO UPLOAD VALIDATION
# =========================

@app.post("/api/upload")
async def upload_video(
    video: UploadFile = File(...),
    init_data: str = Form(default=""),
    authorization: str = Header(default="")
):
    user = get_request_user(
        authorization,
        init_data
    )

    if video.content_type not in ALLOWED_VIDEO_TYPES:
        raise HTTPException(
            status_code=415,
            detail="Unsupported video type"
        )

    total_size = 0
    checksum = hashlib.sha256()

    try:
        while True:
            chunk = await video.read(1024 * 1024)

            if not chunk:
                break

            total_size += len(chunk)

            if total_size > MAX_UPLOAD_SIZE:
                raise HTTPException(
                    status_code=413,
                    detail="Maximum upload size is 10 MB"
                )

            checksum.update(chunk)

    finally:
        await video.close()

    if total_size == 0:
        raise HTTPException(
            status_code=400,
            detail="Empty video file"
        )

    return {
        "success": True,
        "message": "Video upload validation passed",
        "user_id": user["id"],
        "filename": video.filename,
        "size_bytes": total_size,
        "sha256": checksum.hexdigest(),
        "stored": False,
        "dubbing_started": False
    }


# =========================
# FFMPEG STATUS
# =========================

@app.get("/api/ffmpeg/status")
def ffmpeg_status():

    if not shutil.which("ffmpeg"):
        raise HTTPException(
            status_code=503,
            detail="FFmpeg not installed"
        )

    try:
        result = subprocess.run(
            ["ffmpeg", "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True
        )

        return {
            "available": True,
            "version": result.stdout.splitlines()[0],
            "audio_extraction_connected": True,
            "video_merge_connected": True
        }

    except Exception:
        logger.exception("FFmpeg check failed")

        raise HTTPException(
            status_code=503,
            detail="FFmpeg check failed"
        ) from None


# =========================
# VIDEO DUBBING
# =========================

@app.post("/api/dubbing")
async def process_dubbing(
    video: UploadFile = File(...),
    init_data: str = Form(default=""),
    voice: str = Form("female"),
    authorization: str = Header(default="")
):
    get_request_user(
        authorization,
        init_data
    )

    try:
        if voice not in VOICES:
            raise HTTPException(
                status_code=400,
                detail="Invalid voice"
            )

        if video.content_type != "video/mp4":
            raise HTTPException(
                status_code=415,
                detail="Only MP4 supported"
            )

        if dubbing_lock.locked():
            raise HTTPException(
                status_code=429,
                detail="Processor busy"
            )

        async with dubbing_lock:

            with tempfile.TemporaryDirectory() as folder:

                video_path = Path(folder) / "input.mp4"
                total_size = 0

                with open(video_path, "wb") as output_file:

                    while True:
                        chunk = await video.read(
                            1024 * 1024
                        )

                        if not chunk:
                            break

                        total_size += len(chunk)

                        if total_size > MAX_UPLOAD_SIZE:
                            raise HTTPException(
                                status_code=413,
                                detail="Maximum size is 10 MB"
                            )

                        output_file.write(chunk)

                if total_size == 0:
                    raise HTTPException(
                        status_code=400,
                        detail="Empty video"
                    )

                try:
                    result = await dub_video(
                        str(video_path),
                        folder,
                        voice
                    )

                    output = Path(result["output_path"])

                    if not output.is_file():
                        raise RuntimeError(
                            "Output video not found"
                        )

                    output_size = output.stat().st_size

                    if output_size == 0:
                        raise RuntimeError(
                            "Empty output video"
                        )

                    if output_size > MAX_OUTPUT_SIZE:
                        raise RuntimeError(
                            "Output video too large"
                        )

                    return Response(
                        content=output.read_bytes(),
                        media_type="video/mp4",
                        headers={
                            "Content-Disposition":
                            'attachment; filename="KHArecapMM.mp4"',
                            "Cache-Control": "no-store"
                        }
                    )

                except HTTPException:
                    raise

                except Exception:
                    logger.exception(
                        "Dubbing pipeline failed"
                    )

                    raise HTTPException(
                        status_code=502,
                        detail="Dubbing processing failed"
                    ) from None

    finally:
        await video.close()


# =========================
# CORS
# =========================

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://kharecapmm.github.io"
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=[
        "Content-Type",
        "Authorization"
    ]
)
