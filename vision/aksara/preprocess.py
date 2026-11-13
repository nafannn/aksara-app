"""Preprocessing OpenCV (A2): foto crop baris aksara -> citra model (IMG_H x IMG_W, uint8).

Urutan: grayscale -> normalisasi polaritas (teks gelap di latar terang) -> CLAHE
-> denoise ringan -> deskew (projection profile) -> crop rapat -> resize + padding.
Binarisasi sengaja TIDAK dipakai sebagai keluaran: binarisasi agresif bisa membuang
rarangkén yang tipis. Biner hanya dipakai internal untuk mencari posisi teks.
"""
import os

import cv2
import numpy as np
from .config import IMG_H, IMG_W

# Pemilihan satu baris teks otomatis; bisa dimatikan untuk membandingkan hasil.
LINE_AUTOCROP = os.environ.get("AKSARA_LINE_AUTOCROP", "1") == "1"


def to_gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 3:
        return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img


def _otsu_text_mask(gray: np.ndarray) -> np.ndarray:
    """Mask teks (255 = teks); asumsi teks gelap di latar terang.
    Gabungan Otsu (global) + adaptif (tahan gradien/bayangan) supaya bagian teks
    yang kontrasnya rendah tidak terpotong saat crop."""
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ad = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                               cv2.THRESH_BINARY_INV, 21, 10)
    ad = cv2.medianBlur(ad, 3)
    # Otsu pada latar bergradien bisa menandai separuh gambar sebagai 'teks' -> pakai adaptif saja
    mask = ad if (bw == 255).mean() > 0.4 else cv2.bitwise_or(bw, ad)
    return mask


def normalize_polarity(gray: np.ndarray) -> np.ndarray:
    """Pastikan teks gelap di latar terang.
    Latar diperkirakan dari median piksel tepi (teks adalah minoritas piksel)."""
    h, w = gray.shape
    b = max(1, int(min(h, w) * 0.12))
    border = np.concatenate([gray[:b].ravel(), gray[-b:].ravel(),
                             gray[:, :b].ravel(), gray[:, -b:].ravel()])
    return 255 - gray if np.median(border) < 128 else gray


def enhance(gray: np.ndarray) -> np.ndarray:
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4))
    out = clahe.apply(gray)
    return cv2.fastNlMeansDenoising(out, None, h=7, templateWindowSize=5, searchWindowSize=15)


def estimate_skew(gray: np.ndarray, max_angle: float = 10.0, step: float = 0.5) -> float:
    mask = _otsu_text_mask(gray)
    h, w = mask.shape
    best, best_score = 0.0, -1.0
    for a in np.arange(-max_angle, max_angle + 1e-6, step):
        M = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1.0)
        r = cv2.warpAffine(mask, M, (w, h), flags=cv2.INTER_NEAREST)
        score = np.var(r.sum(axis=1).astype(np.float32))
        if score > best_score:
            best, best_score = a, score
    return best


def deskew(gray: np.ndarray) -> np.ndarray:
    a = estimate_skew(gray)
    if abs(a) < 0.5:
        return gray
    h, w = gray.shape
    M = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1.0)
    return cv2.warpAffine(gray, M, (w, h), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REPLICATE)


def crop_to_text(gray: np.ndarray, margin: float = 0.12) -> np.ndarray:
    mask = _otsu_text_mask(gray)
    pts = cv2.findNonZero(mask)
    if pts is None or len(pts) < 20:
        return gray
    x, y, w, h = cv2.boundingRect(pts)
    mx, my = int(w * margin) + 2, int(h * margin) + 2
    H, W = gray.shape
    return gray[max(y - my, 0):min(y + h + my, H), max(x - mx, 0):min(x + w + mx, W)]


def fit_to_canvas(gray: np.ndarray, h: int = IMG_H, w: int = IMG_W) -> np.ndarray:
    gh, gw = gray.shape
    new_w = max(1, int(round(gw * h / gh)))
    resized = cv2.resize(gray, (min(new_w, w), h), interpolation=cv2.INTER_AREA)
    canvas = np.full((h, w), int(np.median(gray)), dtype=np.uint8)
    canvas[:, :resized.shape[1]] = resized
    return canvas


def limit_size(gray: np.ndarray, max_h: int = 96) -> np.ndarray:
    """Perkecil foto resolusi tinggi dulu (hemat waktu; model toh hanya melihat IMG_H piksel)."""
    h, w = gray.shape
    if h <= max_h:
        return gray
    s = max_h / h
    return cv2.resize(gray, (max(1, int(w * s)), max_h), interpolation=cv2.INTER_AREA)


def select_text_line(gray: np.ndarray, min_density: float = 0.02,
                     merge_ratio: float = 0.45) -> np.ndarray:
    """Pilih satu baris teks bila foto memuat lebih dari satu pita tulisan.

    Plang nama jalan sering memuat baris Latin di atas baris aksara. Model hanya
    mengenal satu baris per gambar, sehingga mencampur keduanya merusak bacaan.
    Pita dideteksi dari profil proyeksi horizontal: baris yang punya tinta lalu
    digabung bila jaraknya kecil (rarangkén bisa terpisah dari aksara induk).
    Pita dengan luas tinta terbesar dipertahankan; tinggi dipakai sebagai pemecah
    seri. Bila hanya ada satu pita, gambar dikembalikan apa adanya.
    """
    mask = _otsu_text_mask(gray)
    density = (mask > 0).mean(axis=1)
    rows = density > min_density
    if not rows.any():
        return gray

    bands, start = [], None
    for y, active in enumerate(rows):
        if active and start is None:
            start = y
        elif not active and start is not None:
            bands.append((start, y))
            start = None
    if start is not None:
        bands.append((start, len(rows)))

    heights = [b - a for a, b in bands]
    gap_limit = max(2, int(np.median(heights) * merge_ratio))
    merged = [list(bands[0])]
    for a, b in bands[1:]:
        if a - merged[-1][1] <= gap_limit:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    if len(merged) < 2:
        return gray

    def ink_area(band):
        a, b = band
        return int((mask[a:b] > 0).sum())

    best = max(merged, key=lambda band: (ink_area(band), band[1] - band[0]))
    a, b = best
    pad = max(2, int((b - a) * 0.12))
    return gray[max(a - pad, 0):min(b + pad, gray.shape[0])]


def preprocess(img: np.ndarray) -> np.ndarray:
    """Foto crop (BGR/gray, uint8) -> (IMG_H, IMG_W) uint8, teks gelap di latar terang."""
    g = to_gray(img)
    g = normalize_polarity(g)
    g = crop_to_text(g)
    if LINE_AUTOCROP:
        # Deteksi pita HARUS pada resolusi penuh: setelah diperkecil ke 96 px,
        # baris Latin dan baris aksara menyatu menjadi satu blok.
        g = select_text_line(g)
    g = limit_size(g)
    g = deskew(g)
    g = crop_to_text(g)
    g = enhance(g)
    return fit_to_canvas(g)
