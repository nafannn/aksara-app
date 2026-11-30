from __future__ import annotations

import os
from pathlib import Path
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import pytest

VISION_ROOT = Path(__file__).resolve().parent.parent
if str(VISION_ROOT) not in sys.path:
    sys.path.insert(0, str(VISION_ROOT))

from aksara import charset, config, preprocess as pp, recognize as rec  # noqa: E402

FONT_REGULAR = VISION_ROOT / "fonts" / "NotoSansSundanese-Regular.ttf"
REAL_DIR = VISION_ROOT / "data" / "real"


def _render_single_line_crop(
    text: str = "ᮊᮥᮏᮀ",
    size: tuple[int, int] = (700, 160),
    xy: tuple[int, int] = (80, 48),
    bg_rgb: tuple[int, int, int] = (35, 85, 40),
    fg_rgb: tuple[int, int, int] = (245, 245, 245),
    font_size: int = 56,
) -> np.ndarray:
    im = Image.new("RGB", size, bg_rgb)
    font = ImageFont.truetype(str(FONT_REGULAR), font_size)
    ImageDraw.Draw(im).text(xy, text, font=font, fill=fg_rgb)
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)


def _render_bilingual_sign(aksara_text: str = "ᮏᮜᮔ᮪ ᮘᮢᮌ") -> np.ndarray:
    im = Image.new("RGB", (620, 230), (32, 82, 38))
    draw = ImageDraw.Draw(im)
    # Baris atas tiruan huruf Latin tebal + garis pembatas horizontal putih + baris Aksara Sunda
    for idx in range(7):
        x0 = 60 + idx * 72
        draw.rectangle((x0, 26, x0 + 46, 86), fill=(245, 245, 245))
    draw.rectangle((24, 106, 596, 113), fill=(245, 245, 245))
    font = ImageFont.truetype(str(FONT_REGULAR), 52)
    draw.text((75, 130), aksara_text, font=font, fill=(245, 245, 245))
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)


def test_manual_crop_skips_select_text_line_by_default(monkeypatch):
    monkeypatch.delenv("AKSARA_LINE_AUTOCROP", raising=False)
    assert pp.LINE_AUTOCROP is False
    assert pp.resolve_line_autocrop() is False

    def _forbid_autocrop(*_args, **_kwargs):
        raise AssertionError("select_text_line() tidak boleh dijalankan secara default pada crop manual")

    monkeypatch.setattr(pp, "select_text_line", _forbid_autocrop)
    crop = _render_single_line_crop("ᮘᮔ᮪ᮓᮥᮀ")
    out = pp.preprocess(crop)
    assert out.shape == (48, 256)


def test_manual_crop_preserves_rarangken_unlike_double_cropping(monkeypatch):
    monkeypatch.delenv("AKSARA_LINE_AUTOCROP", raising=False)
    crop = _render_single_line_crop("ᮊᮥᮏᮀ")

    out_manual, dbg_manual = pp.preprocess(crop, return_debug=True)
    out_double, dbg_double = pp.preprocess(crop, line_autocrop=True, return_debug=True)

    assert dbg_manual["line_autocrop"] is False
    assert dbg_manual["stages"]["select_text_line"] is None
    assert dbg_double["line_autocrop"] is True
    assert dbg_double["stages"]["select_text_line"] is not None

    # Pada crop satu baris dengan rarangkén jarang (panyuku di bawah + panyecek di atas),
    # select_text_line memangkas tinggi area teks secara berlebihan dibanding crop_to_text langsung.
    h_manual = dbg_manual["stages"]["crop_to_text"].shape[0]
    h_double = dbg_double["stages"]["crop_to_text"].shape[0]
    assert h_manual >= h_double + 15
    assert not np.array_equal(out_manual, out_double)

    # Pastikan model CRNN mengenali utuh "ᮊᮥᮏᮀ" pada jalur default (tanpa double crop),
    # sedangkan double crop kehilangan karakter akibat rarangkén terpotong.
    monkeypatch.delenv("AKSARA_MOCK", raising=False)
    res_manual = rec.recognize(crop)
    res_double = rec.recognize(crop, line_autocrop=True)
    assert res_manual["aksara"] == "ᮊᮥᮏᮀ"
    assert res_double["aksara"] != "ᮊᮥᮏᮀ"
    assert 0.0 < res_manual["confidence"] <= 1.0


