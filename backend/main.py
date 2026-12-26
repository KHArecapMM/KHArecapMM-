import os
import secrets

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from google import genai

app = FastAPI(
    title="KHArecapMM Backend",
    version="0.2.0"
)


class TranslationRequest(BaseModel):
    text: str = Field(min_length=1, max_length=3000)


@app.get("/")
def root():
    return {
        "app": "KHArecapMM",
        "status": "online",
        "dubbing_enabled": False
    }


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/status")
def status():
    return {
        "dubbing_enabled": False,
        "translation_configured": bool(
            os.getenv("GEMINI_API_KEY")
            and os.getenv("APP_ACCESS_KEY")
        )
    }


@app.post("/api/translate")
def translate(
    request: TranslationRequest,
    x_app_key: str = Header(default="")
):
    access_key = os.getenv("APP_ACCESS_KEY", "")

    if not access_key or not secrets.compare_digest(
        x_app_key, access_key
    ):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized"
        )

    gemini_key = os.getenv("GEMINI_API_KEY")

    if not gemini_key:
        raise HTTPException(
            status_code=503,
            detail="Gemini API is not configured"
        )

    try:
        client = genai.Client(api_key=gemini_key)

        response = client.interactions.create(
            model="gemini-helium",
            input=(
                "Translate the following text into natural "
                "Myanmar (Burmese). Return only the translation:\n"
                + request.text
            )
        )

        translation = response.output_text

        if not translation:
            raise ValueError("Empty translation")

        return {"translation": translation}

    except Exception:
        raise HTTPException(
            status_code=502,
            detail="Translation provider error"
        )
