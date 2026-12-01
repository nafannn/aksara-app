import base64
from io import BytesIO
from pathlib import Path
import sys

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app import create_app


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def make_client(tmp_path, seed=(), **overrides):
    """App uji tanpa jaringan: kunci API dikosongkan supaya tes tidak memanggil
    Google/APIPedia dan hasilnya deterministik."""
    from db import connect

    app = create_app(
        {
            "TESTING": True,
            "DATABASE": str(tmp_path / "vocab.db"),
            "AUDIO_DIR": str(tmp_path),
            "APIPEDIA_API_KEY": "",
            "APIPEDIA_VOICE": "su-ID-TutiNeural",
            "GOOGLE_TRANSLATE_API_KEY": "",
            "GOOGLE_TRANSLATE_SCRIPT_URL": "",
            "TTS_TIMEOUT": 0.1,
            **overrides,
        }
    )
    connection = connect(str(tmp_path / "vocab.db"))
    try:
        connection.executemany(
            "INSERT INTO vocabulary (aksara, latin, meaning, audio_file) VALUES (?, ?, ?, ?)",
            seed,
        )
        connection.commit()
    finally:
        connection.close()
    return app.test_client()


def post_image(client, data=PNG_1X1, name="line.png", mimetype="image/png"):
    return client.post(
        "/api/recognize",
        data={"image": (BytesIO(data), name, mimetype)},
        content_type="multipart/form-data",
    )


def test_healthz_reports_ok(tmp_path):
    response = make_client(tmp_path).get("/healthz")
    assert response.status_code == 200
    assert response.json["status"] == "ok"


def test_frontend_static_files_are_off_by_default(tmp_path):
    assert make_client(tmp_path).get("/").status_code == 404


