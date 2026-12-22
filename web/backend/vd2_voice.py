"""Local-only VD2 speech recognition. No audio files, persistent worker or external APIs."""
import io
import os
from pathlib import Path
import subprocess
from threading import BoundedSemaphore
import wave

from flask import Blueprint, Response, request

voice_api = Blueprint("vd2_voice", __name__)
LANGUAGES = {"en-US": "en", "fr-FR": "fr", "ru-RU": "ru", "zh-CN": "zh"}
RATE = 16000
MAX_BYTES = 61 * RATE * 2  # 60 s note plus codec padding
_worker = BoundedSemaphore(1)


def transcribe(pcm, language):
    directory = Path(os.environ["LOCALAPPDATA"]) / "Pyconlyse" / "speech"
    cli = directory / "b5907" / "Release" / "whisper-cli.exe"
    model = directory / "ggml-base.bin"
    if not cli.is_file() or not model.is_file():
        raise FileNotFoundError("Whisper is not installed")
    audio = io.BytesIO()
    with wave.open(audio, "wb") as stream:
        stream.setparams((1, 2, RATE, 0, "NONE", "NONE"))
        stream.writeframes(pcm)
    # A wider search improved Mandarin word choice in the short-clip check.
    beam = "5" if language == "zh-CN" else "1"
    result = subprocess.run(
        [str(cli), "-m", str(model), "-l", LANGUAGES[language], "-t", "2",
         "-np", "-nt", "-bo", "1", "-bs", beam, "-nf", "-otxt", "-of", "-", "-f", "-"],
        input=audio.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=75, check=True, cwd=directory,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )
    return " ".join(result.stdout.decode("utf-8").split())[:4000]


def _reply(message, status):
    return Response(message, status=status, mimetype="text/plain", headers={"Cache-Control": "no-store"})


@voice_api.post("/api/pump-probe-vd2/voice/transcribe/<language>")
def voice_transcript(language):
    from auth import browser_session

    if not request.is_secure or request.headers.get("Origin") != request.host_url.rstrip("/"):
        return _reply("Use the HTTPS site on Everest.", 403)
    claims = browser_session()
    if claims is None or claims.get("password_change_required"):
        return _reply("Sign in again before transcribing.", 401)
    if language not in LANGUAGES or request.mimetype != "application/octet-stream":
        return _reply("Unsupported recording or language.", 400)
    size = request.content_length
    if not size or size > MAX_BYTES or size % 2:
        return _reply("Use a voice recording of up to 60 seconds.", 413)
    pcm = request.get_data(cache=False)
    if len(pcm) != size:
        return _reply("Incomplete recording.", 400)
    if not _worker.acquire(blocking=False):
        return _reply("Whisper is busy. Retry in a moment.", 429)
    try:
        text = transcribe(pcm, language)
    except subprocess.TimeoutExpired:
        return _reply("Transcription timed out. Retry or use a shorter recording.", 504)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return _reply("Whisper is unavailable on Everest.", 503)
    finally:
        _worker.release()
    if not text:
        return _reply("No speech detected. Check the recording and language.", 422)
    return _reply(text, 200)