def test_line_autocrop_option_still_runs_select_text_line(monkeypatch):
    sign = _render_bilingual_sign("ᮏᮜᮔ᮪ ᮘᮢᮌ")
    calls = []
    orig_stl = pp.select_text_line

    def _spy_stl(*args, **kwargs):
        calls.append(1)
        return orig_stl(*args, **kwargs)

    monkeypatch.setattr(pp, "select_text_line", _spy_stl)

    # 1) Lewat argumen eksplisit line_autocrop=True
    out_arg, dbg_arg = pp.preprocess(sign, line_autocrop=True, return_debug=True)
    assert len(calls) == 1
    assert dbg_arg["stages"]["select_text_line"] is not None
    assert dbg_arg["stages"]["select_text_line"].shape[0] < sign.shape[0]
    assert out_arg.shape == (48, 256)

    # 2) Lewat variabel lingkungan AKSARA_LINE_AUTOCROP=1
    monkeypatch.setenv("AKSARA_LINE_AUTOCROP", "1")
    out_env = pp.preprocess(sign)
    assert len(calls) == 2
    assert np.array_equal(out_arg, out_env)

    # 3) Argumen eksplisit line_autocrop=False tetap menang atas env var
    pp.preprocess(sign, line_autocrop=False)
    assert len(calls) == 2


@pytest.mark.parametrize(
    "builder",
    [
        lambda: _render_single_line_crop("ᮘᮔ᮪ᮓᮥᮀ", size=(700, 160)),
        lambda: cv2.cvtColor(_render_single_line_crop("ᮘᮢᮌ", size=(320, 90)), cv2.COLOR_BGR2GRAY),
        lambda: _render_single_line_crop("ᮠᮁᮒ", size=(1800, 520), xy=(160, 180), font_size=140),
        lambda: _render_single_line_crop(
            "ᮕᮥᮞᮊ", size=(420, 110), xy=(40, 24), bg_rgb=(242, 242, 238), fg_rgb=(20, 20, 20)
        ),
        lambda: np.full((30, 60, 3), 240, dtype=np.uint8),
    ],
)
def test_output_shape_dtype_and_model_value_range(builder):
    img = builder()
    out = pp.preprocess(img)

    assert out.shape == (config.IMG_H, config.IMG_W) == (48, 256)
    assert out.dtype == np.uint8
    assert 0 <= int(out.min()) <= int(out.max()) <= 255
    # Kanvas hasil normalisasi polaritas harus berlatar terang (median tinggi).
    assert float(np.median(out)) >= 128.0

    # Tensor yang dikirim ke model CRNN-CTC harus float32 dalam rentang [0.0, 1.0].
    model_input = out.astype(np.float32)[None, ..., None] / 255.0
    assert model_input.shape == (1, 48, 256, 1)
    assert model_input.dtype == np.float32
    assert np.isfinite(model_input).all()
    assert 0.0 <= float(model_input.min()) <= float(model_input.max()) <= 1.0


