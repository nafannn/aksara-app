"""Preprocessing OpenCV (A2): foto crop baris aksara -> citra model (IMG_H x IMG_W, uint8).

Urutan default (input crop satu baris dari aplikasi web / `PhotoCrop.jsx`):
1. Grayscale & deteksi polaritas idempoten berbasis distribusi persentil lokal
   (tahan terhadap plang tiga-level: bayangan besi gelap + pelat hijau + huruf putih).
2. Pembatasan resolusi kerja (`limit_size`), pelurusan kemiringan (*deskew*),
   crop rapat ber-margin aman ke area tinta (`crop_to_text`), CLAHE + *denoise* ringan,
   dan penempatan proporsional ke kanvas (`IMG_H x IMG_W`).

Mode opsional `line_autocrop=True` (`select_text_line`):
- Dipakai bila input belum dipotong menjadi satu baris aksara (mis. foto plang jalan
  dwibahasa atau arsip dataset yang masih memuat baris Latin / garis pembatas).
- Tidak dijalankan secara default pada input crop manual agar tidak memotong bagian
  aksara atau rarangkén untuk kedua kalinya (*double cropping*).
"""
from __future__ import annotations

import base64
import os
from pathlib import Path

import cv2
import numpy as np
from .config import IMG_H, IMG_W

# Default untuk input satu baris hasil crop manual (aplikasi web / pemanggilan langsung):
# pemilihan baris otomatis dimatikan agar tidak terjadi double cropping.
_INITIAL_LINE_AUTOCROP = os.environ.get("AKSARA_LINE_AUTOCROP", "0") == "1"
LINE_AUTOCROP = _INITIAL_LINE_AUTOCROP

# Default terpisah untuk pipeline dataset/pelatihan/evaluasi batch yang masih dapat memuat
# foto plang dwibahasa utuh atau garis pembatas horizontal.
_INITIAL_DATASET_LINE_AUTOCROP = os.environ.get("AKSARA_DATASET_LINE_AUTOCROP", "1") == "1"
DATASET_LINE_AUTOCROP = _INITIAL_DATASET_LINE_AUTOCROP


def resolve_line_autocrop(line_autocrop: bool | None = None) -> bool:
    """Tentukan apakah `select_text_line()` perlu dijalankan pada pemanggilan ini."""
    if line_autocrop is not None:
        return bool(line_autocrop)
    if LINE_AUTOCROP != _INITIAL_LINE_AUTOCROP:
        return bool(LINE_AUTOCROP)
    if "AKSARA_LINE_AUTOCROP" in os.environ:
        return os.environ["AKSARA_LINE_AUTOCROP"] == "1"
    return bool(LINE_AUTOCROP)


def dataset_line_autocrop_default() -> bool:
    """Default pemilihan baris untuk skrip dataset, pelatihan, dan evaluasi batch."""
    if DATASET_LINE_AUTOCROP != _INITIAL_DATASET_LINE_AUTOCROP:
        return bool(DATASET_LINE_AUTOCROP)
    if "AKSARA_DATASET_LINE_AUTOCROP" in os.environ:
        return os.environ["AKSARA_DATASET_LINE_AUTOCROP"] == "1"
    if "AKSARA_LINE_AUTOCROP" in os.environ:
        return os.environ["AKSARA_LINE_AUTOCROP"] == "1"
    return bool(DATASET_LINE_AUTOCROP)


def to_gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 3:
        return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img.copy()


def is_dark_background(gray: np.ndarray) -> bool:
    """True bila area teks memiliki guratan terang di atas latar yang lebih gelap.

    Membandingkan jarak persentil terang (p96 - median) terhadap persentil gelap
    (median - p04) pada bagian tengah citra. Cara ini idempoten (membalik citra
    membalik tanda selisih secara simetris) dan tahan terhadap bingkai besi gelap
    maupun langit terang di tepi plang.
    """
    h, w = gray.shape
    cy0, cy1 = int(h * 0.22), max(int(h * 0.22) + 1, int(h * 0.78))
    cx0, cx1 = int(w * 0.20), max(int(w * 0.20) + 1, int(w * 0.80))
    center = gray[cy0:cy1, cx0:cx1]
    p04, med, p96 = np.percentile(center, [4, 50, 96])
    bright_tail = float(p96 - med)
    dark_tail = float(med - p04)
    if abs(bright_tail - dark_tail) > 8.0:
        return bright_tail > dark_tail
    b = max(1, int(min(h, w) * 0.10))
    border = np.concatenate([gray[:b].ravel(), gray[-b:].ravel(),
                             gray[:, :b].ravel(), gray[:, -b:].ravel()])
    return float(np.median(border)) < 128.0


