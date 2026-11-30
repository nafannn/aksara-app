"""Bandingkan beberapa model pada test sintetis dan/atau crop foto asli (mendukung beda resolusi input).

    python scripts/compare_models.py \
        --model models/old_crnn.keras --model models/aksara_crnn.keras \
        --real_csv data/real/labels.csv --synth test
"""
import argparse
import csv
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aksara import charset  # noqa: E402
from aksara.model import greedy_decode  # noqa: E402
from aksara.preprocess import dataset_line_autocrop_default, preprocess  # noqa: E402


def read_image(path):
    if not os.path.exists(path):
        return None
    data = np.fromfile(path, dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


def load_real_raw(csv_path):
    base = os.path.dirname(csv_path)
    ims, ys = [], []
    for row in csv.DictReader(open(csv_path, encoding="utf-8")):
        img = read_image(os.path.join(base, row["file"]))
        if img is None:
            print("lewat (gambar tidak ada):", row["file"])
            continue
        ims.append(img)
        ys.append(charset.normalize_aksara(row["label"]))
    return ims, ys


def predict(model, X, batch=64):
    texts, confs = [], []
    for i in range(0, len(X), batch):
        chunk = (X[i:i + batch].astype(np.float32) / 255.0)[..., None]
        out = greedy_decode(model(chunk, training=False).numpy())
        texts += [t for t, _ in out]
        confs += [c for _, c in out]
    return texts, confs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", action="append", required=True)
    ap.add_argument("--synth", default=None, help="split sintetis: val atau test")
    ap.add_argument("--data", default="data")
    ap.add_argument("--real_csv", action="append", default=[])
    ap.add_argument(
        "--line-autocrop",
        dest="line_autocrop",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="jalankan select_text_line() pada foto asli (default: mengikuti AKSARA_DATASET_LINE_AUTOCROP=1)",
    )
    args = ap.parse_args()

    use_autocrop = dataset_line_autocrop_default() if args.line_autocrop is None else args.line_autocrop

    import tensorflow as tf

    synth_data = None
    if args.synth:
        d = np.load(os.path.join(args.data, f"synth_{args.synth}.npz"))
        synth_data = (f"sintetis-{args.synth}", d["x"], [charset.normalize_aksara(str(s)) for s in d["y"]])

    real_sets = []
    for rcsv in args.real_csv:
        ims, yr = load_real_raw(rcsv)
        if ims:
            parent = os.path.basename(os.path.dirname(os.path.abspath(rcsv)))
            stem = os.path.splitext(os.path.basename(rcsv))[0]
            real_sets.append((rcsv, f"{parent}/{stem}", ims, yr))

    if not synth_data and not real_sets:
        print("tidak ada dataset; pakai --synth atau --real_csv")
        return 1

    print(f"{'model':28s} {'dataset':20s} {'n':>4s} {'CER':>7s} {'exact':>7s}")
    prep_cache: dict[tuple[str, int, int], np.ndarray] = {}
    for path in args.model:
        model = tf.keras.models.load_model(path, compile=False)
        _, mh, mw, _ = model.input_shape
        img_h, img_w = int(mh), int(mw)

        if synth_data:
            name, X0, Y0 = synth_data
            X = X0 if X0.shape[1:3] == (img_h, img_w) else np.stack(
                [cv2.resize(im, (img_w, img_h), interpolation=cv2.INTER_AREA) for im in X0]
            )
            hyp, _ = predict(model, X)
            print(f"{os.path.basename(path):28s} {name:20s} {len(Y0):4d} {charset.cer(Y0, hyp):7.4f} {charset.word_accuracy(Y0, hyp):7.4f}")

        for rcsv, name, ims, Y in real_sets:
            key = (rcsv, img_h, img_w)
            if key not in prep_cache:
                prep_cache[key] = np.stack(
                    [preprocess(im, h=img_h, w=img_w, line_autocrop=use_autocrop) for im in ims]
                )
            hyp, _ = predict(model, prep_cache[key])
            print(f"{os.path.basename(path):28s} {name:20s} {len(Y):4d} {charset.cer(Y, hyp):7.4f} {charset.word_accuracy(Y, hyp):7.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
