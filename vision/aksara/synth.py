"""Generator data sintetis (A1): teks Aksara Sunda -> 'foto plang / tulisan' tiruan.

Meniru variasi dunia nyata secara menyeluruh:
- Multi-font Unicode Aksara Sunda (dengan pemeriksaan cakupan glif otomatis agar bebas kotak `.notdef`).
- Variasi spasi antar-gugus (*tracking*) supaya model tidak menyisipkan spasi semu di tengah kata.
- Kemiringan tipografi (*oblique/italic shear*) dan rasio lebar huruf (*condensed* hingga lebar),
  meniru tipografi plang jalan Jawa Barat serta cetakan sempit.
- Tanda titik singkatan visual (mis. `ᮏ᮪.ᮜ᮪.`) dan garis pembatas plang/kertas bergaris dengan
  label target tetap murni Aksara Sunda (U+1B80-U+1BBF + spasi).
- Efek pencahayaan, relief/bayangan timbul plang logam, distorsi elastis ringan (tulisan tangan),
  perspektif, rotasi, blur, derau sensor, dan kompresi JPEG.
"""
import csv
import glob
import os
import random

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .charset import (
    DIGITS,
    MEDIAL,
    NGALAGENA,
    NGALAGENA_TAMBAHAN,
    PAMAEH,
    SIGN_AKHIR,
    SPACE,
    SWARA,
    VOKAL,
    VOCAB,
)
from .latin2aksara import latin_to_aksara

_MARKS = set(MEDIAL + VOKAL + SIGN_AKHIR + PAMAEH)
_FONT_SUPPORT_CACHE: dict[str, set[str]] = {}

# Awalan nama jalan yang lazim muncul pada plang fisik (beserta varian titik visual)
_STREET_PREFIXES = [
    ("ᮏᮜᮔ᮪", "ᮏᮜᮔ᮪"),
    ("ᮏ᮪ᮜ᮪", "ᮏ᮪.ᮜ᮪."),
    ("ᮏ᮪ᮜ᮪", "ᮏ᮪ᮜ᮪"),
    ("ᮏᮜ", "ᮏ.ᮜ."),
    ("ᮏ᮪ᮜ᮪ ᮓ᮪ᮛ᮪", "ᮏ᮪.ᮜ᮪. ᮓ᮪.ᮛ᮪."),
]


# ---------- pemeriksaan cakupan font ----------
def supported_chars(font_path: str) -> set[str]:
    """Kembalikan himpunan karakter VOCAB yang ter-render valid (bukan kotak .notdef)."""
    if font_path in _FONT_SUPPORT_CACHE:
        return _FONT_SUPPORT_CACHE[font_path]
    font = ImageFont.truetype(font_path, 36)
    notdef_bytes = bytes(font.getmask("\ufffe"))
    ok = set()
    # Pastikan spasi benar-benar kosong (beberapa font komunitas menggambar kotak pada U+0020)
    sp_mask = np.array(font.getmask(" "))
    if sp_mask.size == 0 or sp_mask.max() == 0:
        ok.add(SPACE)
    for ch in VOCAB[2:]:
        m = font.getmask(ch)
        b = bytes(m)
        if b and b != notdef_bytes:
            ok.add(ch)
    _FONT_SUPPORT_CACHE[font_path] = ok
    return ok


def split_clusters(text: str) -> list[str]:
    """Pecah string Aksara Sunda menjadi daftar gugus (aksara induk + rarangkén) dan spasi."""
    clusters: list[str] = []
    for ch in text:
        if ch == " ":
            clusters.append(" ")
        elif ch in _MARKS and clusters and clusters[-1] != " ":
            clusters[-1] += ch
        else:
            clusters.append(ch)
    return clusters