def test_demo_mode_serves_the_spa_without_shadowing_api(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>AKSARA</html>", encoding="utf-8")
    (dist / "app.js").write_text("console.log(1)", encoding="utf-8")
    client = make_client(tmp_path, SERVE_FRONTEND=True, FRONTEND_DIR=str(dist))

    assert client.get("/").data == b"<html>AKSARA</html>"
    assert client.get("/app.js").data == b"console.log(1)"
    # Rute dalam SPA tetap dilayani index.html.
    assert client.get("/hasil/123").data == b"<html>AKSARA</html>"
    # API dan audio tidak boleh tertutup rute catch-all.
    assert client.post("/api/recognize").status_code == 400
    assert client.get("/audio/tidak-ada.mp3").status_code == 404


def test_missing_image_returns_400(tmp_path):
    response = make_client(tmp_path).post("/api/recognize")
    assert response.status_code == 400
    assert response.json["success"] is False
    assert "message" in response.json


def test_unsupported_type_returns_415(tmp_path):
    response = post_image(make_client(tmp_path), data=b"halo", name="a.txt", mimetype="text/plain")
    assert response.status_code == 415
    assert response.json["success"] is False


def test_invalid_image_returns_400(tmp_path):
    response = post_image(make_client(tmp_path), data=b"bukan gambar")
    assert response.status_code == 400
    assert response.json["success"] is False


def test_mock_recognition_follows_frontend_schema(tmp_path, monkeypatch):
    monkeypatch.setenv("AKSARA_MOCK", "1")
    response = post_image(make_client(tmp_path))
    assert response.status_code == 200
    body = response.json
    assert body["success"] is True
    assert body["aksara"]
    assert "latin" in body and "meaning" in body and "audio_url" in body
    assert body["character_details"], "character_details tidak boleh kosong"
    for item in body["character_details"]:
        assert set(item) == {"aksara", "reading", "category", "explanation"}
    assert "status" not in body and "chars" not in body


def test_unrecognized_returns_200_with_success_false(tmp_path, monkeypatch):
    import aksara.recognize as recognizer

    monkeypatch.setattr(recognizer, "recognize", lambda image, **_: {"aksara": "", "confidence": 0.0})
    response = post_image(make_client(tmp_path))
    assert response.status_code == 200
    assert response.json["success"] is False
    assert response.json["aksara"] == ""
    assert response.json["character_details"] == []


BRAGA = ("ᮘᮢᮌ", "braga", "Nama kawasan di Bandung", None)


def test_exact_kamus_match_is_labelled_kamus(tmp_path, monkeypatch):
    import aksara.recognize as recognizer

    monkeypatch.setattr(recognizer, "recognize", lambda image, **_: {"aksara": "ᮘᮢᮌ", "confidence": 0.9})
    body = post_image(make_client(tmp_path, seed=[BRAGA])).json
    assert body["meaning"] == "Nama kawasan di Bandung"
    assert body["meaning_source"] == "kamus"
    assert body["matched_latin"] is None


def test_fuzzy_match_is_labelled_mirip_and_names_the_candidate(tmp_path, monkeypatch):
    import aksara.recognize as recognizer

    # "brag" (bra + pamaéh) bukan kata di kamus, tapi mirip "braga".
    monkeypatch.setattr(recognizer, "recognize", lambda image, **_: {"aksara": "ᮘᮢᮌ᮪", "confidence": 0.9})
    body = post_image(make_client(tmp_path, seed=[BRAGA])).json
    assert body["latin"] == "brag"
    assert body["meaning"] == "Nama kawasan di Bandung"
    assert body["meaning_source"] == "mirip"
    assert body["matched_latin"] == "braga"


def test_short_single_cluster_shows_reading_not_a_dictionary_meaning(tmp_path, monkeypatch):
    import aksara.recognize as recognizer

    # "bra" hanya 3 huruf, tidak boleh dipaksa mirip nama jalan mana pun.
    monkeypatch.setattr(recognizer, "recognize", lambda image, **_: {"aksara": "ᮘᮢ", "confidence": 0.9})
    body = post_image(make_client(tmp_path, seed=[BRAGA])).json
    assert body["meaning"] == "bra"
    assert body["meaning_source"] == "bacaan"
    assert body["matched_latin"] is None


def test_bundled_audio_rescues_a_stale_cache_reference(tmp_path, monkeypatch):
    import aksara.recognize as recognizer
    from audio_service import cache_filename

    monkeypatch.setattr(recognizer, "recognize", lambda image, **_: {"aksara": "ᮘᮢᮌ", "confidence": 0.9})
    stale = ("ᮘᮢᮌ", "braga", "Nama kawasan di Bandung", "tts_hilang.mp3")
    client = make_client(tmp_path, seed=[stale])
    body = post_image(client).json
    assert body["success"] is True
    # Berkas lama hilang, tetapi audio bawaan (backend/audio_seed) menutupinya.
    assert body["audio_url"] == f"/audio/{cache_filename('braga')}"
    assert (tmp_path / cache_filename("braga")).is_file()


def test_audio_url_is_null_when_no_audio_can_be_produced(tmp_path, monkeypatch):
    import aksara.recognize as recognizer

    # Tidak ada kunci APIPedia dan kata ini tidak punya audio bawaan.
    monkeypatch.setattr(recognizer, "recognize", lambda image, **_: {"aksara": "ᮞᮥᮛᮒ᮪", "confidence": 0.9})
    body = post_image(make_client(tmp_path, seed=[BRAGA])).json
    assert body["success"] is True
    assert body["audio_url"] is None


def test_best_fuzzy_match_skips_short_and_distant_words(tmp_path):
    from db import best_fuzzy_match, connect, find_word

    connection = connect(tmp_path / "vocab.db")
    try:
        connection.execute(
            "INSERT INTO vocabulary (aksara, latin, meaning) VALUES (?, ?, ?)", BRAGA[:3]
        )
        connection.commit()
        assert find_word(connection, "ᮘᮢᮌ", "braga")["match"] == "exact"
        fuzzy = best_fuzzy_match(connection, "brag")
        assert fuzzy is not None and fuzzy["match"] == "fuzzy"
        assert best_fuzzy_match(connection, "bra") is None
        assert best_fuzzy_match(connection, "xyzzy") is None
    finally:
        connection.close()


def test_transliterate_handles_swara_final_signs_and_digits():
    from translator import transliterate

    ahmad = transliterate("ᮃᮂᮙᮓ᮪ ᮚᮔᮤ")
    assert ahmad.latin == "ahmad yani"
    assert all(c["category"] != "Karakter belum dipetakan" for c in ahmad.chars)

    angklung = transliterate("ᮃᮀᮊ᮪ᮜᮥᮀ ᮲᮰᮲᮶")
    assert angklung.latin == "angklung 2026"


def test_street_prefix_lookup_matches_kamus_and_fuzzy_typos(tmp_path):
    from db import connect, find_word

    connection = connect(tmp_path / "vocab.db")
    try:
        connection.executemany(
            "INSERT INTO vocabulary (aksara, latin, meaning) VALUES (?, ?, ?)",
            [
                BRAGA[:3],
                ("ᮓᮦᮝᮤ ᮞᮁᮒᮤᮊ", "dewi sartika", "Nama jalan di Kota Bandung"),
            ],
        )
        connection.commit()

        exact_prefixed = find_word(connection, "ᮏᮜᮔ᮪ ᮘᮢᮌ", "jalan braga")
        assert exact_prefixed is not None
        assert exact_prefixed["match"] == "exact"
        assert exact_prefixed["latin"] == "braga"

        fuzzy_typo = find_word(connection, "ᮏᮜ ᮓᮤᮝᮤ ᮞᮃᮛᮒᮤᮊᮃ", "jala diwi saaratikaa")
        assert fuzzy_typo is not None
        assert fuzzy_typo["match"] == "fuzzy"
        assert fuzzy_typo["latin"] == "dewi sartika"
    finally:
        connection.close()


def test_fuzzy_match_does_not_play_audio_of_different_dictionary_word(tmp_path, monkeypatch):
    import aksara.recognize as recognizer

    monkeypatch.setattr(recognizer, "recognize", lambda image, **_: {"aksara": "ᮘᮢᮌ᮪", "confidence": 0.9})
    braga_audio = "tts_braga_custom.mp3"
    (tmp_path / braga_audio).write_bytes(b"ID3")
    client = make_client(tmp_path, seed=[("ᮘᮢᮌ", "braga", "Nama kawasan di Bandung", braga_audio)])
    body = post_image(client).json
    assert body["meaning_source"] == "mirip"
    assert body["audio_url"] is None


def test_oversized_pixel_dimensions_return_413(tmp_path):
    client = make_client(tmp_path, MAX_IMAGE_PIXELS=0)
    response = post_image(client)
    assert response.status_code == 413
    assert response.json["success"] is False


def test_unchanged_machine_translation_echo_is_ignored():
    from google_translate import _clean_translation

    assert _clean_translation("jidt", "jidt") is None
    assert _clean_translation("  Jidt ", "jidt") is None
    assert _clean_translation("cai", "air") == "air"


def _make_cropped_aksara_png(text: str = "ᮊᮥᮏᮀ") -> bytes:
    from pathlib import Path
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    font_path = Path(__file__).resolve().parents[2] / "vision" / "fonts" / "NotoSansSundanese-Regular.ttf"
    im = Image.new("RGB", (700, 160), (35, 85, 40))
    font = ImageFont.truetype(str(font_path), 56)
    ImageDraw.Draw(im).text((80, 48), text, font=font, fill=(245, 245, 245))
    bgr = cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)
    ok, buf = cv2.imencode(".png", bgr)
    assert ok
    return buf.tobytes()