def normalize_polarity(gray: np.ndarray) -> np.ndarray:
    """Pastikan teks gelap di latar terang."""
    return (255 - gray) if is_dark_background(gray) else gray


def _otsu_only(gray: np.ndarray) -> np.ndarray:
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    return bw


def _otsu_text_mask(gray: np.ndarray) -> np.ndarray:
    """Mask teks (255 = teks); asumsi teks gelap di latar terang."""
    bw = _otsu_only(gray)
    block = max(15, (min(gray.shape) // 6) | 1)
    ad = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                               cv2.THRESH_BINARY_INV, block, 10)
    ad = cv2.medianBlur(ad, 3)
    return ad if (bw == 255).mean() > 0.40 else cv2.bitwise_or(bw, ad)


def enhance(gray: np.ndarray) -> np.ndarray:
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4))
    out = clahe.apply(gray)
    return cv2.fastNlMeansDenoising(out, None, h=5, templateWindowSize=5, searchWindowSize=15)


def estimate_skew(gray: np.ndarray, max_angle: float = 10.0, step: float = 0.5) -> float:
    h, w = gray.shape
    scale = 110.0 / h if h > 110 else 1.0
    small = cv2.resize(gray, (max(8, int(w * scale)), 110), interpolation=cv2.INTER_AREA) if scale < 1.0 else gray
    mask = _otsu_only(small)
    if (mask > 0).mean() < 0.01 or (mask > 0).mean() > 0.55:
        mask = _otsu_text_mask(small)
    sh, sw = mask.shape
    cx0, cx1 = int(sw * 0.15), max(int(sw * 0.15) + 1, int(sw * 0.85))
    sub = mask[:, cx0:cx1]
    mh, mw = sub.shape
    best, best_score = 0.0, -1.0
    for a in np.arange(-max_angle, max_angle + 1e-6, step):
        M = cv2.getRotationMatrix2D((mw / 2, mh / 2), float(a), 1.0)
        r = cv2.warpAffine(sub, M, (mw, mh), flags=cv2.INTER_NEAREST)
        score = float(np.var(r.sum(axis=1).astype(np.float32)))
        if score > best_score:
            best, best_score = float(a), score
    return best


def deskew_with_angle(
    gray: np.ndarray, max_angle: float = 10.0, step: float = 0.5
) -> tuple[np.ndarray, float]:
    a = estimate_skew(gray, max_angle=max_angle, step=step)
    if abs(a) < 0.5:
        return gray, 0.0
    h, w = gray.shape
    M = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1.0)
    rotated = cv2.warpAffine(gray, M, (w, h), flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_REPLICATE)
    return rotated, float(a)


def deskew(gray: np.ndarray, max_angle: float = 10.0, step: float = 0.5) -> np.ndarray:
    rotated, _ = deskew_with_angle(gray, max_angle=max_angle, step=step)
    return rotated


def crop_to_text(gray: np.ndarray, margin_x: float = 0.05, margin_y: float = 0.12) -> np.ndarray:
    mask = _otsu_text_mask(gray)
    pts = cv2.findNonZero(mask)
    if pts is None or len(pts) < 20:
        return gray
    x, y, w, h = cv2.boundingRect(pts)
    mx, my = int(w * margin_x) + 2, int(h * margin_y) + 2
    H, W = gray.shape
    return gray[max(y - my, 0):min(y + h + my, H), max(x - mx, 0):min(x + w + mx, W)]


def fit_to_canvas(gray: np.ndarray, h: int = IMG_H, w: int = IMG_W) -> np.ndarray:
    gh, gw = gray.shape
    new_w = max(1, int(round(gw * h / max(gh, 1))))
    resized = cv2.resize(gray, (min(new_w, w), h), interpolation=cv2.INTER_AREA)
    canvas = np.full((h, w), int(np.median(gray)), dtype=np.uint8)
    canvas[:, :resized.shape[1]] = resized
    return canvas


