import os
import secrets
import edge_tts
import shutil
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from google import genai

app = FastAPI(
    title="KHArecapMM Backend",
    version="0.3.0"
)


class TranslationRequest(BaseModel):
    text: str = Field(min_length=1, max_length=3000)


class TTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    voice: str = "female"


def check_access(x_app_key: str):
    access_key = os.getenv("APP_ACCESS_KEY", "")

    if not access_key or not secrets.compare_digest(
        x_app_key, access_key
    ):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized"
        )


def dubbing_is_configured():
    required_settings = (
        "APP_ACCESS_KEY",
        "ASSEMBLYAI_API_KEY",
        "GEMINI_API_KEY"
    )
    return all(os.getenv(name) for name in required_settings) and bool(
        shutil.which("ffmpeg")
    )
@app.get("/")
def root():
    return {
        "app": "KHArecapMM",
        "status": "online",
        "version": "0.3.0",
"dubbing_enabled": dubbing_is_configured(),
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
            and os.getenv("APP_ACCESS_KEY")
        ),
        "tts_available": True
    }


@app.post("/api/translate")
def translate(
    request: TranslationRequest,
    x_app_key: str = Header(default="")
):
    check_access(x_app_key)

    gemini_key = os.getenv("GEMINI_API_KEY")

    if not gemini_key:
        raise HTTPException(
            status_code=503,
            detail="Gemini API not configured"
        )

    try:
        with genai.Client(api_key=gemini_key) as client:
            response = client.models.generate_content(
                model="gemini-2.5-flash",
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
        raise HTTPException(
            status_code=502,
            detail="Translation provider error"
        )


@app.post("/api/tts")
async def text_to_speech(
    request: TTSRequest,
    x_app_key: str = Header(default="")
):
    check_access(x_app_key)

    voices = {
        "female": "my-MM-NilarNeural",
        "male": "my-MM-ThihaNeural"
    }

    if request.voice not in voices:
        raise HTTPException(
            status_code=400,
            detail="Voice must be female or male"
        )

    voice = voices[request.voice]

    async def audio_stream():
        try:
            communicate = edge_tts.Communicate(
                request.text,
                voice
            )

            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    yield chunk["data"]

        except Exception:
            return

    return StreamingResponse(
        audio_stream(),
        media_type="audio/mpeg",
        headers={
            "Content-Disposition":
            'attachment; filename="myanmar-voice.mp3"'
        }
    )
from telegram_auth import verify_telegram_init_data


class TelegramAuthRequest(BaseModel):
    init_data: str = Field(
        min_length=1,
        max_length=8192
    )


@app.post("/api/auth/telegram")
def telegram_auth(request: TelegramAuthRequest):

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")

    if not bot_token:
        raise HTTPException(
            status_code=503,
            detail="Telegram authentication not configured"
        )

    try:
        user = verify_telegram_init_data(
            request.init_data,
            bot_token
        )

    except ValueError:
        raise HTTPException(
            status_code=401,
            detail="Invalid Telegram authentication"
        )

    return {
        "authenticated": True,
        "user_id": user["id"]
    }
import hashlib

from fastapi import File, Form, UploadFile


MAX_UPLOAD_SIZE = 10 * 1024 * 1024

ALLOWED_VIDEO_TYPES = {
    "video/mp4",
    "video/quicktime",
    "video/webm",
    "video/x-matroska"
}


@app.post("/api/upload")
async def upload_video(
    video: UploadFile = File(...),
    init_data: str = Form(...)
):
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")

    if not bot_token:
        raise HTTPException(
            status_code=503,
            detail="Telegram authentication not configured"
        )

    try:
        user = verify_telegram_init_data(
            init_data,
            bot_token
        )
    except ValueError:
        raise HTTPException(
            status_code=401,
            detail="Invalid Telegram authentication"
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
import subprocess
import shutil

from video_processing import (
    extract_audio,
    merge_voiceover
)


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
        raise HTTPException(
            status_code=503,
            detail="FFmpeg check failed"
        )
import asyncio
import tempfile

from pathlib import Path
from fastapi.responses import Response
from dubbing import dub_video


dubbing_lock = asyncio.Semaphore(1)


@app.post("/api/dubbing")
async def process_dubbing(
    video: UploadFile = File(...),
    init_data: str = Form(...),
    voice: str = Form("female"),
    x_app_key: str = Header(default="")
):

    try:
        check_access(x_app_key)

        bot_token = os.getenv(
            "TELEGRAM_BOT_TOKEN"
        )

        if not bot_token:
            raise HTTPException(
                status_code=503,
                detail="Telegram not configured"
            )

        try:
            verify_telegram_init_data(
                init_data,
                bot_token
            )
        except ValueError:
            raise HTTPException(
                status_code=401,
                detail="Invalid Telegram authentication"
            )

        if voice not in {"male", "female"}:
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

                with open(video_path, "wb") as f:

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

                        f.write(chunk)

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

                    output = Path(
                        result["output_path"]
                    )

                    if output.stat().st_size > 20 * 1024 * 1024:
                        raise RuntimeError(
                            "Output too large"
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

                except Exception:
                    import logging
                    logging.exception("Dubbing pipeline failed")

                    raise HTTPException(
                        status_code=502,
                        detail="Dubbing processing failed"
                    )

                    import logging
                    logging.exception("Dubbing pipeline failed")

                    raise HTTPException(
                        status_code=502,
                        detail="Dubbing processing failed"
                    )


    finally:
        await video.close()
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://kharecapmm.github.io"
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-App-Key"]
)
