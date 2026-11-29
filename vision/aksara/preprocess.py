"""Preprocessing OpenCV (A2): foto crop baris aksara -> citra model (IMG_H x IMG_W, uint8).

Urutan:
1. Grayscale & deteksi polaritas idempoten berbasis distribusi persentil lokal
   (tahan terhadap plang tiga-level: bayangan besi gelap + pelat hijau + huruf putih).
2. Pemisahan baris Aksara Sunda otomatis (`select_text_line`):
   - Memotong garis pembatas horizontal pada plang jalan dwibahasa (Latin di atas,
     Aksara Sunda di bawah) setelah pelurusan kemiringan (*deskew*).
   - Mengabaikan teks keterangan/transliterasi kecil di bawah baris aksara utama.
   - Memilih pita berstruktur rarangkén Aksara Sunda bila terdapat dua baris seukuran.
3. Pelurusan kemiringan (*deskew*), crop rapat ke area tinta, CLAHE + *denoise* ringan,
   dan penempatan proporsional ke kanvas (IMG_H x IMG_W).
"""
import os

import cv2
import numpy as np
from .config import IMG_H, IMG_W

LINE_AUTOCROP = os.environ.get("AKSARA_LINE_AUTOCROP", "1") == "1"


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


def deskew(gray: np.ndarray, max_angle: float = 10.0, step: float = 0.5) -> np.ndarray:
    a = estimate_skew(gray, max_angle=max_angle, step=step)
    if abs(a) < 0.5:
        return gray
    h, w = gray.shape
    M = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1.0)
    return cv2.warpAffine(gray, M, (w, h), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REPLICATE)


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


def preprocess(img: np.ndarray, h: int = IMG_H, w: int = IMG_W) -> np.ndarray:
    """Foto crop (BGR/gray, uint8) -> (h, w) uint8, teks gelap di latar terang."""
    g = to_gray(img)
    was_dark = is_dark_background(g)
    g = (255 - g) if was_dark else g

    if was_dark:
        # Plang jalan sering miring; luruskan dulu supaya garis pembatas horizontal sejajar.
        g = deskew(g)
    if LINE_AUTOCROP:
        g = select_text_line(g, was_dark_plate=was_dark)
    g = limit_size(g)
    g = deskew(g, max_angle=6.0 if was_dark else 10.0, step=0.5)
    g = crop_to_text(g)
    g = enhance(g)
    return fit_to_canvas(g, h=h, w=w)
