"""Siapkan split train/val/test berstrata dari folder karakter (mis. dataset_gabung_fix).

Contoh:
    python scripts/prepare_char_dataset.py --dir data/dataset_gabung_fix

Struktur masukan: `<dir>/<nama_latin>/*.jpg` untuk 30 kelas aksara dasar
(`a`, `ae`, `ba`, ..., `za`). Nama kelas dipetakan kanonis ke blok Unicode
`SUNDANESE LETTER <NAMA>` (`U+1B83`..`U+1BA0`), lalu dibagi 80/10/10 per kelas
dan per sub-gaya (`IMG_*` kamera vs tulisan pena) secara deterministik.
"""
import argparse
import collections
import csv
import os
import random
import unicodedata


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", default="data/dataset_gabung_fix")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    splits: dict[str, list[dict[str, str]]] = {"train": [], "val": [], "test": []}

    for cls in sorted(os.listdir(args.dir)):
        cdir = os.path.join(args.dir, cls)
        if not os.path.isdir(cdir):
            continue
        ch = unicodedata.lookup(f"SUNDANESE LETTER {cls.upper()}")
        files = sorted(f for f in os.listdir(cdir) if f.lower().endswith((".jpg", ".jpeg", ".png")))
        cam = [f for f in files if f.startswith("IMG_")]
        pen = [f for f in files if not f.startswith("IMG_")]
        rng.shuffle(cam)
        rng.shuffle(pen)
        for subset, g_tag in ((cam, "kamera"), (pen, "tangan")):
            n = len(subset)
            c1, c2 = int(round(n * 0.8)), int(round(n * 0.9))
            for idx, fn in enumerate(subset):
                sp = "train" if idx < c1 else ("val" if idx < c2 else "test")
                splits[sp].append({
                    "file": f"{cls}/{fn}",
                    "label": ch,
                    "latin": cls,
                    "sign_id": f"gf-{cls}-{g_tag[0]}{idx:02d}",
                    "gaya": g_tag,
                    "kondisi": "asli",
                })

    for sp, rows in splits.items():
        csv_p = os.path.join(args.dir, f"{sp}.csv")
        with open(csv_p, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["file", "label", "latin", "sign_id", "gaya", "kondisi"])
            w.writeheader()
            w.writerows(rows)
        styles = dict(collections.Counter(r["gaya"] for r in rows))
        print(f"{sp:5s}: {len(rows):4d} gambar | {len({r['label'] for r in rows})} kelas | {styles} -> {csv_p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
