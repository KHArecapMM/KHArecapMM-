import subprocess
from pathlib import Path


def run_ffmpeg(args, timeout=120):
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                *args
            ],
            check=True,
            timeout=timeout,
            capture_output=True,
            text=True
        )

    except FileNotFoundError:
        raise RuntimeError("FFmpeg not found")

    except subprocess.TimeoutExpired:
        raise RuntimeError("FFmpeg timed out")

    except subprocess.CalledProcessError:
        raise RuntimeError("FFmpeg processing failed")


def extract_audio(video_path, audio_path):

    if not Path(video_path).is_file():
        raise ValueError("Video file not found")

    run_ffmpeg([
        "-i", video_path,
        "-map", "0:a:0",
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        "-c:a", "pcm_s16le",
        audio_path
    ])

    if not Path(audio_path).is_file():
        raise RuntimeError("Audio extraction failed")

    return audio_path


def merge_voiceover(
    video_path,
    voice_path,
    output_path
):

    if not Path(video_path).is_file():
        raise ValueError("Video file not found")

    if not Path(voice_path).is_file():
        raise ValueError("Voice file not found")

    run_ffmpeg([
        "-i", video_path,
        "-i", voice_path,
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "28",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        "-shortest",
        output_path
    ], timeout=180)

    if not Path(output_path).is_file():
        raise RuntimeError("Video processing failed")

    return output_path