def test_debug_mechanism_saves_and_encodes_all_stages(tmp_path):
    crop = _render_single_line_crop("ᮘᮔ᮪ᮓᮥᮀ")
    normal = pp.preprocess(crop)
    with_dbg, info = pp.preprocess(crop, return_debug=True, debug_dir=tmp_path, debug_prefix="uji")

    assert np.array_equal(normal, with_dbg)
    stages = info["stages"]
    assert set(stages) == {
        "input_crop",
        "grayscale_polarity",
        "select_text_line",
        "deskew",
        "crop_to_text",
        "final_canvas",
    }
    assert stages["select_text_line"] is None
    assert stages["final_canvas"].shape == (48, 256)

    saved = info["saved_files"]
    for required_key in (
        "input_crop",
        "grayscale_polarity",
        "deskew",
        "crop_to_text",
        "final_canvas",
        "final_canvas_zoom4x",
        "summary_panel",
    ):
        assert required_key in saved
        p = Path(saved[required_key])
        assert p.is_file() and p.stat().st_size > 0
        decoded = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        assert decoded is not None
    assert "select_text_line" not in saved

    # Jika line_autocrop=True, berkas 03_select_text_line.png ikut disimpan.
    _, info_auto = pp.preprocess(
        _render_bilingual_sign(),
        line_autocrop=True,
        return_debug=True,
        debug_dir=tmp_path,
        debug_prefix="plang",
    )
    assert "select_text_line" in info_auto["saved_files"]
    assert Path(info_auto["saved_files"]["select_text_line"]).is_file()

    b64 = pp.encode_debug_stages_base64(info)
    assert b64["select_text_line"] is None
    assert b64["final_canvas"].startswith("data:image/png;base64,")
    assert b64["final_canvas_zoom4x"].startswith("data:image/png;base64,")


def test_dataset_pipeline_separation_preserves_batch_autocrop_default(monkeypatch):
    monkeypatch.delenv("AKSARA_LINE_AUTOCROP", raising=False)
    monkeypatch.delenv("AKSARA_DATASET_LINE_AUTOCROP", raising=False)

    # Default terpisah: crop manual = False, pipeline dataset/evaluasi = True
    assert pp.resolve_line_autocrop() is False
    assert pp.dataset_line_autocrop_default() is True

    # Tetap bisa dimatikan pada eksperimen dataset tanpa mengganggu default aplikasi
    monkeypatch.setenv("AKSARA_DATASET_LINE_AUTOCROP", "0")
    assert pp.dataset_line_autocrop_default() is False


def test_real_fixture_comparison_manual_crop_vs_unsplit_image(monkeypatch):
    peyeum_path = REAL_DIR / "web" / "zip1" / "peyeum.png"
    pajajaran_path = REAL_DIR / "web" / "zip1" / "jalan pajajaran.png"
    if not (peyeum_path.is_file() and pajajaran_path.is_file()):
        pytest.skip("Fixture foto asli lokal tidak tersedia di lingkungan ini")

    monkeypatch.delenv("AKSARA_MOCK", raising=False)
    monkeypatch.delenv("AKSARA_LINE_AUTOCROP", raising=False)

    # 1. Fixture tulisan tangan yang dipotong manual ke satu baris aksara (tanpa teks Latin di bawahnya):
    #    tanpa select_text_line rarangkén atas (pamepet & paneuleung) utuh -> terbaca tepat "ᮕᮨᮚᮩᮙ᮪".
    peyeum_full = cv2.imdecode(np.fromfile(peyeum_path, dtype=np.uint8), cv2.IMREAD_COLOR)
    peyeum_manual_crop = peyeum_full[:88, :]
    res_crop_off = rec.recognize(peyeum_manual_crop, line_autocrop=False)
    res_crop_on = rec.recognize(peyeum_manual_crop, line_autocrop=True)
    ref_peyeum = "ᮕᮨᮚᮩᮙ᮪"
    assert charset.cer([ref_peyeum], [res_crop_off["aksara"]]) < charset.cer(
        [ref_peyeum], [res_crop_on["aksara"]]
    )
    assert res_crop_off["aksara"] == ref_peyeum

    # 2. Fixture plang dwibahasa utuh (belum di-crop manual): membutuhkan line_autocrop=True.
    pajajaran_full = cv2.imdecode(np.fromfile(pajajaran_path, dtype=np.uint8), cv2.IMREAD_COLOR)
    res_sign_on = rec.recognize(pajajaran_full, line_autocrop=True)
    assert res_sign_on["aksara"] == "ᮏᮜᮔ᮪ ᮕᮏᮏᮛᮔ᮪"