def limit_size(gray: np.ndarray, max_h: int = 128) -> np.ndarray:
    """Perkecil citra resolusi sangat tinggi sebelum tahap akhir (hemat komputasi)."""
    h, w = gray.shape
    if h <= max_h:
        return gray
    s = max_h / h
    return cv2.resize(gray, (max(1, int(w * s)), max_h), interpolation=cv2.INTER_AREA)


def _find_sign_divider_cut(gray_dark_on_light: np.ndarray):
    """Deteksi garis pembatas horizontal kontinu pada plang jalan dwibahasa."""
    H, W = gray_dark_on_light.shape
    if H < 32 or W < 60:
        return None
    bw = _otsu_only(gray_dark_on_light)
    cx0, cx1 = int(W * 0.15), max(int(W * 0.15) + 1, int(W * 0.85))
    sub = bw[:, cx0:cx1]
    cw = cx1 - cx0

    seg_w = max(20, int(cw * 0.42))
    horiz = cv2.morphologyEx(sub, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (seg_w, 1)))
    horiz = cv2.dilate(horiz, cv2.getStructuringElement(cv2.MORPH_RECT, (7, 3)))
    num, _, stats, _ = cv2.connectedComponentsWithStats(horiz)

    best_cut = None
    best_w = 0
    for idx in range(1, num):
        _, y, rw, rh, _ = stats[idx]
        if rw < cw * 0.48 or rh > max(7, int(H * 0.15)):
            continue
        if (y + 0.5 * rh) > 0.68 * H:
            continue
        below_body = sub[min(H - 1, y + rh + 2):int(H * 0.96), :]
        if not below_body.size or float((below_body > 0).mean()) < 0.020:
            continue
        if rw > best_w:
            best_w = rw
            best_cut = min(H - 10, y + rh + 1)
    return best_cut