# ---------- teks ----------
def random_syllable(rng: random.Random) -> str:
    r = rng.random()
    if r < 0.09:
        s = rng.choice(SWARA)
        if rng.random() < 0.22:
            s += rng.choice(SIGN_AKHIR)
        return s
    if r < 0.11:
        return rng.choice(DIGITS)
    pool = NGALAGENA if rng.random() < 0.90 else NGALAGENA_TAMBAHAN
    s = rng.choice(pool)
    if rng.random() < 0.18:
        s += rng.choice(MEDIAL)
    if rng.random() < 0.56:
        s += rng.choice(VOKAL)
    q = rng.random()
    if q < 0.22:
        s += rng.choice(SIGN_AKHIR)
    elif q < 0.34 and not s.endswith(tuple(VOKAL)):
        s += PAMAEH
    elif q < 0.41 and not s.endswith(tuple(VOKAL)):
        # Meniru plang besi yang diketik per huruf Latin dengan menyisipkan swara 'ᮃ' setelah konsonan
        s += "ᮃ"
    return s


def random_word(rng: random.Random) -> str:
    return "".join(random_syllable(rng) for _ in range(rng.randint(1, 4)))


def load_seed_words(path: str):
    with open(path, encoding="utf-8") as f:
        return [latin_to_aksara(line.strip()) for line in f if line.strip()]


def random_text_pair(rng: random.Random, seed_words) -> tuple[str, str]:
    """Kembalikan `(label_bersih, teks_visual)`.

    `teks_visual` sesekali memuat titik singkatan jalan (mis. `ᮏ᮪.ᮜ᮪.`) sebagaimana
    tercetak di plang fisik, sedangkan `label_bersih` tetap murni U+1B80-U+1BBF + spasi
    sesuai kontrak API agar model belajar mengabaikan titik sebagai `<blank>`.
    """
    mode = rng.random()
    if seed_words and mode < 0.30:
        # Gaya plang jalan: awalan jalan + 1-2 kata
        clean_p, vis_p = rng.choice(_STREET_PREFIXES)
        tail = [rng.choice(seed_words) for _ in range(rng.choice([1, 1, 2]))]
        clean = f"{clean_p} {' '.join(tail)}"
        vis = f"{vis_p} {' '.join(tail)}"
        return clean, vis
    if seed_words and mode < 0.62:
        parts = [rng.choice(seed_words) for _ in range(rng.choice([1, 1, 2, 2]))]
        s = " ".join(parts)
        return s, s
    parts = [random_word(rng) for _ in range(rng.choice([1, 1, 2, 2, 3]))]
    s = " ".join(parts)
    return s, s


def random_text(rng: random.Random, seed_words) -> str:
    clean, _ = random_text_pair(rng, seed_words)
    return clean


# ---------- render ----------
def _lum(bgr):
    b, g, r = bgr
    return 0.114 * b + 0.587 * g + 0.299 * r


def _pick_colors(rng: random.Random):
    bg = [rng.randint(0, 255) for _ in range(3)]
    if rng.random() < 0.60:  # warna plang & kertas nyata: hijau jalan, biru, hitam, putih/abu kertas
        bg = rng.choice([
            [42, 92, 40], [32, 74, 34], [55, 110, 52],   # hijau plang Bandung
            [120, 70, 20], [40, 30, 110], [32, 34, 36],  # biru/marun/hitam plang
            [242, 242, 240], [218, 218, 215], [195, 200, 202],  # kertas terang/abu
        ])
        bg = [int(np.clip(c + rng.randint(-22, 22), 0, 255)) for c in bg]
    fg = [250, 250, 250] if _lum(bg) < 135 else [18, 18, 18]
    fg = [int(np.clip(c + rng.randint(-30, 30), 0, 255)) for c in fg]
    if abs(_lum(fg) - _lum(bg)) < 70:
        fg = [255, 255, 255] if _lum(bg) < 135 else [0, 0, 0]
    return bg, fg


def _choose_font(text: str, font_paths: list[str], rng: random.Random) -> str:
    needed = {c for c in text if c == " " or (0x1B80 <= ord(c) <= 0x1BBF)}
    compatible = [fp for fp in font_paths if needed.issubset(supported_chars(fp))]
    return rng.choice(compatible if compatible else font_paths)


def _load_truetype(font_path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(font_path, size, layout_engine=ImageFont.Layout.RAQM)
    except (OSError, ValueError, AttributeError):
        return ImageFont.truetype(font_path, size)


def _load_dot_font(size: int):
    dot_size = max(18, int(size * 0.75))
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
    ):
        if os.path.exists(candidate):
            try:
                return ImageFont.truetype(candidate, dot_size)
            except OSError:
                continue
    return ImageFont.load_default()


