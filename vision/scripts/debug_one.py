"""Diagnosa satu gambar: apa yang dilihat model dan setiap tahap preprocessing.

    python scripts/debug_one.py path/ke/foto.jpg --out data/debug
    python scripts/debug_one.py path/ke/plang.jpg --line-autocrop --out data/debug
    python scripts/debug_one.py path/ke/crop.png --compare-autocrop --out data/debug

Menyimpan hasil tiap tahap preprocessing (input crop, grayscale + normalisasi polaritas,
select_text_line bila aktif, deskew, crop_to_text, kanvas akhir 48x256 beserta perbesaran
4x dan lembar ringkasan visual) serta mencetak teks + confidence bila model dijalankan.
"""
import argparse
import os
from pathlib import Path
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aksara import charset, config  # noqa: E402
from aksara.preprocess import preprocess  # noqa: E402


def _write_png(path: str | Path, image: np.ndarray) -> str:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", image)
    if not ok:
        raise RuntimeError(f"Gagal menyimpan PNG: {target}")
    target.write_bytes(buf.tobytes())
    return str(target)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image")
    ap.add_argument("--model", default="models/aksara_crnn.keras")
    ap.add_argument("--out", default="data/debug")
    ap.add_argument(
        "--line-autocrop",
        dest="line_autocrop",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="jalankan select_text_line() (default: mengikuti AKSARA_LINE_AUTOCROP=0 / crop manual)",
    )
    ap.add_argument(
        "--compare-autocrop",
        action="store_true",
        help="proses gambar dengan line_autocrop=False dan line_autocrop=True sekaligus untuk perbandingan",
    )
    ap.add_argument(
        "--no-model",
        action="store_true",
        help="hanya jalankan dan simpan tahapan preprocessing tanpa memuat model TensorFlow",
    )
    args = ap.parse_args()

    data = np.fromfile(args.image, dtype=np.uint8) if os.path.exists(args.image) else np.array([], np.uint8)
    raw = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    if raw is None:
        print(f"tidak bisa membaca gambar: {args.image}")
        return 1

    model = None
    greedy_decode = None
    if not args.no_model:
        import tensorflow as tf
        from aksara.model import greedy_decode as _greedy_decode

        greedy_decode = _greedy_decode
        model = tf.keras.models.load_model(args.model, compile=False)
        _, mh, mw, _ = model.input_shape
        img_h, img_w = int(mh), int(mw)
    else:
        img_h, img_w = config.IMG_H, config.IMG_W

    os.makedirs(args.out, exist_ok=True)
    base = os.path.splitext(os.path.basename(args.image))[0]

    modes = [False, True] if args.compare_autocrop else [args.line_autocrop]
    for mode in modes:
        suffix = ""
        if args.compare_autocrop:
            suffix = "-autocrop-on" if mode else "-autocrop-off"
        prefix = f"{base}{suffix}"
        prepared, debug_info = preprocess(
            raw,
            h=img_h,
            w=img_w,
            line_autocrop=mode,
            return_debug=True,
            debug_dir=args.out,
            debug_prefix=prefix,
        )
        raw_path = _write_png(os.path.join(args.out, f"{prefix}-asli.png"), raw)
        pre_path = _write_png(
            os.path.join(args.out, f"{prefix}-masuk-model.png"),
            cv2.resize(prepared, (img_w * 4, img_h * 4), interpolation=cv2.INTER_NEAREST),
        )

        print(f"=== mode line_autocrop={debug_info['line_autocrop']} ===")
        print(f"gambar asli      : {raw.shape[1]}x{raw.shape[0]}")
        print(f"latar gelap?     : {debug_info['was_dark_background']}")
        print(f"sudut deskew     : {debug_info['skew_angle']:+.1f} deg")
        print(f"masuk model      : {prepared.shape[1]}x{prepared.shape[0]} (grayscale, dtype={prepared.dtype})")
        if model is not None and greedy_decode is not None:
            x = prepared.astype(np.float32)[None, ..., None] / 255.0
            text, conf = greedy_decode(model(x, training=False).numpy())[0]
            print(f"aksara terbaca   : {text!r}")
            print(f"confidence       : {conf:.3f}")
            print(f"jumlah karakter  : {len(text)}")
            print(f"hanya aksara?    : {charset.is_sundanese(text)}")
        print(f"ringkasan tahap  : {debug_info['saved_files'].get('summary_panel', '')}")
        print(f"citra asli       : {raw_path}")
        print(f"masuk model (4x) : {pre_path}")

    print("\nPeriksa berkas '*-00_summary_panel.png' dan '*-masuk-model.png': pastikan")
    print("aksara dasar maupun rarangken atas/bawah tidak terpotong di tepi kanvas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