def test_real_inference_endpoint_skips_line_autocrop_by_default(tmp_path, monkeypatch):
    import aksara.preprocess as pp

    monkeypatch.delenv("AKSARA_MOCK", raising=False)
    monkeypatch.delenv("AKSARA_LINE_AUTOCROP", raising=False)
    monkeypatch.delenv("AKSARA_RECOGNIZE_LINE_AUTOCROP", raising=False)

    def _forbid_autocrop(*_args, **_kwargs):
        raise AssertionError("Endpoint /api/recognize tidak boleh memanggil select_text_line secara default")

    monkeypatch.setattr(pp, "select_text_line", _forbid_autocrop)

    png_bytes = _make_cropped_aksara_png("ᮊᮥᮏᮀ")
    client = make_client(tmp_path, seed=[("ᮊᮥᮏᮀ", "kujang", "Senjata tradisional Sunda", None)])
    response = post_image(client, data=png_bytes, name="crop.png")
    assert response.status_code == 200
    body = response.json
    assert body["success"] is True
    assert body["aksara"] == "ᮊᮥᮏᮀ"
    assert body["latin"] == "kujang"
    assert body["meaning"] == "Senjata tradisional Sunda"
    assert body["meaning_source"] == "kamus"
    assert 0.0 < body["confidence"] <= 1.0
    assert "debug" not in body


