"""Evaluasi teknis (A5). Dua mode:
  python scripts/evaluate.py --synth test                       # test set sintetis
  python scripts/evaluate.py --real_csv data/real/test.csv      # foto asli (file,label,sign_id[,kondisi])
"""
import argparse
import collections
import csv
import json
import os
import sys

import cv2
import numpy as np
import tensorflow as tf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aksara import charset  # noqa: E402
from aksara.model import greedy_decode_details  # noqa: E402
from aksara.preprocess import dataset_line_autocrop_default, preprocess  # noqa: E402


def read_image(path):
    """cv2.imread gagal pada nama berkas non-ASCII di Windows (mis. paréntah.png)."""
    if not os.path.exists(path):
        return None
    data = np.fromfile(path, dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


ap = argparse.ArgumentParser()
ap.add_argument("--model", default="models/aksara_crnn.keras")
ap.add_argument("--synth", default=None)
ap.add_argument("--real_csv", default=None)
ap.add_argument("--data", default="data")
ap.add_argument("--json_out", default=None)
ap.add_argument(
    "--line-autocrop",
    dest="line_autocrop",
    action=argparse.BooleanOptionalAction,
    default=None,
    help="jalankan select_text_line() pada foto asli (default: mengikuti AKSARA_DATASET_LINE_AUTOCROP=1)",
)
a = ap.parse_args()

model = tf.keras.models.load_model(a.model, compile=False)
_, mh, mw, _ = model.input_shape
img_h, img_w = int(mh), int(mw)

if a.synth:
    d = np.load(os.path.join(a.data, f"synth_{a.synth}.npz"))
    X = d["x"]
    if X.shape[1:3] != (img_h, img_w):
        X = np.stack([cv2.resize(im, (img_w, img_h), interpolation=cv2.INTER_AREA) for im in X])
    Y = [charset.normalize_aksara(str(s)) for s in d["y"]]
    K = [""] * len(Y)
else:
    use_autocrop = dataset_line_autocrop_default() if a.line_autocrop is None else a.line_autocrop
    base = os.path.dirname(a.real_csv)
    X, Y, K = [], [], []
    for r in csv.DictReader(open(a.real_csv, encoding="utf-8")):
        im = read_image(os.path.join(base, r["file"]))
        if im is not None:
            X.append(preprocess(im, h=img_h, w=img_w, line_autocrop=use_autocrop))
            Y.append(charset.normalize_aksara(r["label"]))
            K.append(r.get("kondisi", ""))
    X = np.stack(X)

hyp, conf, min_conf = [], [], []
for i in range(0, len(X), 128):
    out = greedy_decode_details(model((X[i:i + 128].astype(np.float32) / 255.0)[..., None], training=False).numpy())
    hyp += [d["text"] for d in out]
    conf += [d["confidence"] for d in out]
    min_conf += [d["min_char_confidence"] for d in out]

ok = [h == y for h, y in zip(hyp, Y)]
res = {
    "n": len(Y),
    "CER": round(charset.cer(Y, hyp), 4),
    "word_acc": round(float(np.mean(ok)), 4),
    "conf_benar": round(float(np.mean([c for c, o in zip(conf, ok) if o])) if any(ok) else 0, 4),
    "conf_salah": round(float(np.mean([c for c, o in zip(conf, ok) if not o])) if not all(ok) else 0, 4),
    "min_conf_benar": round(float(np.mean([c for c, o in zip(min_conf, ok) if o])) if any(ok) else 0, 4),
    "min_conf_salah": round(float(np.mean([c for c, o in zip(min_conf, ok) if not o])) if not all(ok) else 0, 4),
}
print(json.dumps(res, indent=2))

# Tabel kalibrasi ambang peringatan "kurang yakin" (MIN_CONFIDENCE di frontend):
# berapa bacaan salah yang tertangkap vs bacaan benar yang ikut ditandai.
n_bad, n_ok = sum(not o for o in ok), sum(ok)
if n_bad and n_ok:
    print("ambang  | confidence (salah tertangkap / benar ditandai) | min_char_confidence")
    for th in (0.5, 0.6, 0.7, 0.8, 0.9, 0.95):
        row = []
        for scores in (conf, min_conf):
            caught = sum(s < th for s, o in zip(scores, ok) if not o)
            flagged = sum(s < th for s, o in zip(scores, ok) if o)
            row.append(f"{caught:4d}/{n_bad} salah, {flagged:4d}/{n_ok} benar")
        print(f"  {th:.2f}  | {row[0]:>36s} | {row[1]}")

sub = collections.Counter()
for y, h in zip(Y, hyp):
    if len(y) == len(h):
        for cy, ch in zip(y, h):
            if cy != ch:
                sub[(cy, ch)] += 1
print("substitusi terbanyak (ref -> hyp):", [(f"U+{ord(k[0]):04X}->U+{ord(k[1]):04X}", v) for k, v in sub.most_common(8)])

if any(K):
    for k in sorted(set(K)):
        idx = [i for i, kk in enumerate(K) if kk == k]
        print(f"kondisi={k:15s} n={len(idx):3d} CER={charset.cer([Y[i] for i in idx], [hyp[i] for i in idx]):.4f}")
if a.json_out:
    json.dump(res, open(a.json_out, "w"), indent=2)