def select_text_line(gray: np.ndarray, was_dark_plate: bool = False,
                     min_density: float = 0.018) -> np.ndarray:
    """Pilih baris Aksara Sunda dari citra yang mungkin memuat plang dwibahasa atau keterangan."""
    H, W = gray.shape

    if was_dark_plate:
        # Abaikan pita langit/bingkai padat yang menempel langsung di tepi paling atas/bawah
        bw_full = _otsu_only(gray)
        row_full = (bw_full > 0).mean(axis=1)
        top_trim = 0
        while top_trim < int(H * 0.28) and row_full[top_trim] > 0.65:
            top_trim += 1
        bot_trim = H
        while bot_trim > int(H * 0.72) and row_full[bot_trim - 1] > 0.65:
            bot_trim -= 1
        if top_trim > 0 or bot_trim < H:
            gray = gray[top_trim:bot_trim, :]
            H, W = gray.shape

        div_y = _find_sign_divider_cut(gray)
        if div_y is not None and (H - div_y) >= 12:
            gray = gray[div_y:, :]
            H, W = gray.shape

    bw = _otsu_only(gray)
    cx0, cx1 = int(W * 0.16), max(int(W * 0.16) + 1, int(W * 0.84))
    dyn_range = float(np.percentile(gray[:, cx0:cx1], 96) - np.percentile(gray[:, cx0:cx1], 4))
    use_bw = dyn_range >= 115.0 and (0.02 <= float((bw[:, cx0:cx1] > 0).mean()) <= 0.42)
    pmask = bw if use_bw else _otsu_text_mask(gray)

    density = (pmask[:, cx0:cx1] > 0).mean(axis=1)
    rows = density > min_density
    if not rows.any():
        return gray

    bands, start = [], None
    for y, active in enumerate(rows):
        if active and start is None:
            start = y
        elif not active and start is not None:
            bands.append([start, y])
            start = None
    if start is not None:
        bands.append([start, H])

    bands = [b for b in bands if (b[1] - b[0]) >= max(2, int(H * 0.025))]
    if not bands:
        return gray

    heights = [b[1] - b[0] for b in bands]
    gap_limit = max(2, int(max(heights) * 0.08))
    merged = [bands[0][:]]
    for a, b in bands[1:]:
        if a - merged[-1][1] <= gap_limit:
            merged[-1][1] = b
        else:
            merged.append([a, b])

    if len(merged) >= 2:
        max_h = max(b - a for a, b in merged)
        consolidated = []
        i = 0
        while i < len(merged):
            cur = merged[i][:]
            if (cur[1] - cur[0]) < 0.35 * max_h and i + 1 < len(merged):
                nxt = merged[i + 1]
                if (nxt[1] - nxt[0]) >= 0.45 * max_h and (nxt[0] - cur[1]) <= int(max_h * 0.20):
                    cur = [cur[0], nxt[1]]
                    i += 1
            while i + 1 < len(merged):
                nxt = merged[i + 1]
                if (cur[1] - cur[0]) >= 0.45 * max_h and (nxt[1] - nxt[0]) < 0.35 * max_h and (nxt[0] - cur[1]) <= int(max_h * 0.20):
                    cur[1] = nxt[1]
                    i += 1
                else:
                    break
            consolidated.append(cur)
            i += 1
        merged = consolidated

    if len(merged) >= 2:
        max_h = max(b - a for a, b in merged)
        viable = [band for band in merged if (band[1] - band[0]) >= 0.60 * max_h]
        if len(viable) == 1:
            a, b = viable[0]
            pad_top = max(2, int((b - a) * 0.18))
            pad_bot = max(2, int((b - a) * 0.12))
            return gray[max(0, a - pad_top):min(H, b + pad_bot), :]
        if len(viable) >= 2:
            def score_aksara_band(band, idx):
                a, b = band
                bh = b - a
                pa, pb = max(0, a - int(bh * 0.18)), min(H, b + int(bh * 0.16))
                sub = pmask[pa:pb, cx0:cx1]
                sh_sub = pb - pa
                num, _, stats, _ = cv2.connectedComponentsWithStats(sub)
                tops, bots, diacritics, main_g = [], [], 0, 0
                for k in range(1, num):
                    _, cy, cw, ch, area = stats[k]
                    if area < 4 or cw > 0.45 * (cx1 - cx0):
                        continue
                    if ch >= 0.34 * sh_sub:
                        main_g += 1
                        tops.append(cy / sh_sub)
                        bots.append((cy + ch) / sh_sub)
                    elif 0.07 * sh_sub <= ch < 0.34 * sh_sub:
                        diacritics += 1
                if main_g < 2:
                    return -10.0
                var_sc = (float(np.std(tops)) + float(np.std(bots))) * 4.0 if len(tops) > 1 else 0.0
                diac_sc = diacritics / max(main_g, 1)
                pos_bonus = (0.25 if was_dark_plate else 0.0) * (idx / max(len(viable) - 1, 1))
                area_bonus = 0.15 * float((sub > 0).mean())
                return diac_sc * 2.0 + var_sc + pos_bonus + area_bonus

            best_i = max(range(len(viable)), key=lambda idx: score_aksara_band(viable[idx], idx))
            a, b = viable[best_i]
            pad_top = max(2, int((b - a) * 0.18))
            pad_bot = max(2, int((b - a) * 0.12))
            return gray[max(0, a - pad_top):min(H, b + pad_bot), :]
    elif len(merged) == 1 and was_dark_plate:
        a, b = merged[0]
        if (b - a) < 0.72 * H:
            pad = max(2, int((b - a) * 0.16))
            return gray[max(0, a - pad):min(H, b + pad), :]

    return gray


def _encode_png_bytes(image: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", image)
    if not ok:
        raise RuntimeError("Gagal mengenkode citra ke PNG")
    return buf.tobytes()


def _write_png(path: Path, image: np.ndarray) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_encode_png_bytes(image))
    return str(path)


