"""Konfigurasi bersama modul vision.

Resolusi default 48x256 dipilih agar tinggi aksara memiliki tiga zona vertikal yang
jelas (rarangkén atas, badan aksara ngalagena/swara, dan rarangkén bawah/pamaéh) serta
64 langkah waktu CTC (W/4) untuk plang jalan panjang, namun tetap ringan di CPU.

Bisa ditimpa lewat variabel lingkungan untuk eksperimen:
    AKSARA_IMG_H=64 AKSARA_IMG_W=320 python scripts/train.py --out models/exp_64x320.keras
"""
import os

IMG_H = int(os.environ.get("AKSARA_IMG_H", "48"))
IMG_W = int(os.environ.get("AKSARA_IMG_W", "256"))
SEED = 42
FONT_DIR = "fonts"