def test_debug_options_stay_opt_in_and_preserve_normal_api_response(tmp_path, monkeypatch):
    monkeypatch.setenv("AKSARA_MOCK", "1")
    debug_dir = tmp_path / "debug_artifacts"
    monkeypatch.setenv("AKSARA_DEBUG_DIR", str(debug_dir))

    # 1. Default deployment (ALLOW_API_DEBUG=False): bahkan jika klien mengirim ?debug=1,
    #    respons JSON tetap bersih sesuai kontrak API, sementara AKSARA_DEBUG_DIR menyimpan berkas di server.
    client_default = make_client(tmp_path)
    resp_normal = client_default.post(
        "/api/recognize?debug=1",
        data={"image": (BytesIO(_make_cropped_aksara_png("ᮘᮢᮌ")), "crop.png", "image/png")},
        content_type="multipart/form-data",
    )
    assert resp_normal.status_code == 200
    assert "debug" not in resp_normal.json
    run_dirs = [p for p in debug_dir.iterdir() if p.is_dir()]
    assert len(run_dirs) == 1
    assert (run_dirs[0] / "00_summary_panel.png").is_file()
    assert (run_dirs[0] / "06_final_48x256.png").is_file()
    assert (run_dirs[0] / "meta.json").is_file()

    # 2. Saat ALLOW_API_DEBUG=True, request biasa tetap bersih; request dengan ?debug=1 mengembalikan tahapan.
    monkeypatch.delenv("AKSARA_DEBUG_DIR", raising=False)
    client_dbg = make_client(tmp_path, ALLOW_API_DEBUG=True)
    resp_plain = post_image(client_dbg, data=_make_cropped_aksara_png("ᮘᮢᮌ"))
    assert "debug" not in resp_plain.json

    resp_dbg = client_dbg.post(
        "/api/recognize?debug=1",
        data={"image": (BytesIO(_make_cropped_aksara_png("ᮘᮢᮌ")), "crop.png", "image/png")},
        content_type="multipart/form-data",
    )
    assert resp_dbg.status_code == 200
    dbg = resp_dbg.json["debug"]
    assert dbg["line_autocrop"] is False
    assert dbg["output_shape"] == [48, 256]
    assert dbg["stages"]["select_text_line"] is None
    assert dbg["stages"]["final_canvas"].startswith("data:image/png;base64,")


def test_transliterate_never_leaks_raw_sundanese_into_latin():
    """Teks Latin diteruskan ke kamus, penerjemah, dan TTS; glyph mentah tidak boleh lolos."""
    from translator import ORPHAN_CATEGORY, transliterate

    every_glyph = "".join(chr(cp) for cp in range(0x1B80, 0x1BC0) if chr(cp).isprintable())
    for text in (every_glyph, "ᮘᮨᮅ ᮂ", "ᮤᮘᮢᮌ", "ᮈᮅ᮹ᮁ"):
        latin = transliterate(text).latin
        assert not any(0x1B80 <= ord(ch) <= 0x1BBF for ch in latin), (text, latin)

    orphan = transliterate("ᮤᮘᮢᮌ")
    assert orphan.latin == "ibraga"
    assert orphan.chars[0]["category"] == ORPHAN_CATEGORY

    assert transliterate("ᮻᮞᮤ").latin == "reusi"
    assert transliterate("ᮞᮤᮾ").latin == "sik"
    assert transliterate("ᮞᮬ").latin == "sma"
    assert transliterate("ᮞ᮫ᮒ").latin == "sta"