def _render_mask(vis_text: str, font_path: str, size: int, stroke: int, rng: random.Random) -> np.ndarray:
    font = _load_truetype(font_path, size)
    dot_font = _load_dot_font(size) if "." in vis_text else None

    # Variasi tracking (jarak antar-gugus dalam satu kata) agar model tidak mengira celah kecil = spasi
    use_tracking = "." in vis_text or rng.random() < 0.55
    tracking_px = rng.uniform(0.0, size * 0.16) if use_tracking else 0.0
    space_px = size * rng.uniform(0.42, 0.90)

    probe_w = int(size * (len(vis_text) + 8) + len(vis_text) * tracking_px)
    probe_h = int(size * 3.4)
    probe = Image.new("L", (max(128, probe_w), max(96, probe_h)), 0)
    d = ImageDraw.Draw(probe)

    if not use_tracking:
        d.text((size, size), vis_text, font=font, fill=255, stroke_width=stroke)
    else:
        # Render per gugus aksara supaya setiap rarangkén tetap terikat sempurna oleh RAQM pada induknya
        x = float(size)
        y = float(size)
        tokens = split_clusters(vis_text)
        for tok in tokens:
            if tok == " ":
                x += space_px
                continue
            if tok == ".":
                df = dot_font or font
                d.text((int(round(x)), int(round(y + size * 0.18))), ".", font=df, fill=255)
                x += max(4.0, size * 0.22)
                continue
            has_dot = tok.endswith(".")
            core = tok.rstrip(".")
            if core:
                d.text((int(round(x)), int(round(y))), core, font=font, fill=255, stroke_width=stroke)
                adv = d.textlength(core, font=font)
                x += max(adv, size * 0.25) + tracking_px + rng.uniform(-size * 0.02, size * 0.03)
            if has_dot:
                df = dot_font or font
                d.text((int(round(x - tracking_px * 0.5)), int(round(y + size * 0.16))), ".", font=df, fill=255)
                x += max(4.0, size * 0.20)

    arr = np.array(probe)
    pts = cv2.findNonZero(arr)
    if pts is None:
        return np.zeros((size, size * 2), dtype=np.uint8)
    bx, by, bw, bh = cv2.boundingRect(pts)
    mask = arr[by:by + bh, bx:bx + bw]

    # Transformasi tipografi: kemiringan miring/oblique (khas plang jalan Bandung) & skala lebar (condensed/lebar)
    shear = rng.uniform(-0.08, 0.30) if rng.random() < 0.65 else 0.0
    w_scale = rng.uniform(0.60, 1.25) if rng.random() < 0.65 else 1.0
    if abs(shear) > 1e-3 or abs(w_scale - 1.0) > 1e-3:
        mh, mw = mask.shape
        shift_x = max(0.0, -shear * mh)
        out_w = max(8, int(np.ceil(mw * w_scale + abs(shear) * mh)) + 4)
        M = np.float32([[w_scale, shear, shift_x + 2.0], [0.0, 1.0, 0.0]])
        mask = cv2.warpAffine(mask, M, (out_w, mh), flags=cv2.INTER_LINEAR, borderValue=0)

    # Distorsi elastis halus untuk meniru ketidakteraturan tulisan tangan / kuas
    if rng.random() < 0.22:
        mh, mw = mask.shape
        amp = max(1.0, mh * rng.uniform(0.02, 0.055))
        dx = cv2.GaussianBlur(
            np.random.default_rng(rng.randint(0, 2**31)).normal(0, amp, (mh, mw)).astype(np.float32),
            (0, 0), sigmaX=max(3.0, mh * 0.22)
        )
        dy = cv2.GaussianBlur(
            np.random.default_rng(rng.randint(0, 2**31)).normal(0, amp * 0.8, (mh, mw)).astype(np.float32),
            (0, 0), sigmaX=max(3.0, mh * 0.22)
        )
        gx, gy = np.meshgrid(np.arange(mw, dtype=np.float32), np.arange(mh, dtype=np.float32))
        mask = cv2.remap(mask, gx + dx, gy + dy, interpolation=cv2.INTER_LINEAR, borderValue=0)

    pts2 = cv2.findNonZero(mask)
    if pts2 is not None:
        x2, y2, w2, h2 = cv2.boundingRect(pts2)
        mask = mask[y2:y2 + h2, x2:x2 + w2]
    return mask