def render_debug_summary(debug_info: dict, panel_width: int = 820) -> np.ndarray:
    """Susun lembar visualisasi vertikal seluruh tahapan preprocessing untuk inspeksi mata."""
    stages = debug_info.get("stages", {})
    ordered_items = [
        ("1. Input crop (frontend)", stages.get("input_crop"), False),
        ("2. Grayscale + normalisasi polaritas", stages.get("grayscale_polarity"), False),
        ("3. select_text_line (opsional)", stages.get("select_text_line"), False),
        ("4. Deskew", stages.get("deskew"), False),
        ("5. crop_to_text (batas tinta + margin)", stages.get("crop_to_text"), False),
        ("6. Final kanvas model (zoom 4x nearest)", stages.get("final_canvas"), True),
    ]

    pad = 14
    max_im_w = panel_width - 2 * pad
    blocks: list[np.ndarray] = []

    header = np.full((52, panel_width, 3), 245, dtype=np.uint8)
    hdr_text = (
        f"line_autocrop={'ON' if debug_info.get('line_autocrop') else 'OFF (manual crop)'}  |  "
        f"dark_bg={debug_info.get('was_dark_background')}  |  "
        f"skew={debug_info.get('skew_angle', 0.0):+.1f} deg"
    )
    cv2.putText(header, hdr_text, (pad, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (25, 25, 25), 1, cv2.LINE_AA)
    blocks.append(header)

    for label, stage_im, nearest_zoom in ordered_items:
        if stage_im is None:
            row = np.full((38, panel_width, 3), 252, dtype=np.uint8)
            cv2.putText(
                row,
                f"{label}: [dilewati / tidak aktif]",
                (pad, 24),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.48,
                (130, 130, 130),
                1,
                cv2.LINE_AA,
            )
            blocks.append(row)
            continue

        vis = cv2.cvtColor(stage_im, cv2.COLOR_GRAY2BGR) if stage_im.ndim == 2 else stage_im.copy()
        sh, sw = vis.shape[:2]
        if nearest_zoom:
            scale = min(4.0, max_im_w / max(sw, 1))
            disp = cv2.resize(
                vis,
                (max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))),
                interpolation=cv2.INTER_NEAREST,
            )
        else:
            scale = min(2.0, max_im_w / max(sw, 1), 150.0 / max(sh, 1))
            interp = cv2.INTER_NEAREST if scale > 1.0 else cv2.INTER_AREA
            disp = cv2.resize(
                vis,
                (max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))),
                interpolation=interp,
            )

        dh, dw = disp.shape[:2]
        block = np.full((dh + 36, panel_width, 3), 255, dtype=np.uint8)
        cv2.putText(
            block,
            f"{label}  ({sw}x{sh} px)",
            (pad, 20),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.50,
            (30, 60, 110),
            1,
            cv2.LINE_AA,
        )
        y0, x0 = 28, pad
        block[y0:y0 + dh, x0:x0 + dw] = disp
        cv2.rectangle(block, (x0 - 1, y0 - 1), (x0 + dw, y0 + dh), (180, 110, 40), 1)
        blocks.append(block)

    return np.vstack(blocks)


def save_debug_stages(
    debug_info: dict, out_dir: str | os.PathLike, prefix: str = ""
) -> dict[str, str]:
    """Simpan seluruh tahapan preprocessing ke `out_dir` dan kembalikan peta path berkas."""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    pfx = f"{prefix}-" if prefix else ""
    stages = debug_info.get("stages", {})
    saved: dict[str, str] = {}

    stage_files = [
        ("input_crop", f"{pfx}01_input_crop.png"),
        ("grayscale_polarity", f"{pfx}02_grayscale_polarity.png"),
        ("select_text_line", f"{pfx}03_select_text_line.png"),
        ("deskew", f"{pfx}04_deskew.png"),
        ("crop_to_text", f"{pfx}05_crop_to_text.png"),
    ]
    for key, filename in stage_files:
        im = stages.get(key)
        if im is not None:
            saved[key] = _write_png(target / filename, im)

    final_im = stages.get("final_canvas")
    if final_im is not None:
        fh, fw = final_im.shape[:2]
        saved["final_canvas"] = _write_png(target / f"{pfx}06_final_{fh}x{fw}.png", final_im)
        zoom = cv2.resize(final_im, (fw * 4, fh * 4), interpolation=cv2.INTER_NEAREST)
        saved["final_canvas_zoom4x"] = _write_png(
            target / f"{pfx}06_final_{fh}x{fw}_zoom4x.png", zoom
        )

    summary = render_debug_summary(debug_info)
    saved["summary_panel"] = _write_png(target / f"{pfx}00_summary_panel.png", summary)
    return saved


