import os
import asyncio
from pathlib import Path

import assemblyai as aai
import edge_tts

from google import genai

from video_processing import (
    extract_audio,
    run_ffmpeg
)


VOICES = {
    "female": "my-MM-NilarNeural",
    "male": "my-MM-ThihaNeural"
}


def transcribe_audio(audio_path):

    api_key = os.getenv(
        "ASSEMBLYAI_API_KEY"
    )

    if not api_key:
        raise RuntimeError(
            "AssemblyAI API key missing"
        )

    aai.settings.api_key = api_key

    transcriber = aai.Transcriber()

    transcript = transcriber.transcribe(
        str(audio_path)
    )

    if transcript.status == aai.TranscriptStatus.error:
        raise RuntimeError(
            "Transcription failed"
        )

    if not transcript.text:
        raise RuntimeError(
            "No speech detected"
        )

    return transcript.text


def translate_to_myanmar(text):

    api_key = os.getenv(
        "GEMINI_API_KEY"
    )

    if not api_key:
        raise RuntimeError(
            "Gemini API key missing"
        )

    with genai.Client(api_key=api_key) as client:

        response = client.models.generate_content(
            model=os.getenv(
                "GEMINI_MODEL",
                "gemini-2.5-flash"
            ),
            contents=(
                "Translate the following text into "
                "natural spoken Burmese. "
                "Preserve the original meaning. "
                "Return only the translated text:\n"
                + text
            )
        )

        translated = response.text

    if not translated:
        raise RuntimeError(
            "Translation failed"
        )

    return translated


async def generate_voice(
    text,
    output_path,
    voice="female"
):

    if voice not in VOICES:
        raise ValueError("Invalid voice")

    communicate = edge_tts.Communicate(
        text,
        VOICES[voice]
    )

    await asyncio.wait_for(
        communicate.save(str(output_path)),
        timeout=120
    )

    if not Path(output_path).is_file():
        raise RuntimeError(
            "Voice generation failed"
        )

    if Path(output_path).stat().st_size == 0:
        raise RuntimeError("Empty audio")

    return str(output_path)


async def dub_video(
    video_path,
    work_dir,
    voice="female"
):

    folder = Path(work_dir)
    folder.mkdir(
        parents=True,
        exist_ok=True
    )

    audio_path = folder / "original.wav"
    voice_path = folder / "myanmar.mp3"
    output_path = folder / "dubbed.mp4"

    original_text = await asyncio.to_thread(
        extract_audio,
        str(video_path),
        str(audio_path)
    )

    original_text = await asyncio.to_thread(
        transcribe_audio,
        str(audio_path)
    )

    translated_text = await asyncio.to_thread(
        translate_to_myanmar,
        original_text
    )

    await generate_voice(
        translated_text,
        voice_path,
        voice
    )

    await asyncio.to_thread(
        run_ffmpeg,
        [
            "-i", str(video_path),
            "-i", str(voice_path),
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "28",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-af", "apad",
            "-shortest",
            "-movflags", "+faststart",
            str(output_path)
        ],
        180
    )

    if not output_path.is_file():
        raise RuntimeError(
            "Video output failed"
        )

    if output_path.stat().st_size == 0:
        raise RuntimeError("Empty video")

    return {
        "original_text": original_text,
        "translated_text": translated_text,
        "output_path": str(output_path)
    }
