"""APIPedia TTS integration with a thread-safe local MP3 cache."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import threading
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


APIPEDIA_TTS_URL = "https://api.apipedia.id/v1/tts"
MAX_TEXT_LENGTH = 5000


def cache_filename(
    text: str,
    voice: str = "su-ID-TutiNeural",
) -> str:
    """Nama berkas deterministik untuk satu teks + voice (dipakai cache & audio bawaan)."""
    key = hashlib.sha256(f"{voice}\0{text.strip()}".encode("utf-8")).hexdigest()[:20]
    return f"tts_{key}.mp3"


def tts_servers() -> list[str]:
    """Urutan server APIPedia yang dicoba (env ``APIPEDIA_SERVERS``, default "1,2").

    APIPedia punya dua server TTS; bila server pertama sedang gangguan (mis. HTTP 503),
    server berikutnya dicoba agar audio tetap tersedia.
    """
    raw = os.getenv("APIPEDIA_SERVERS", "1,2")
    servers = [part.strip() for part in raw.split(",") if part.strip() in {"1", "2"}]
    return servers or ["1"]


def _request_tts(payload: bytes, api_key: str, server: str, timeout: float) -> bytes | None:
    request = Request(
        f"{APIPEDIA_TTS_URL}?output=audio&server={server}",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
            "User-Agent": "AKSARA-backend/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get_content_type()
            audio = response.read()
    except (HTTPError, URLError, TimeoutError, OSError):
        return None
    if content_type == "application/json" or not audio:
        return None
    return audio


def synthesize_audio(
    text: str,
    audio_dir: str | Path,
    api_key: str | None,
    voice: str = "su-ID-TutiNeural",
    timeout: float = 5.0,
) -> str | None:
    """Generate and cache one Sundanese MP3, returning its filename."""
    normalized = text.strip()
    if not normalized or not api_key or len(normalized) > MAX_TEXT_LENGTH:
        return None

    destination_dir = Path(audio_dir)
    try:
        destination_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None

    filename = cache_filename(normalized, voice)
    destination = destination_dir / filename
    if destination.exists() and destination.stat().st_size > 0:
        return filename

    payload = json.dumps({"text": normalized, "voice": voice, "bitrate": 96}).encode("utf-8")
    audio = None
    for server in tts_servers():
        audio = _request_tts(payload, api_key, server, timeout)
        if audio:
            break
    if not audio:
        return None

    # Gunakan berkas sementara unik per proses & thread supaya beberapa worker thread
    # Gunicorn yang menyintesis kata yang sama secara bersamaan tidak saling menimpa.
    temporary = destination.with_name(f"{filename}.{os.getpid()}.{threading.get_ident()}.part")
    try:
        temporary.write_bytes(audio)
        temporary.replace(destination)
    except OSError:
        temporary.unlink(missing_ok=True)
        return filename if (destination.exists() and destination.stat().st_size > 0) else None
    return filename