def encode_debug_stages_base64(debug_info: dict) -> dict[str, str | None]:
    """Enkode tahapan preprocessing menjadi data URI PNG (`data:image/png;base64,...`)."""
    stages = debug_info.get("stages", {})
    encoded: dict[str, str | None] = {}
    for key in (
        "input_crop",
        "grayscale_polarity",
        "select_text_line",
        "deskew",
        "crop_to_text",
        "final_canvas",
    ):
        im = stages.get(key)
        if im is None:
            encoded[key] = None
        else:
            b64 = base64.b64encode(_encode_png_bytes(im)).decode("ascii")
            encoded[key] = f"data:image/png;base64,{b64}"

    final_im = stages.get("final_canvas")
    if final_im is not None:
        fh, fw = final_im.shape[:2]
        zoom = cv2.resize(final_im, (fw * 4, fh * 4), interpolation=cv2.INTER_NEAREST)
        b64_zoom = base64.b64encode(_encode_png_bytes(zoom)).decode("ascii")
        encoded["final_canvas_zoom4x"] = f"data:image/png;base64,{b64_zoom}"
    return encoded


def preprocess(
    img: np.ndarray,
    h: int = IMG_H,
    w: int = IMG_W,
    *,
    line_autocrop: bool | None = None,
    return_debug: bool = False,
    debug_dir: str | os.PathLike | None = None,
    debug_prefix: str = "",
):
    """Foto crop (BGR/gray, uint8) -> (h, w) uint8, teks gelap di latar terang.

    Secara default (`line_autocrop=None` -> `False`), `select_text_line()` dilewati
    karena input aplikasi web sudah berupa crop satu baris Aksara Sunda.
    Berikan `line_autocrop=True` (atau env `AKSARA_LINE_AUTOCROP=1`) bila input masih
    berupa foto multi-baris / plang dwibahasa.
    """
    use_autocrop = resolve_line_autocrop(line_autocrop)
    collect_debug = bool(return_debug or debug_dir is not None)

    g_raw = to_gray(img)
    was_dark = is_dark_background(g_raw)
    g = (255 - g_raw) if was_dark else g_raw
    stage_gray_pol = g.copy() if collect_debug else None

    pre_skew_angle = 0.0
    stage_select_line = None
    if use_autocrop:
        if was_dark:
            # Plang jalan sering miring; luruskan dulu supaya garis pembatas horizontal sejajar.
            g, pre_skew_angle = deskew_with_angle(g)
        g = select_text_line(g, was_dark_plate=was_dark)
        if collect_debug:
            stage_select_line = g.copy()

    g = limit_size(g)
    max_skew = (6.0 if was_dark else 10.0) if use_autocrop else 10.0
    g, skew_angle = deskew_with_angle(g, max_angle=max_skew, step=0.5)
    stage_deskew = g.copy() if collect_debug else None

    g = crop_to_text(g)
    stage_crop_text = g.copy() if collect_debug else None

    g = enhance(g)
    canvas = fit_to_canvas(g, h=h, w=w)

    if not collect_debug:
        return canvas

    stages: dict[str, np.ndarray | None] = {
        "input_crop": img.copy(),
        "grayscale_polarity": stage_gray_pol,
        "select_text_line": stage_select_line,
        "deskew": stage_deskew,
        "crop_to_text": stage_crop_text,
        "final_canvas": canvas.copy(),
    }
    debug_info: dict = {
        "line_autocrop": use_autocrop,
        "was_dark_background": bool(was_dark),
        "pre_skew_angle": round(float(pre_skew_angle), 3) if (use_autocrop and was_dark) else None,
        "skew_angle": round(float(skew_angle), 3),
        "input_shape": tuple(int(v) for v in img.shape),
        "output_shape": tuple(int(v) for v in canvas.shape),
        "stages": stages,
        "saved_files": {},
    }
    if debug_dir is not None:
        debug_info["saved_files"] = save_debug_stages(
            debug_info, debug_dir, prefix=debug_prefix
        )
    if return_debug:
        return canvas, debug_info
    return canvas
