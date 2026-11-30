"""Buat dataset sintetis (+ komposisi barisan kata dari glif asli bila tersedia) -> data/synth_{split}.npz."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import os
import random
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aksara import config, synth  # noqa: E402
from aksara.preprocess import dataset_line_autocrop_default, preprocess  # noqa: E402


def _generate_chunk(args):
    count, base_seed, fonts, seeds, char_csv, real_compose_prob, want_raw = args
    rng = random.Random(base_seed)
    use_autocrop = dataset_line_autocrop_default()
    glyph_bank = synth.load_real_glyph_bank(char_csv) if (char_csv and real_compose_prob > 0) else {}
    xs, ys, raws = [], [], []
    for i in range(count):
        clean, vis = synth.random_text_pair(rng, seeds)
        if glyph_bank and rng.random() < real_compose_prob:
            raw = synth.render_real_composed_photo(clean, glyph_bank, fonts, rng)
        else:
            raw = synth.render_photo(clean, fonts, rng, vis_text=vis)
        xs.append(preprocess(raw, line_autocrop=use_autocrop))
        ys.append(clean)
        if want_raw and i < 24:
            raws.append(raw)
    return xs, ys, raws


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n_train", type=int, default=16000)
    ap.add_argument("--n_val", type=int, default=1200)
    ap.add_argument("--n_test", type=int, default=1000)
    ap.add_argument("--font_dir", default=config.FONT_DIR)
    ap.add_argument("--char_dir", default="data/dataset_gabung_fix",
                    help="folder dataset karakter asli (pakai train.csv/val.csv untuk komposisi kata)")
    ap.add_argument("--real_compose_prob", type=float, default=0.32,
                    help="proporsi sampel train/val yang dirangkai dari glif tulisan asli")
    ap.add_argument("--out", default="data")
    ap.add_argument("--workers", type=int, default=max(1, min(6, (os.cpu_count() or 2) - 1)))
    ap.add_argument("--preview", action="store_true")
    a = ap.parse_args()

    fonts = synth.find_fonts(a.font_dir)
    seeds_path = os.path.join(a.out, "words_seed.txt")
    if not os.path.exists(seeds_path):
        seeds_path = os.path.join("data", "words_seed.txt")
    seeds = synth.load_seed_words(seeds_path)
    os.makedirs(a.out, exist_ok=True)
    print(f"fonts={len(fonts)} seeds={len(seeds)} workers={a.workers} canvas={config.IMG_H}x{config.IMG_W}", flush=True)

    for split, n, split_seed in [("train", a.n_train, 1), ("val", a.n_val, 2), ("test", a.n_test, 3)]:
        # Hanya train dan val yang merangkai dari split masing-masing; test sintetis tetap murni font
        char_csv = os.path.join(a.char_dir, f"{split}.csv") if split in ("train", "val") else ""
        if not os.path.exists(char_csv):
            char_csv = ""
        prob = a.real_compose_prob if char_csv else 0.0

        if a.workers <= 1 or n < 100:
            xs, ys, raws = _generate_chunk((
                n, config.SEED * 100 + split_seed, fonts, seeds, char_csv, prob, a.preview and split == "train"
            ))
        else:
            chunks = []
            per = int(np.ceil(n / a.workers))
            for w_idx in range(a.workers):
                cnt = min(per, max(0, n - w_idx * per))
                if cnt > 0:
                    chunks.append((
                        cnt,
                        config.SEED * 1000 + split_seed * 100 + w_idx,
                        fonts,
                        seeds,
                        char_csv,
                        prob,
                        a.preview and split == "train" and w_idx == 0,
                    ))
            xs, ys, raws = [], [], []
            with ProcessPoolExecutor(max_workers=a.workers) as pool:
                for c_xs, c_ys, c_raws in pool.map(_generate_chunk, chunks):
                    xs.extend(c_xs)
                    ys.extend(c_ys)
                    raws.extend(c_raws)

        np.savez_compressed(os.path.join(a.out, f"synth_{split}.npz"), x=np.stack(xs), y=np.array(ys))
        print(f"{split:5s} {len(xs)} (char_csv={bool(char_csv)})", flush=True)
        if a.preview and split == "train" and raws:
            rows = []
            for raw, x in zip(raws[:16], xs[:16]):
                r = cv2.resize(raw, (480, 96))
                p = cv2.cvtColor(cv2.resize(x, (480, 96), interpolation=cv2.INTER_NEAREST), cv2.COLOR_GRAY2RGB)
                rows.append(np.hstack([r, p]))
            cv2.imwrite(os.path.join(a.out, "preview.png"), np.vstack(rows))


if __name__ == "__main__":
    main()