def test_lookup_ignores_missing_spaces_from_ocr(tmp_path):
    from db import connect, find_word

    connection = connect(str(tmp_path / "vocab.db"))
    try:
        connection.executemany(
            "INSERT INTO vocabulary (aksara, latin, meaning) VALUES (?, ?, ?)",
            [("ᮘᮢᮌ", "braga", "Jalan Braga"), ("ᮓᮦᮝᮤ ᮞᮁᮒᮤᮊ", "dewi sartika", "Pahlawan")],
        )
        connection.commit()
        for query, expected in (
            ("jalanbraga", "braga"),
            ("jlbraga", "braga"),
            ("dewisartika", "dewi sartika"),
            ("jalandewisartika", "dewi sartika"),
        ):
            word = find_word(connection, "", query)
            assert word is not None and word["latin"] == expected, query
            assert word["match"] == "exact", query
        # Awalan hanya dikupas bila sisanya cocok persis; teks lain tetap tidak dianggap kata kamus.
        assert find_word(connection, "", "jalanxyz") is None
    finally:
        connection.close()


def test_rate_limiter_sliding_window():
    from rate_limit import RateLimiter

    now = [0.0]
    limiter = RateLimiter(2, window_seconds=60.0, clock=lambda: now[0])
    assert limiter.hit("a") == (True, 0)
    assert limiter.hit("a") == (True, 0)
    allowed, retry = limiter.hit("a")
    assert not allowed and 1 <= retry <= 60
    assert limiter.hit("b")[0], "klien lain punya kuota sendiri"
    now[0] = 61.0
    assert limiter.hit("a")[0], "kuota pulih setelah jendela lewat"
    assert RateLimiter(0).hit("x") == (True, 0), "limit 0 = nonaktif"


def test_recognize_endpoint_returns_429_when_rate_limited(tmp_path, monkeypatch):
    monkeypatch.setenv("AKSARA_MOCK", "1")
    client = make_client(tmp_path, RATE_LIMIT_PER_MINUTE=2)
    assert post_image(client).status_code == 200
    assert post_image(client).status_code == 200
    blocked = post_image(client)
    assert blocked.status_code == 429
    assert blocked.json["success"] is False
    assert int(blocked.headers["Retry-After"]) >= 1


def test_webp_upload_is_accepted(tmp_path, monkeypatch):
    import cv2
    import numpy as np

    monkeypatch.setenv("AKSARA_MOCK", "1")
    ok, buf = cv2.imencode(".webp", np.full((40, 120, 3), 255, dtype=np.uint8))
    assert ok
    response = post_image(make_client(tmp_path), data=buf.tobytes(), name="a.webp", mimetype="image/webp")
    assert response.status_code == 200


def test_response_includes_min_char_confidence(tmp_path, monkeypatch):
    import aksara.recognize as recognizer

    monkeypatch.setattr(
        recognizer, "recognize",
        lambda image, **_: {"aksara": "ᮘᮢᮌ", "confidence": 0.95, "min_char_confidence": 0.41},
    )
    body = post_image(make_client(tmp_path)).json
    assert body["confidence"] == 0.95
    assert body["min_char_confidence"] == 0.41
    assert body["corrected_by_lexicon"] is False
    assert body["ocr_aksara"] == "ᮘᮢᮌ"


