"""Antarmuka yang dipakai B (backend Flask). Kontrak:

    recognize(image: np.ndarray BGR/gray) -> {"aksara": str, "confidence": float}

- `image` = crop baris aksara dari user (cropper di UI). Secara default tidak menjalankan
  `select_text_line()` lagi agar tidak terjadi *double cropping*.
- Mode MOCK (AKSARA_MOCK=1): selalu mengembalikan kata tetap, untuk integrasi sebelum model jadi.
- Model dimuat sekali (lazy). Path bisa diganti lewat env AKSARA_MODEL.
- Mode debug opsional:
  - parameter `debug=True` menambahkan metadata & visualisasi tahapan pada dict hasil;
  - parameter `debug_dir` atau env `AKSARA_DEBUG_DIR` menyimpan citra tiap tahap ke disk
    tanpa mengubah skema respons normal.
"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import uuid

import numpy as np

_MODEL = None
MODEL_PATH = os.environ.get(
    "AKSARA_MODEL",
    os.path.join(os.path.dirname(__file__), "..", "models", "aksara_crnn.keras"),
)


def _load():
    global _MODEL
    if _MODEL is None:
        import tensorflow as tf
        _MODEL = tf.keras.models.load_model(MODEL_PATH, compile=False)
    return _MODEL


def _resolve_recognize_autocrop(line_autocrop: bool | None) -> bool | None:
    if line_autocrop is not None:
        return bool(line_autocrop)
    if "AKSARA_RECOGNIZE_LINE_AUTOCROP" in os.environ:
        return os.environ["AKSARA_RECOGNIZE_LINE_AUTOCROP"] == "1"
    return None


def _make_run_debug_dir(base_dir: str | os.PathLike) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    short_id = uuid.uuid4().hex[:6]
    run_dir = Path(base_dir) / f"req_{stamp}_{short_id}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def recognize(
    image: np.ndarray,
    *,
    line_autocrop: bool | None = None,
    debug: bool = False,
    debug_dir: str | os.PathLike | None = None,
) -> dict:
    env_debug_dir = os.environ.get("AKSARA_DEBUG_DIR", "").strip()
    target_debug_dir: Path | None = None
    if debug_dir is not None:
        target_debug_dir = Path(debug_dir)
        target_debug_dir.mkdir(parents=True, exist_ok=True)
    elif env_debug_dir:
        target_debug_dir = _make_run_debug_dir(env_debug_dir)

    is_mock = os.environ.get("AKSARA_MOCK") == "1"
    if is_mock and not debug and target_debug_dir is None:
        return {"aksara": "ᮘᮢᮌ", "confidence": 0.99}      # "braga"

    from .preprocess import encode_debug_stages_base64, preprocess

    use_autocrop = _resolve_recognize_autocrop(line_autocrop)
    want_debug_info = bool(debug or target_debug_dir is not None)

    if is_mock:
        from .config import IMG_H, IMG_W
        mh, mw = IMG_H, IMG_W
    else:
        model = _load()
        _, mh, mw, _ = model.input_shape

    if want_debug_info:
        prepared, debug_info = preprocess(
            image,
            h=int(mh),
            w=int(mw),
            line_autocrop=use_autocrop,
            return_debug=True,
            debug_dir=target_debug_dir,
        )
    else:
        prepared = preprocess(image, h=int(mh), w=int(mw), line_autocrop=use_autocrop)
        debug_info = None

    if is_mock:
        text, conf = "ᮘᮢᮌ", 0.99
    else:
        from .model import greedy_decode
        x = prepared.astype(np.float32)[None, ..., None] / 255.0
        text, conf = greedy_decode(model(x, training=False).numpy())[0]

    out = {"aksara": text, "confidence": round(float(conf), 4)}

    if target_debug_dir is not None and debug_info is not None:
        meta = {
            "aksara": out["aksara"],
            "confidence": out["confidence"],
            "mock": is_mock,
            "line_autocrop": debug_info["line_autocrop"],
            "was_dark_background": debug_info["was_dark_background"],
            "pre_skew_angle": debug_info["pre_skew_angle"],
            "skew_angle": debug_info["skew_angle"],
            "input_shape": list(debug_info["input_shape"]),
            "output_shape": list(debug_info["output_shape"]),
            "saved_files": debug_info["saved_files"],
        }
        (target_debug_dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    if debug and debug_info is not None:
        out["debug"] = {
            "line_autocrop": debug_info["line_autocrop"],
            "was_dark_background": debug_info["was_dark_background"],
            "pre_skew_angle": debug_info["pre_skew_angle"],
            "skew_angle": debug_info["skew_angle"],
            "input_shape": list(debug_info["input_shape"]),
            "output_shape": list(debug_info["output_shape"]),
            "saved_files": debug_info["saved_files"],
            "stages": encode_debug_stages_base64(debug_info),
        }
    return out