def _gradient(h, w, rng, strength):
    ang = rng.uniform(0, np.pi)
    xs, ys = np.meshgrid(np.linspace(-1, 1, w), np.linspace(-1, 1, h))
    g = xs * np.cos(ang) + ys * np.sin(ang)
    return (g * strength).astype(np.float32)


def _perspective(img, rng, max_frac):
    h, w = img.shape[:2]
    j = lambda m: rng.uniform(-max_frac, max_frac) * m
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([[j(w), j(h)], [w + j(w), j(h)], [w + j(w), h + j(h)], [j(w), h + j(h)]])
    M = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(img, M, (w, h), borderMode=cv2.BORDER_REPLICATE)


def _compose_scene_from_mask(mask: np.ndarray, rng: random.Random, prefer_light: bool = False) -> np.ndarray:
    mh, mw = mask.shape
    padx, pady = int(mw * rng.uniform(0.05, 0.28)), int(mh * rng.uniform(0.16, 0.55))
    H, W = max(16, mh + 2 * pady), max(16, mw + 2 * padx)
    bg, fg = _pick_colors(rng)
    if prefer_light and _lum(bg) < 150 and rng.random() < 0.75:
        base_v = rng.randint(205, 246)
        bg = [int(np.clip(base_v + rng.randint(-10, 10), 0, 255)) for _ in range(3)]
        fg = [int(np.clip(rng.randint(15, 55) + rng.randint(-12, 12), 0, 255)) for _ in range(3)]
    is_dark_sign = _lum(bg) < 135
    canvas = np.zeros((H, W, 3), np.float32)
    canvas[:] = bg
    canvas += _gradient(H, W, rng, rng.uniform(0, 32))[..., None]

    # Kertas bergaris tipis pada latar terang (agar model kebal terhadap buku tulis bergaris)
    if not is_dark_sign and rng.random() < 0.22:
        line_step = max(14, int(mh * rng.uniform(0.45, 0.80)))
        line_col = np.array([max(0, c - rng.randint(15, 38)) for c in bg], dtype=np.float32)
        for ry in range(rng.randint(4, line_step), H, line_step):
            canvas[ry:min(H, ry + rng.choice([1, 2])), :, :] = line_col

    m = np.zeros((H, W), np.float32)
    m[pady:pady + mh, padx:padx + mw] = mask / 255.0
    if rng.random() < 0.35:  # variasi ketebalan stroke
        k = np.ones((2, 2), np.uint8)
        m = cv2.dilate(m, k) if rng.random() < 0.5 else cv2.erode(m, k)

    # Efek bayangan timbul / relief huruf logam pada plang jalan
    if rng.random() < 0.28 and not prefer_light:
        sx, sy = rng.choice([1, 2, 3]), rng.choice([1, 2, 3])
        shadow = np.zeros_like(m)
        shadow[sy:, sx:] = m[:-sy, :-sx]
        shadow_col = 0.0 if is_dark_sign else 255.0
        alpha_sh = rng.uniform(0.30, 0.65)
        for c in range(3):
            canvas[..., c] = canvas[..., c] * (1 - alpha_sh * shadow) + shadow_col * (alpha_sh * shadow)

    for c in range(3):
        canvas[..., c] = canvas[..., c] * (1 - m) + fg[c] * m

    # Sesekali tambahkan garis pembatas plang di atas baris aksara (seperti crop plang jalan asli)
    if is_dark_sign and pady >= 8 and rng.random() < 0.25:
        ry = rng.randint(2, max(3, pady // 2))
        rt = rng.randint(2, max(3, int(mh * 0.08)))
        rx0 = rng.randint(0, max(1, padx // 2))
        cv2.rectangle(canvas, (rx0, ry), (W - rx0 - 1, ry + rt), fg, -1)
    elif rng.random() < 0.20:  # garis bingkai plang
        t = rng.randint(1, 3)
        cv2.rectangle(canvas, (t, t), (W - t - 1, H - t - 1), fg, t)

    img = np.clip(canvas, 0, 255).astype(np.uint8)

    # geometri
    img = _perspective(img, rng, rng.uniform(0.0, 0.065))
    ang = rng.gauss(0, 2.8)
    M = cv2.getRotationMatrix2D((W / 2, H / 2), ang, 1.0)
    img = cv2.warpAffine(img, M, (W, H), borderMode=cv2.BORDER_REPLICATE)

    # efek foto
    f = img.astype(np.float32)
    if rng.random() < 0.22:  # glare
        cx, cy = rng.randint(0, W), rng.randint(0, H)
        yy, xx = np.mgrid[0:H, 0:W]
        glow = np.exp(-(((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * (0.35 * W) ** 2)))
        f += glow[..., None] * rng.uniform(35, 105)
    if rng.random() < 0.25:  # bayangan
        f *= (1 - 0.35 * np.clip(_gradient(H, W, rng, 1.0), 0, 1))[..., None]
    f = f * rng.uniform(0.68, 1.25) + rng.uniform(-28, 28)
    img = np.clip(f, 0, 255).astype(np.uint8)

    if rng.random() < 0.48:  # resolusi rendah
        s = rng.uniform(0.28, 0.72)
        img = cv2.resize(img, (max(8, int(W * s)), max(8, int(H * s))), interpolation=cv2.INTER_AREA)
        img = cv2.resize(img, (W, H), interpolation=cv2.INTER_LINEAR)
    sigma = rng.choice([0, 0, 0.5, 0.9, 1.3, 1.8])
    if sigma:
        img = cv2.GaussianBlur(img, (0, 0), sigma)
    if rng.random() < 0.18:  # motion blur
        k = rng.choice([3, 5, 7])
        kern = np.zeros((k, k), np.float32)
        kern[k // 2, :] = 1.0 / k
        img = cv2.filter2D(img, -1, kern)
    noise = rng.choice([0, 3, 6, 10, 14])
    if noise:
        n = np.random.default_rng(rng.randint(0, 2**31)).normal(0, noise, img.shape)
        img = np.clip(img.astype(np.float32) + n, 0, 255).astype(np.uint8)
    q = rng.randint(32, 94)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])
    return cv2.imdecode(buf, cv2.IMREAD_COLOR) if ok else img


def render_photo(text: str, font_paths: list[str], rng: random.Random, vis_text: str | None = None) -> np.ndarray:
    draw_text = vis_text if vis_text is not None else text
    font_path = _choose_font(text, font_paths, rng)
    size = rng.randint(44, 88)
    stroke = rng.choice([0, 0, 0, 1, 2])
    mask = _render_mask(draw_text, font_path, size, stroke, rng)
    return _compose_scene_from_mask(mask, rng, prefer_light=False)


# ---------- komposisi barisan kata dari glif tulisan asli ----------
def _extract_glyph_alpha(gray: np.ndarray) -> np.ndarray | None:
    """Ekstrak mask alpha halus (0..255) dari satu citra karakter tunggal di atas latar terang."""
    if gray.mean() < 115:
        gray = 255 - gray
    bg = float(np.percentile(gray, 90))
    ink = float(np.percentile(gray, 4))
    if bg - ink < 28:
        return None
    alpha = np.clip((bg - gray.astype(np.float32) - 18.0) * (255.0 / max(bg - ink - 18.0, 20.0)), 0, 255).astype(np.uint8)
    _, bw = cv2.threshold(alpha, 35, 255, cv2.THRESH_BINARY)
    bw = cv2.medianBlur(bw, 3)
    pts = cv2.findNonZero(bw)
    if pts is None or len(pts) < 16:
        return None
    x, y, w, h = cv2.boundingRect(pts)
    crop = alpha[y:y + h, x:x + w].copy()
    crop[crop < 24] = 0
    return crop


def load_real_glyph_bank(csv_path: str) -> dict[str, list[np.ndarray]]:
    """Muat bank mask karakter asli (hanya dari split train!) dikelompokkan per karakter Unicode."""
    bank: dict[str, list[np.ndarray]] = {}
    if not csv_path or not os.path.exists(csv_path):
        return bank
    base = os.path.dirname(csv_path)
    with open(csv_path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            lab = row.get("label", "").strip()
            if len(lab) != 1:
                continue
            p = os.path.join(base, row["file"])
            if not os.path.exists(p):
                continue
            data = np.fromfile(p, dtype=np.uint8)
            im = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE) if data.size else None
            if im is None:
                continue
            alpha = _extract_glyph_alpha(im)
            if alpha is not None:
                bank.setdefault(lab, []).append(alpha)
    return bank


def _render_cluster_with_real_base(
    cluster: str,
    glyph_bank: dict[str, list[np.ndarray]],
    font: ImageFont.FreeTypeFont,
    body_h: int,
    rng: random.Random,
) -> tuple[np.ndarray, int]:
    """Bangun mask satu gugus aksara memakai glif dasar tulisan asli + rarangkén proporsional.

    Mengembalikan `(mask, baseline_top_offset)` agar semua aksara dasar sejajar pada garis dasar.
    """
    base_ch = cluster[0]
    marks = cluster[1:]
    if base_ch not in glyph_bank or not glyph_bank[base_ch]:
        # Fallback ke font untuk karakter langka yang tidak ada di 30 kelas dasar (mis. kha/sya/angka)
        pad = body_h * 2
        tmp = Image.new("L", (pad * 3, pad * 3), 0)
        ImageDraw.Draw(tmp).text((pad, pad), cluster, font=font, fill=255)
        arr = np.array(tmp)
        pts = cv2.findNonZero(arr)
        if pts is None:
            return np.zeros((body_h, max(8, body_h // 2)), np.uint8), 0
        x, y, w, h = cv2.boundingRect(pts)
        return arr[y:y + h, x:x + w], max(0, pad - y)

    raw_g = rng.choice(glyph_bank[base_ch])
    gh, gw = raw_g.shape
    target_h = max(14, int(round(body_h * rng.uniform(0.90, 1.10))))
    target_w = max(8, int(round(gw * (target_h / max(gh, 1)) * rng.uniform(0.88, 1.12))))
    real_base = cv2.resize(raw_g, (target_w, target_h), interpolation=cv2.INTER_AREA)

    if not marks:
        return real_base, 0

    # Ekstrak mask rarangkén saja dengan mengurangi render aksara dasar dari render gugus penuh
    pad = body_h * 2
    im_b = Image.new("L", (pad * 4, pad * 3), 0)
    im_c = Image.new("L", (pad * 4, pad * 3), 0)
    ImageDraw.Draw(im_b).text((pad, pad), base_ch, font=font, fill=255)
    ImageDraw.Draw(im_c).text((pad, pad), cluster, font=font, fill=255)
    arr_b = np.array(im_b)
    arr_c = np.array(im_c)
    pts_b = cv2.findNonZero(arr_b)
    if pts_b is None:
        return real_base, 0
    bx, by, bw, bh = cv2.boundingRect(pts_b)
    marks_only = cv2.subtract(arr_c, cv2.dilate(arr_b, np.ones((3, 3), np.uint8)))
    pts_m = cv2.findNonZero(marks_only)
    if pts_m is None:
        return real_base, 0

    # Petakan koordinat rarangkén relatif terhadap kotak aksara dasar font ke kotak real_base
    mx, my, mw_m, mh_m = cv2.boundingRect(pts_m)
    sx = target_w / max(bw, 1)
    sy = target_h / max(bh, 1)
    mark_crop = marks_only[my:my + mh_m, mx:mx + mw_m]
    scaled_mw = max(4, int(round(mw_m * sx)))
    scaled_mh = max(4, int(round(mh_m * sy)))
    mark_scaled = cv2.resize(mark_crop, (scaled_mw, scaled_mh), interpolation=cv2.INTER_LINEAR)

    # Sesuaikan ketebalan rarangkén dengan ketebalan guratan tulisan asli
    dist = cv2.distanceTransform((real_base > 64).astype(np.uint8), cv2.DIST_L2, 3)
    stroke_r = float(np.median(dist[dist > 0])) if (dist > 0).any() else 1.5
    if stroke_r > 2.2:
        mark_scaled = cv2.dilate(mark_scaled, np.ones((2, 2), np.uint8))

    rel_x = int(round((mx - bx) * sx + rng.uniform(-2.0, 2.0)))
    rel_y = int(round((my - by) * sy + rng.uniform(-2.0, 2.0)))

    x_min = min(0, rel_x)
    y_min = min(0, rel_y)
    x_max = max(target_w, rel_x + scaled_mw)
    y_max = max(target_h, rel_y + scaled_mh)

    out = np.zeros((y_max - y_min, x_max - x_min), dtype=np.uint8)
    base_ox, base_oy = -x_min, -y_min
    mark_ox, mark_oy = rel_x - x_min, rel_y - y_min
    out[base_oy:base_oy + target_h, base_ox:base_ox + target_w] = np.maximum(
        out[base_oy:base_oy + target_h, base_ox:base_ox + target_w], real_base
    )
    out[mark_oy:mark_oy + scaled_mh, mark_ox:mark_ox + scaled_mw] = np.maximum(
        out[mark_oy:mark_oy + scaled_mh, mark_ox:mark_ox + scaled_mw], mark_scaled
    )
    return out, base_oy


def render_real_composed_photo(
    text: str,
    glyph_bank: dict[str, list[np.ndarray]],
    font_paths: list[str],
    rng: random.Random,
) -> np.ndarray:
    """Rangkai kata/frasa menggunakan glif tulisan tangan/kamera asli dari `glyph_bank`."""
    body_h = rng.randint(44, 68)
    font_path = _choose_font(text, font_paths, rng)
    font = _load_truetype(font_path, body_h)
    tokens = split_clusters(text)

    rendered = []
    max_above = body_h
    max_below = body_h * 2
    for tok in tokens:
        if tok == " ":
            rendered.append(("space", int(body_h * rng.uniform(0.48, 0.92)), 0))
            continue
        cmask, base_oy = _render_cluster_with_real_base(tok, glyph_bank, font, body_h, rng)
        jitter_y = rng.randint(-3, 3)
        rendered.append(("cluster", cmask, base_oy - jitter_y))
        max_above = max(max_above, base_oy - jitter_y + 6)
        max_below = max(max_below, cmask.shape[0] - (base_oy - jitter_y) + 6)

    gap_min, gap_max = int(body_h * 0.05), max(3, int(body_h * 0.22))
    total_w = sum((item[1] if item[0] == "space" else item[1].shape[1] + gap_max + 4) for item in rendered) + 16
    total_h = max_above + max_below
    canvas_mask = np.zeros((max(32, total_h), max(32, total_w)), dtype=np.uint8)

    cursor_x = 6
    baseline_y = max_above
    for kind, payload, oy in rendered:
        if kind == "space":
            cursor_x += payload
            continue
        ch_h, ch_w = payload.shape
        y0 = max(0, min(canvas_mask.shape[0] - ch_h, baseline_y - oy))
        x0 = cursor_x
        if x0 + ch_w <= canvas_mask.shape[1]:
            roi = canvas_mask[y0:y0 + ch_h, x0:x0 + ch_w]
            canvas_mask[y0:y0 + ch_h, x0:x0 + ch_w] = np.maximum(roi, payload)
        cursor_x += ch_w + rng.randint(gap_min, gap_max)

    pts = cv2.findNonZero(canvas_mask)
    if pts is not None:
        x, y, w, h = cv2.boundingRect(pts)
        canvas_mask = canvas_mask[y:y + h, x:x + w]
    return _compose_scene_from_mask(canvas_mask, rng, prefer_light=True)


def find_fonts(font_dir: str):
    paths = sorted(glob.glob(os.path.join(font_dir, "*.ttf")) + glob.glob(os.path.join(font_dir, "*.otf")))
    if not paths:
        raise FileNotFoundError(f"Tidak ada font .ttf/.otf di {font_dir}")
    return paths