def test_lexicon_correction_prefers_close_dictionary_candidate(tmp_path, monkeypatch):
    import aksara.recognize as recognizer

    # Bacaan teratas "ᮘᮢᮌ᮪" (bukan kata kamus); alternatif kedua "ᮘᮢᮌ" ada di kamus.
    monkeypatch.setattr(
        recognizer, "recognize",
        lambda image, **_: {
            "aksara": "ᮘᮢᮌ᮪",
            "confidence": 0.9,
            "candidates": [
                {"text": "ᮘᮢᮌ᮪", "log_prob": -1.0},
                {"text": "ᮘᮢᮌ", "log_prob": -2.5},
            ],
        },
    )
    client = make_client(tmp_path, seed=[("ᮘᮢᮌ", "braga", "Nama jalan di Bandung", None)])
    body = post_image(client).json
    assert body["aksara"] == "ᮘᮢᮌ"
    assert body["latin"] == "braga"
    assert body["meaning_source"] == "kamus"
    assert body["corrected_by_lexicon"] is True
    assert body["ocr_aksara"] == "ᮘᮢᮌ᮪"


def test_lexicon_correction_ignores_unlikely_candidates(tmp_path):
    from app import lexicon_correction
    from db import connect

    connection = connect(str(tmp_path / "vocab.db"))
    try:
        connection.execute(
            "INSERT INTO vocabulary (aksara, latin, meaning) VALUES ('ᮘᮢᮌ', 'braga', 'x')"
        )
        far = [{"text": "ᮊᮥᮏᮀ", "log_prob": -0.5}, {"text": "ᮘᮢᮌ", "log_prob": -20.0}]
        assert lexicon_correction(connection, far) is None
        assert lexicon_correction(connection, []) is None
        near = [{"text": "ᮊᮥᮏᮀ", "log_prob": -0.5}, {"text": "ᮘᮢᮌ", "log_prob": -3.0}]
        assert lexicon_correction(connection, near)[0] == "ᮘᮢᮌ"
    finally:
        connection.close()


def test_translation_and_tts_run_in_parallel(tmp_path, monkeypatch):
    import time
    import app as app_module
    import aksara.recognize as recognizer

    monkeypatch.setattr(recognizer, "recognize", lambda image, **_: {"aksara": "ᮞᮥᮛᮒ᮪", "confidence": 0.9})

    def slow_translate(*_args, **_kwargs):
        time.sleep(0.4)
        return "surat"

    def slow_tts(*_args, **_kwargs):
        time.sleep(0.4)
        return None

    monkeypatch.setattr(app_module, "translate_sundanese_to_indonesian", slow_translate)
    monkeypatch.setattr(app_module, "synthesize_audio", slow_tts)
    client = make_client(tmp_path)
    started = time.perf_counter()
    body = post_image(client).json
    elapsed = time.perf_counter() - started
    assert body["meaning"] == "surat"
    assert elapsed < 0.75, f"translate + TTS harus paralel (butuh {elapsed:.2f}s)"


def test_audio_is_served_with_long_cache_header(tmp_path):
    (tmp_path / "tts_test.mp3").write_bytes(b"ID3")
    response = make_client(tmp_path).get("/audio/tts_test.mp3")
    assert response.status_code == 200
    assert "max-age=" in response.headers.get("Cache-Control", "")


def test_healthz_reports_model_readiness(tmp_path, monkeypatch):
    monkeypatch.setenv("AKSARA_MOCK", "1")
    assert make_client(tmp_path).get("/healthz").json["model_ready"] is True


def test_tts_falls_back_to_second_apipedia_server(tmp_path, monkeypatch):
    import audio_service

    calls = []

    def fake_request(payload, api_key, server, timeout):
        calls.append(server)
        return None if server == "1" else b"ID3-audio"

    monkeypatch.delenv("APIPEDIA_SERVERS", raising=False)
    monkeypatch.setenv("AKSARA_TTS_RETRY_DELAY", "0")
    monkeypatch.setattr(audio_service, "_request_tts", fake_request)
    filename = audio_service.synthesize_audio("jalan aceh", tmp_path, "key")
    assert calls == ["1", "2"]
    assert filename and (tmp_path / filename).read_bytes() == b"ID3-audio"


