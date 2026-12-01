"""Flask API for recognizing, transliterating, and looking up Aksara Sunda."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix

try:  # Supports both ``python -m backend.app`` and local test execution.
    from .audio_service import cache_filename, synthesize_audio
    from .db import connect, find_word, remember_audio
    from .google_translate import translate_sundanese_to_indonesian
    from .rate_limit import RateLimiter
    from .translator import transliterate
except ImportError:  # pragma: no cover - exercised by the local runner
    from audio_service import cache_filename, synthesize_audio
    from db import connect, find_word, remember_audio
    from google_translate import translate_sundanese_to_indonesian
    from rate_limit import RateLimiter
    from translator import transliterate


DEFAULT_MAX_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
MAX_OCR_SIDE = 2400
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
AUDIO_CACHE_SECONDS = 30 * 24 * 3600  # nama berkas audio = hash teks + voice, jadi isinya tidak berubah

# Terjemahan dan TTS adalah panggilan jaringan yang saling bebas; dijalankan paralel
# supaya waktu tunggu terburuk = max(timeout), bukan jumlah keduanya.
_NETWORK_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="aksara-net")

# Koreksi berbasis kamus: jumlah kandidat beam search dan selisih log-probabilitas
# maksimum terhadap kandidat teratas agar alternatif masih dianggap masuk akal.
# Uji sintetis 780 render kata kamus: akurasi 95,8% -> 97,8%, tanpa bacaan benar yang rusak.
LEXICON_CANDIDATES = 8
LEXICON_MAX_LOGPROB_GAP = 6.0
SEED_AUDIO_DIR = Path(__file__).resolve().parent / "audio_seed"
FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"

# Modul pengenalan (`aksara`) ada di ../vision. Dengan ini PYTHONPATH tidak wajib diatur manual.
_VISION_DIR = Path(__file__).resolve().parent.parent / "vision"
if _VISION_DIR.is_dir() and str(_VISION_DIR) not in sys.path:
    sys.path.insert(0, str(_VISION_DIR))


def writable_dir(preferred: Path) -> Path:
    """Folder untuk cache audio. Jika folder pilihan tidak bisa ditulis (mis. filesystem
    read-only di serverless), pakai folder sementara."""
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        probe = preferred / ".write_test"
        probe.write_bytes(b"")
        probe.unlink()
        return preferred
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "aksara_audio"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def character_details(chars: list[dict]) -> list[dict]:
    """Ubah keluaran transliterator ke bentuk yang dibaca frontend (kontrak v0.3)."""
    return [
        {
            "aksara": item.get("glyph", ""),
            "reading": item.get("latin", ""),
            "category": item.get("category", ""),
            "explanation": item.get("explanation", ""),
        }
        for item in chars
    ]


def resolve_meaning(
    word: dict | None,
    latin: str,
    is_single_cluster: bool,
    google_key: str,
    google_script_url: str,
    translate_timeout: float = 5.0,
) -> tuple[str | None, str | None, str | None]:
    """Tentukan makna beserta asalnya: kamus, mirip, terjemahan, atau bacaan.

    ``mirip`` wajib dibedakan dari ``kamus``: tebakan kemiripan tidak boleh
    tampil sebagai makna pasti ("aksara ini berarti nama jalan X").
    """
    if word and word.get("meaning"):
        exact = word.get("match") == "exact"
        return word["meaning"], ("kamus" if exact else "mirip"), (None if exact else word.get("latin"))
    if is_single_cluster:
        # Satu gugus: tidak ada kata yang bisa dicari, jadi tampilkan bacaannya saja.
        return latin, "bacaan", None
    translated = translate_sundanese_to_indonesian(
        latin, google_key, google_script_url, timeout=translate_timeout
    )
    return (translated, "terjemahan", None) if translated else (None, None, None)


def lexicon_correction(
    connection,
    candidates: list[dict] | None,
    max_gap: float = LEXICON_MAX_LOGPROB_GAP,
) -> tuple[str, dict] | None:
    """Pilih kandidat beam search yang hampir sama mungkinnya dan cocok PERSIS dengan kamus.

    Hanya kecocokan persis yang dipakai; kemiripan (fuzzy) tetap ditangani ``find_word``
    pada bacaan asli supaya tebakan tidak tampil sebagai bacaan pasti.
    """
    if not candidates:
        return None
    top = float(candidates[0].get("log_prob", 0.0))
    for candidate in candidates:
        text = candidate.get("text", "")
        if top - float(candidate.get("log_prob", 0.0)) > max_gap:
            break
        if not text.strip():
            continue
        word = find_word(connection, text, transliterate(text).latin)
        if word and word.get("match") == "exact":
            return text, word
    return None


def cached_audio(filename: str | None, audio_dir: str) -> str | None:
    """Nama berkas audio yang benar-benar ada di disk (tautan mati => None)."""
    if not filename:
        return None
    path = Path(audio_dir) / Path(filename).name
    return path.name if path.is_file() and path.stat().st_size > 0 else None


def install_seed_audio(target: Path, source: Path = SEED_AUDIO_DIR) -> int:
    """Salin audio bawaan ke folder cache.

    Host dengan disk ephemeral (mis. Render free) kehilangan isi cache setiap
    restart. Berkas audio untuk kata yang sudah ada di kamus ikut dibundel ke
    image supaya tautan audio tidak mati; suara untuk kata baru tetap dibuat
    lewat APIPedia saat tersedia.
    """
    if not source.is_dir():
        return 0
    copied = 0
    for item in sorted(source.glob("*.mp3")):
        destination = target / item.name
        if destination.exists() and destination.stat().st_size > 0:
            continue
        try:
            shutil.copyfile(item, destination)
            copied += 1
        except OSError:
            continue
    return copied


def _future_result(future, default, app: Flask):
    """Hasil panggilan jaringan di thread pool; galat tak terduga tidak menggagalkan respons."""
    try:
        return future.result()
    except Exception:
        app.logger.exception("network helper failed")
        return default


def _model_ready() -> bool:
    try:
        from aksara.recognize import is_ready
    except Exception:
        return False
    return is_ready()


def _warmup_model(app: Flask) -> None:
    try:
        from aksara.recognize import warmup
        warmup()
        app.logger.info("model siap")
    except Exception:
        app.logger.exception("warmup model gagal; model akan dimuat saat permintaan pertama")


def load_env_file(path: Path) -> None:
    """Load simple KEY=value settings without overriding real environment vars."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    root = Path(__file__).resolve().parent
    load_env_file(root / ".env")
    app.config.from_mapping(
        MAX_CONTENT_LENGTH=int(os.getenv("AKSARA_MAX_UPLOAD_BYTES", DEFAULT_MAX_BYTES)),
        DATABASE=str(root / "data" / "vocab.db"),
        AUDIO_DIR=os.getenv("AKSARA_AUDIO_DIR", str(root / "audio")),
        APIPEDIA_API_KEY=os.getenv("APIPEDIA_API_KEY", ""),
        APIPEDIA_VOICE=os.getenv("APIPEDIA_VOICE", "su-ID-TutiNeural"),
        GOOGLE_TRANSLATE_SCRIPT_URL=os.getenv("GOOGLE_TRANSLATE_SCRIPT_URL", ""),
        GOOGLE_TRANSLATE_API_KEY=os.getenv("GOOGLE_TRANSLATE_API_KEY", ""),
        TTS_TIMEOUT=float(os.getenv("AKSARA_TTS_TIMEOUT", "5")),
        TRANSLATE_TIMEOUT=float(os.getenv("AKSARA_TRANSLATE_TIMEOUT", "5")),
        MAX_IMAGE_PIXELS=int(os.getenv("AKSARA_MAX_IMAGE_PIXELS", str(MAX_IMAGE_PIXELS))),
        SERVE_FRONTEND=os.getenv("AKSARA_SERVE_FRONTEND", "") == "1",
        FRONTEND_DIR=os.getenv("AKSARA_FRONTEND_DIR", str(FRONTEND_DIST)),
        ALLOW_API_DEBUG=os.getenv("AKSARA_ALLOW_API_DEBUG", "") == "1",
        # Batas /api/recognize per IP per menit (0 = nonaktif).
        RATE_LIMIT_PER_MINUTE=int(os.getenv("AKSARA_RATE_LIMIT_PER_MINUTE", "30")),
        # Jumlah reverse proxy tepercaya di depan app (Render/Railway/cloudflared = 1).
        # Dipakai untuk membaca IP klien asli dari X-Forwarded-For.
        PROXY_HOPS=int(os.getenv("AKSARA_PROXY_HOPS", "0")),
        PRELOAD_MODEL=os.getenv("AKSARA_PRELOAD_MODEL", "") == "1",
    )
    if test_config:
        app.config.update(test_config)

    if app.config["PROXY_HOPS"] > 0:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=app.config["PROXY_HOPS"])
    limiter = RateLimiter(app.config["RATE_LIMIT_PER_MINUTE"], window_seconds=60.0)

    if app.config["PRELOAD_MODEL"]:
        # Di latar belakang supaya health check tetap cepat; permintaan yang datang
        # selama pemuatan menunggu kunci di `aksara.recognize._load`.
        threading.Thread(target=_warmup_model, args=(app,), name="aksara-warmup", daemon=True).start()

    @app.after_request
    def add_cors_headers(response):
        # Development-friendly default; set AKSARA_CORS_ORIGIN explicitly in deployment.
        allowed_origin = os.getenv("AKSARA_CORS_ORIGIN", "*")
        response.headers["Access-Control-Allow-Origin"] = allowed_origin
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        if allowed_origin != "*":
            response.headers["Vary"] = "Origin"
        return response

    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    app.config["AUDIO_DIR"] = str(writable_dir(Path(app.config["AUDIO_DIR"])))
    install_seed_audio(Path(app.config["AUDIO_DIR"]))

    @app.errorhandler(413)
    def too_large(_error):
        return jsonify(success=False, message="Berkas terlalu besar"), 413

    @app.get("/healthz")
    def healthz():
        """Untuk health check host (Render/Cloud Run) dan verifikasi setelah deploy."""
        return jsonify(
            status="ok",
            model=os.path.basename(os.environ.get("AKSARA_MODEL", "aksara_crnn.keras")),
            model_ready=_model_ready(),
        )

    @app.post("/api/recognize")
    def recognize_endpoint():
        allowed, retry_after = limiter.hit(request.remote_addr or "unknown")
        if not allowed:
            response = jsonify(
                success=False, message="Terlalu banyak permintaan. Coba lagi sebentar lagi."
            )
            response.status_code = 429
            response.headers["Retry-After"] = str(retry_after)
            return response

        uploaded = request.files.get("image")
        if uploaded is None or not uploaded.filename:
            return jsonify(success=False, message="Field image wajib diisi"), 400
        if uploaded.mimetype not in ALLOWED_IMAGE_TYPES:
            return jsonify(success=False, message="Tipe gambar harus JPEG, PNG, atau WebP"), 415

        data = uploaded.read()
        try:
            import cv2
            import numpy as np
            image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        except ImportError:
            return jsonify(success=False, message="Dependensi image processing belum terpasang"), 500
        if image is None:
            return jsonify(success=False, message="Berkas bukan gambar yang valid"), 400
        ih, iw = image.shape[:2]
        if ih * iw > app.config["MAX_IMAGE_PIXELS"]:
            return jsonify(success=False, message="Resolusi gambar terlalu besar"), 413
        if max(ih, iw) > MAX_OCR_SIDE:
            scale = MAX_OCR_SIDE / max(ih, iw)
            image = cv2.resize(
                image,
                (max(1, int(iw * scale)), max(1, int(ih * scale))),
                interpolation=cv2.INTER_AREA,
            )

        want_debug = bool(
            app.config.get("ALLOW_API_DEBUG")
            and (request.args.get("debug") == "1" or request.form.get("debug") == "1")
        )
        try:
            from aksara.recognize import recognize
            result = recognize(image, debug=want_debug, candidates=LEXICON_CANDIDATES)
        except Exception:
            app.logger.exception("recognition failed")
            return jsonify(success=False, message="Gagal memproses gambar"), 500

        aksara = result.get("aksara", "")
        confidence = float(result.get("confidence", 0.0))
        min_char_confidence = float(result.get("min_char_confidence", confidence))
        debug_payload = {"debug": result["debug"]} if (want_debug and "debug" in result) else {}
        if not aksara.strip():
            return jsonify(
                success=False,
                aksara="",
                latin=None,
                meaning=None,
                meaning_source=None,
                matched_latin=None,
                audio_url=None,
                character_details=[],
                confidence=confidence,
                min_char_confidence=min_char_confidence,
                **debug_payload,
            )

        ocr_aksara = aksara
        translated = transliterate(aksara)
        connection = connect(app.config["DATABASE"])
        try:
            word = find_word(connection, aksara, translated.latin)
            if not (word and word.get("match") == "exact"):
                corrected = lexicon_correction(connection, result.get("candidates"))
                if corrected:
                    aksara, word = corrected
                    translated = transliterate(aksara)
            exact_word = word if (word and word.get("match") == "exact") else None
            audio_file = cached_audio(
                exact_word.get("audio_file") if exact_word else None, app.config["AUDIO_DIR"]
            )
            if not audio_file:
                # Audio bawaan memakai nama deterministik yang sama dengan TTS.
                audio_file = cached_audio(
                    cache_filename(translated.latin, app.config["APIPEDIA_VOICE"]),
                    app.config["AUDIO_DIR"],
                )
            # Terjemahan (bila kata tak ada di kamus) dan TTS (bila audio belum ada)
            # berjalan bersamaan di thread pool.
            meaning_future = _NETWORK_POOL.submit(
                resolve_meaning,
                word,
                translated.latin,
                len(translated.chars) <= 1,
                app.config["GOOGLE_TRANSLATE_API_KEY"],
                app.config["GOOGLE_TRANSLATE_SCRIPT_URL"],
                translate_timeout=app.config["TRANSLATE_TIMEOUT"],
            )
            audio_future = None
            if not audio_file:
                audio_future = _NETWORK_POOL.submit(
                    synthesize_audio,
                    translated.latin,
                    app.config["AUDIO_DIR"],
                    app.config["APIPEDIA_API_KEY"],
                    app.config["APIPEDIA_VOICE"],
                    timeout=app.config["TTS_TIMEOUT"],
                )
            meaning, meaning_source, matched_latin = _future_result(
                meaning_future, (None, None, None), app
            )
            if audio_future is not None:
                audio_file = _future_result(audio_future, None, app)
                # Simpan nama berkas hanya pada kecocokan persis agar tidak salah mengaitkan audio kata mirip.
                if audio_file and exact_word and exact_word.get("aksara") == aksara:
                    remember_audio(connection, aksara, audio_file)
            if not audio_file and exact_word and exact_word.get("latin"):
                # TTS gagal/mati: pakai audio kata kamusnya (mis. "aceh" untuk bacaan
                # "jalan aceh") daripada tidak ada audio sama sekali.
                audio_file = cached_audio(
                    cache_filename(exact_word["latin"], app.config["APIPEDIA_VOICE"]),
                    app.config["AUDIO_DIR"],
                )
        finally:
            connection.close()
        audio_url = f"/audio/{audio_file}" if audio_file else None
        return jsonify(
            success=True,
            aksara=aksara,
            latin=translated.latin,
            meaning=meaning,
            meaning_source=meaning_source,
            matched_latin=matched_latin,
            audio_url=audio_url,
            character_details=character_details(translated.chars),
            confidence=confidence,
            min_char_confidence=min_char_confidence,
            ocr_aksara=ocr_aksara,
            corrected_by_lexicon=aksara != ocr_aksara,
            **debug_payload,
        )

    @app.get("/audio/<path:filename>")
    def audio(filename: str):
        return send_from_directory(app.config["AUDIO_DIR"], filename, max_age=AUDIO_CACHE_SECONDS)

    if app.config["SERVE_FRONTEND"]:
        frontend_dir = Path(app.config["FRONTEND_DIR"]).resolve()
        reserved = ("api/", "audio/", "healthz")

        @app.get("/")
        @app.get("/<path:path>")
        def frontend(path: str = ""):
            """Sajikan build frontend dari origin yang sama (mode demo satu URL)."""
            if path.startswith(reserved):
                return jsonify(success=False, message="Bukan bagian frontend"), 404
            target = (frontend_dir / path).resolve() if path else None
            if target and target.is_file() and frontend_dir in target.parents:
                return send_from_directory(frontend_dir, path)
            return send_from_directory(frontend_dir, "index.html")

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")), debug=False)