def test_falls_back_to_dictionary_word_audio_when_tts_fails(tmp_path, monkeypatch):
    import aksara.recognize as recognizer
    from audio_service import cache_filename

    monkeypatch.setattr(
        recognizer, "recognize", lambda image, **_: {"aksara": "ᮏᮜᮔ᮪ ᮃᮎᮨᮂ", "confidence": 0.9}
    )
    (tmp_path / cache_filename("aceh")).write_bytes(b"ID3")
    client = make_client(tmp_path, seed=[("ᮃᮎᮨᮂ", "aceh", "Nama jalan", None)])
    body = post_image(client).json
    assert body["latin"] == "jalan aceh"
    assert body["audio_url"] == f"/audio/{cache_filename('aceh')}"


def test_tts_retries_flaky_servers_within_budget(tmp_path, monkeypatch):
    import audio_service

    calls = []

    def flaky(payload, api_key, server, timeout):
        calls.append(server)
        return b"ID3" if len(calls) == 3 else None  # gagal, gagal, lalu berhasil

    monkeypatch.delenv("APIPEDIA_SERVERS", raising=False)
    monkeypatch.setenv("AKSARA_TTS_RETRY_DELAY", "0")
    monkeypatch.delenv("AKSARA_TTS_BUDGET", raising=False)
    monkeypatch.setattr(audio_service, "_request_tts", flaky)
    assert audio_service.synthesize_audio("wangsareja", tmp_path, "key", timeout=5)
    assert calls == ["1", "2", "1"]

    calls.clear()
    monkeypatch.setattr(audio_service, "_request_tts", lambda *a: calls.append(a[2]))
    assert audio_service.synthesize_audio("lain", tmp_path, "key") is None
    assert len(calls) == audio_service.MAX_TTS_ATTEMPTS

    calls.clear()
    monkeypatch.setenv("AKSARA_TTS_BUDGET", "0")
    assert audio_service.synthesize_audio("nol", tmp_path, "key") is None
    assert calls == [], "anggaran 0 = tidak ada percobaan"


def test_tts_waits_between_retries_and_logs_failures(tmp_path, monkeypatch):
    import io
    import json
    from urllib.error import HTTPError
    import audio_service

    log_path = tmp_path / "tts_failures.jsonl"
    monkeypatch.setenv("AKSARA_TTS_FAILURE_LOG", str(log_path))
    monkeypatch.setenv("AKSARA_TTS_RETRY_DELAY", "1.5")
    monkeypatch.delenv("AKSARA_TTS_BUDGET", raising=False)
    monkeypatch.delenv("APIPEDIA_SERVERS", raising=False)

    body = b'{"is_success":false,"message":"Server 1: The connection to the TTS service was closed before audio was received."}'
    attempts = []

    class FakeResponse:
        headers = type("H", (), {"get_content_type": staticmethod(lambda: "audio/mpeg")})()
        def __enter__(self): return self
        def __exit__(self, *exc): return False
        def read(self): return b"ID3"

    def fake_urlopen(request, timeout):
        attempts.append(request.full_url)
        if len(attempts) == 1:
            raise HTTPError(request.full_url, 503, "Service Unavailable", {}, io.BytesIO(body))
        return FakeResponse()

    sleeps = []
    monkeypatch.setattr(audio_service, "urlopen", fake_urlopen)
    monkeypatch.setattr(audio_service.time, "sleep", sleeps.append)

    assert audio_service.synthesize_audio("jalan wangsareja", tmp_path, "rahasia", timeout=5)
    assert sleeps == [1.5], "harus ada jeda sebelum percobaan ulang"
    assert attempts[0].endswith("server=1") and attempts[1].endswith("server=2")

    records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 1
    record = records[0]
    assert record["status"] == 503 and record["server"] == "1"
    assert record["text"] == "jalan wangsareja"
    assert "closed before audio was received" in record["response"]
    assert record["timestamp_utc"].endswith("+00:00")
    assert "rahasia" not in log_path.read_text(encoding="utf-8"), "API key tidak boleh tercatat"
