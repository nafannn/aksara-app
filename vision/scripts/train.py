"""Training & Fine-Tuning CRNN-CTC dengan log terstruktur dan optimasi kecepatan GPU/CPU.

Contoh pelatihan dasar (sintetis + dataset karakter asli):
  python scripts/train.py --epochs 30 --batch 128 --lr 2e-3 \
      --real_csv data/dataset_gabung_fix/train.csv \
      --val_real_csv data/dataset_gabung_fix/val.csv --real_repeat 2 --augment strong

Contoh fine-tuning tangkapan foto plang asli:
  python scripts/train.py --epochs 16 --batch 64 --lr 3e-4 --init models/aksara_crnn_base.keras \
      --synth_limit 6000 --real_csv data/dataset_gabung_fix/train.csv \
      --real_csv data/real/train.csv --val_real_csv data/real/val.csv \
      --real_repeat 10 --freeze_bn --augment strong --out models/aksara_crnn.keras
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import os
import random
import sys
import time

import cv2
import numpy as np
import tensorflow as tf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aksara import charset, config  # noqa: E402
from aksara.model import build_model, ctc_loss, greedy_decode  # noqa: E402
from aksara.preprocess import dataset_line_autocrop_default, preprocess  # noqa: E402


class WarmupCosineDecay(tf.keras.optimizers.schedules.LearningRateSchedule):
    def __init__(self, peak_lr: float, warmup_steps: int, total_steps: int, alpha: float = 0.03):
        super().__init__()
        self.peak_lr = float(peak_lr)
        self.warmup_steps = max(1, int(warmup_steps))
        self.cosine = tf.keras.optimizers.schedules.CosineDecay(
            self.peak_lr, max(1, int(total_steps) - self.warmup_steps), alpha=alpha
        )

    def __call__(self, step):
        step_f = tf.cast(step, tf.float32)
        warm_f = tf.cast(self.warmup_steps, tf.float32)
        warm_lr = self.peak_lr * (step_f + 1.0) / warm_f
        cos_lr = self.cosine(tf.maximum(0.0, step_f - warm_f))
        return tf.where(step_f < warm_f, warm_lr, cos_lr)


def _banner(title: str):
    print(f"\n{'=' * 78}\n  {title}\n{'=' * 78}", flush=True)


def _read_image(path: str):
    if not os.path.exists(path):
        return None
    data = np.fromfile(path, dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


def _jitter_raw_image(img: np.ndarray, rng: random.Random) -> np.ndarray:
    h, w = img.shape[:2]
    out = img.copy()
    if rng.random() < 0.70 and min(h, w) >= 24:
        tx0 = rng.randint(0, max(1, int(w * 0.05)))
        tx1 = w - rng.randint(0, max(1, int(w * 0.05)))
        ty0 = rng.randint(0, max(1, int(h * 0.06)))
        ty1 = h - rng.randint(0, max(1, int(h * 0.06)))
        if tx1 - tx0 >= 12 and ty1 - ty0 >= 12:
            out = out[ty0:ty1, tx0:tx1]
            h, w = out.shape[:2]
    if rng.random() < 0.65:
        ang = rng.uniform(-3.5, 3.5)
        scale = rng.uniform(0.92, 1.08)
        M = cv2.getRotationMatrix2D((w / 2, h / 2), ang, scale)
        out = cv2.warpAffine(out, M, (w, h), borderMode=cv2.BORDER_REPLICATE)
    if rng.random() < 0.65:
        alpha = rng.uniform(0.82, 1.20)
        beta = rng.uniform(-18.0, 18.0)
        out = np.clip(out.astype(np.float32) * alpha + beta, 0, 255).astype(np.uint8)
    if rng.random() < 0.25:
        out = cv2.GaussianBlur(out, (0, 0), rng.uniform(0.4, 1.0))
    return out


def load_synth(data_dir: str, split: str):
    p = os.path.join(data_dir, f"synth_{split}.npz")
    if not os.path.exists(p):
        return None, []
    t0 = time.time()
    d = np.load(p, allow_pickle=False)
    xs = d["x"]
    ys = [charset.normalize_aksara(str(s)) for s in d["y"]]
    print(f"  [synth/{split:5s}] {len(ys):6d} sampel ({xs.shape[2]}x{xs.shape[1]}) dimuat dalam {time.time() - t0:.1f} dtk", flush=True)
    return xs, ys


def _prep_one_task(task):
    path, lab, img_h, img_w, raw_jitter_copies, seed = task
    img = _read_image(path)
    if img is None:
        return []
    use_autocrop = dataset_line_autocrop_default()
    out = [(preprocess(img, h=img_h, w=img_w, line_autocrop=use_autocrop), lab)]
    if raw_jitter_copies > 0:
        rng = random.Random(seed)
        for _ in range(raw_jitter_copies):
            aug_im = _jitter_raw_image(img, rng)
            out.append((preprocess(aug_im, h=img_h, w=img_w, line_autocrop=use_autocrop), lab))
    return out


def load_real_csvs(csv_paths: list[str], img_h: int, img_w: int, repeats: int = 1, jitter: bool = False, seed: int = 42):
    xs, ys = [], []
    workers = max(2, min(8, (os.cpu_count() or 2) * 2))
    for csv_path in csv_paths:
        t0 = time.time()
        base = os.path.dirname(csv_path)
        rows = list(csv.DictReader(open(csv_path, encoding="utf-8")))
        # Untuk CSV besar (>=300 baris, mis. dataset_gabung_fix 1440 huruf), cukup preprocess sekali per berkas
        # lalu gandakan array di memori (augmentasi per-batch sudah mengacaknya tiap epoch -> 3x lebih cepat!).
        # Untuk CSV plang kecil (<300 baris), gunakan jitter pada citra mentah agar variasi crop lebih kaya.
        use_raw_jitter = jitter and repeats > 1 and len(rows) < 300
        raw_copies = (repeats - 1) if use_raw_jitter else 0
        mem_Tile = 1 if use_raw_jitter else max(1, repeats)

        tasks = []
        for idx, row in enumerate(rows):
            if row.get("verified", "yes").strip().lower() == "no":
                continue
            lab = charset.normalize_aksara(row.get("label", ""))
            if not lab or not charset.encode(lab):
                continue
            tasks.append((os.path.join(base, row["file"]), lab, img_h, img_w, raw_copies, seed + idx))

        sub_x, sub_y = [], []
        done = 0
        step_log = max(200, len(tasks) // 4)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for pairs in pool.map(_prep_one_task, tasks):
                done += 1
                for arr, lb in pairs:
                    sub_x.append(arr)
                    sub_y.append(lb)
                if len(tasks) >= 400 and (done % step_log == 0 or done == len(tasks)):
                    print(f"    -> memproses {csv_path}: {done}/{len(tasks)} berkas ({time.time() - t0:.1f} dtk)", flush=True)

        if sub_x:
            arr_x = np.stack(sub_x)
            if mem_Tile > 1:
                arr_x = np.concatenate([arr_x] * mem_Tile, axis=0)
                sub_y = sub_y * mem_Tile
            xs.append(arr_x)
            ys.extend(sub_y)
            print(
                f"  [real_csv   ] {csv_path}: {len(tasks)} asli -> {len(sub_y)} sampel "
                f"(repeat={repeats}, {time.time() - t0:.1f} dtk)",
                flush=True,
            )

    if not xs:
        return np.zeros((0, img_h, img_w), dtype=np.uint8), []
    return np.concatenate(xs, axis=0), ys


def pack(ys):
    enc = [charset.encode(y) for y in ys]
    L = max(max((len(e) for e in enc), default=1), 1)
    lab = np.zeros((len(enc), L), np.int32)
    for i, e in enumerate(enc):
        lab[i, :len(e)] = e
    return lab, np.array([len(e) for e in enc], np.int32)


def _rescale_width(img, factor):
    h, w = img.shape
    new_w = max(8, int(round(w * factor)))
    out = np.full((h, w), int(np.median(img)), dtype=np.uint8)
    resized = cv2.resize(img, (min(new_w, w), h), interpolation=cv2.INTER_AREA)
    out[:, :resized.shape[1]] = resized
    return out


def augment_strong(batch, rng):
    """Augmentasi cepat pada batch uint8 agar GPU tidak menganggur menunggu CPU."""
    k_morph = np.ones((2, 2), np.uint8)
    out = np.empty_like(batch)
    for i, img in enumerate(batch):
        r = rng.random()
        if r < 0.18:
            img = cv2.dilate(img, k_morph)
        elif r < 0.35:
            img = cv2.erode(img, k_morph)
        if rng.random() < 0.25:
            img = cv2.GaussianBlur(img, (3, 3), 0)
        if rng.random() < 0.25:
            img = _rescale_width(img, float(rng.uniform(0.85, 1.15)))
        out[i] = img
    return out


def prep(xb):
    return (xb.astype(np.float32) * (1.0 / 255.0))[..., None]


def make_batch(xtr, idx, rng, np_rng, strong):
    xb = xtr[idx]
    if strong:
        xb = augment_strong(xb, rng)
    xb = prep(xb)
    bs = len(idx)
    gain = np_rng.uniform(0.80, 1.20, (bs, 1, 1, 1)).astype(np.float32)
    bias = np_rng.uniform(-0.08, 0.08, (bs, 1, 1, 1)).astype(np.float32)
    xb = xb * gain + bias
    if strong and rng.random() < 0.35:
        sigma = float(rng.uniform(0.01, 0.045))
        xb = xb + np_rng.normal(0.0, sigma, xb.shape).astype(np.float32)
    return np.clip(xb, 0.0, 1.0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=28)
    ap.add_argument("--batch", type=int, default=128)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--data", default="data")
    ap.add_argument("--out", default="models/aksara_crnn.keras")
    ap.add_argument("--init", default=None, help="model .keras awal untuk fine-tune")
    ap.add_argument("--real_csv", action="append", default=[],
                    help="CSV (file,label,...) data asli untuk dicampur ke training (boleh berulang)")
    ap.add_argument("--val_real_csv", action="append", default=[],
                    help="CSV data asli untuk validasi pemilihan checkpoint (boleh berulang)")
    ap.add_argument("--real_repeat", type=int, default=2, help="oversampling data asli")
    ap.add_argument("--synth_limit", type=int, default=0, help="batasi sampel sintetis saat fine-tune cepat")
    ap.add_argument("--freeze_bn", action="store_true",
                    help="bekukan statistik BatchNormalization saat fine-tune pada data asli kecil")
    ap.add_argument("--max_len", type=int, default=44)
    ap.add_argument("--limit", type=int, default=0, help="batasi total sampel train (debug)")
    ap.add_argument("--augment", choices=["basic", "strong"], default="strong")
    ap.add_argument("--sample_every", type=int, default=5, help="tampilkan contoh prediksi validasi tiap N epoch")
    ap.add_argument("--time_budget_min", type=float, default=0)
    a = ap.parse_args()

    tf.random.set_seed(config.SEED)
    np.random.seed(config.SEED)
    gpus = tf.config.list_physical_devices("GPU")
    device_str = f"GPU ({len(gpus)}x: {gpus[0].name})" if gpus else f"CPU ({os.cpu_count()} core)"

    _banner(f"AKSARA CRNN-CTC TRAINING  |  Mode: {'FINE-TUNE' if a.init else 'BASE RETRAIN'}  |  Device: {device_str}")

    model = tf.keras.models.load_model(a.init, compile=False) if a.init else build_model()
    if a.freeze_bn:
        frozen_cnt = 0
        for layer in model.layers:
            if isinstance(layer, tf.keras.layers.BatchNormalization):
                layer.trainable = False
                frozen_cnt += 1
        print(f"  [model      ] Memuat init='{a.init}' ({frozen_cnt} BatchNorm layer dibekukan)", flush=True)
    else:
        print(f"  [model      ] {'Memuat ' + a.init if a.init else 'Membangun arsitektur baru'} ({model.count_params():,d} parameter)", flush=True)

    _, mh, mw, _ = model.input_shape
    img_h, img_w = int(mh), int(mw)

    print("\n[1/3] Memuat dataset latih & validasi...", flush=True)
    xtr_list, ytr = [], []
    xs_syn, ys_syn = load_synth(a.data, "train")
    if xs_syn is not None and len(ys_syn):
        if xs_syn.shape[1:3] != (img_h, img_w):
            xs_syn = np.stack([cv2.resize(im, (img_w, img_h), interpolation=cv2.INTER_AREA) for im in xs_syn])
        if a.synth_limit and len(ys_syn) > a.synth_limit:
            rng_sub = np.random.default_rng(config.SEED)
            sel = rng_sub.choice(len(ys_syn), size=a.synth_limit, replace=False)
            xs_syn = xs_syn[sel]
            ys_syn = [ys_syn[i] for i in sel]
            print(f"  [synth_limit] Diambil acak {len(ys_syn):,d} sampel sintetis untuk replay", flush=True)
        xtr_list.append(xs_syn)
        ytr.extend(ys_syn)

    if a.real_csv:
        xr, yr = load_real_csvs(a.real_csv, img_h, img_w, repeats=a.real_repeat, jitter=(a.real_repeat > 1), seed=config.SEED)
        if len(yr):
            xtr_list.append(xr)
            ytr.extend(yr)

    if not xtr_list:
        raise RuntimeError("Tidak ada data latih: siapkan synth_train.npz atau berikan --real_csv")

    xtr = np.concatenate(xtr_list, axis=0)
    keep = [i for i, y in enumerate(ytr) if 0 < len(charset.encode(y)) <= a.max_len]
    xtr = xtr[keep]
    ytr = [ytr[i] for i in keep]
    if a.limit:
        xtr, ytr = xtr[:a.limit], ytr[:a.limit]

    xva, yva = load_synth(a.data, "val")
    if xva is not None and len(yva) and xva.shape[1:3] != (img_h, img_w):
        xva = np.stack([cv2.resize(im, (img_w, img_h), interpolation=cv2.INTER_AREA) for im in xva])

    xva_real, yva_real = (
        load_real_csvs(a.val_real_csv, img_h, img_w, repeats=1, jitter=False)
        if a.val_real_csv else (None, [])
    )

    steps = int(np.ceil(len(xtr) / a.batch))
    total_steps = steps * a.epochs
    warmup_steps = min(max(steps, 15), max(15, int(total_steps * 0.08)))
    sched = WarmupCosineDecay(a.lr, warmup_steps=warmup_steps, total_steps=total_steps, alpha=0.03)
    opt = tf.keras.optimizers.Adam(sched)
    lab_tr, len_tr = pack(ytr)

    print(
        f"\n[2/3] Ringkasan Konfigurasi:\n"
        f"  • Input kanvas   : {img_h}x{img_w} px (kelas CTC = {charset.NUM_CLASSES})\n"
        f"  • Total train    : {len(xtr):,d} sampel ({steps} batch/epoch @ batch_size={a.batch})\n"
        f"  • Validasi       : synth={len(yva):,d} sampel | real={len(yva_real):,d} sampel\n"
        f"  • Jadwal LR      : puncak={a.lr:g}, warmup={warmup_steps} step, total={total_steps} step, augment={a.augment}\n"
        f"  • Target simpan  : {a.out}",
        flush=True,
    )

    @tf.function(
        input_signature=[
            tf.TensorSpec([None, img_h, img_w, 1], tf.float32),
            tf.TensorSpec([None, None], tf.int32),
            tf.TensorSpec([None], tf.int32),
        ]
    )
    def train_step(x, lab, ln):
        with tf.GradientTape() as tape:
            logits = model(x, training=True)
            loss = tf.reduce_mean(ctc_loss(lab, ln, logits))
        grads = tape.gradient(loss, model.trainable_variables)
        grads, _ = tf.clip_by_global_norm(grads, 5.0)
        opt.apply_gradients(zip(grads, model.trainable_variables))
        return loss

    def evaluate_set(x, y, bs=128):
        if x is None or not len(y):
            return None, None, []
        hyp = []
        for i in range(0, len(x), bs):
            hyp += [t for t, _ in greedy_decode(model(prep(x[i:i + bs]), training=False).numpy())]
        return charset.cer(y, hyp), charset.word_accuracy(y, hyp), hyp

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    print(f"\n[3/3] Memulai pelatihan ({a.epochs} epoch)...", flush=True)
    print(f"{'Ep':>5s} | {'LR':>8s} | {'Loss':>7s} | {'Syn CER':>8s} {'Syn Acc':>8s} | {'Real CER':>8s} {'Real Acc':>8s} | {'Waktu':>7s} | Status", flush=True)
    print("-" * 92, flush=True)

    best, best_ep, t0 = 9.9, 0, time.time()
    aug_rng = random.Random(config.SEED)
    np_rng = np.random.default_rng(config.SEED)

    for ep in range(1, a.epochs + 1):
        ep_t0 = time.time()
        idx = np_rng.permutation(len(xtr))
        losses = []
        log_interval = max(1, steps // 3) if not gpus else 0  # Di CPU cetak progres tengah-epoch agar tidak tampak diam
        for s in range(steps):
            b = idx[s * a.batch:(s + 1) * a.batch]
            xb = make_batch(xtr, b, aug_rng, np_rng, a.augment == "strong")
            losses.append(float(train_step(xb, lab_tr[b], len_tr[b])))
            if log_interval and (s + 1) % log_interval == 0 and (s + 1) < steps:
                print(f"      ... epoch {ep}/{a.epochs} step {s + 1}/{steps} (loss sementara={np.mean(losses):.3f})", flush=True)

        vc_syn, vw_syn, hyp_syn = evaluate_set(xva, yva)
        vc_real, vw_real, hyp_real = evaluate_set(xva_real, yva_real)
        if vc_syn is not None and vc_real is not None:
            w_real = 0.75 if a.init else 0.40
            score = w_real * vc_real + (1.0 - w_real) * vc_syn
        elif vc_real is not None:
            score = vc_real
        else:
            score = vc_syn if vc_syn is not None else float(np.mean(losses))

        cur_lr = float(sched(opt.iterations).numpy())
        is_best = score < best
        if is_best:
            best = score
            best_ep = ep
            model.save(a.out)

        syn_c_str = f"{vc_syn:8.4f}" if vc_syn is not None else "       -"
        syn_a_str = f"{vw_syn:8.4f}" if vw_syn is not None else "       -"
        rea_c_str = f"{vc_real:8.4f}" if vc_real is not None else "       -"
        rea_a_str = f"{vw_real:8.4f}" if vw_real is not None else "       -"
        ep_sec = time.time() - ep_t0
        badge = "★ BEST (saved)" if is_best else ""
        print(
            f"{ep:2d}/{a.epochs:<2d} | {cur_lr:8.5f} | {np.mean(losses):7.3f} | "
            f"{syn_c_str} {syn_a_str} | {rea_c_str} {rea_a_str} | {ep_sec:5.1f}s | {badge}",
            flush=True,
        )

        # Cetak 2 contoh pembacaan validasi secara berkala supaya progres belajarnya terlihat nyata
        if a.sample_every and (ep == 1 or ep % a.sample_every == 0 or ep == a.epochs):
            sample_y = yva_real if (a.init and yva_real) else (yva if yva else yva_real)
            sample_h = hyp_real if (a.init and hyp_real) else (hyp_syn if hyp_syn else hyp_real)
            for k in range(min(2, len(sample_y))):
                mark = "✓" if sample_y[k] == sample_h[k] else "·"
                print(f"      {mark} contoh val[{k}]: target='{sample_y[k]}'  ->  prediksi='{sample_h[k]}'", flush=True)

        if a.time_budget_min and (time.time() - t0) / 60 > a.time_budget_min:
            print("  [info] Batas waktu tercapai, menghentikan pelatihan.", flush=True)
            break

    total_min = (time.time() - t0) / 60
    _banner(f"SELESAI dalam {total_min:.1f} menit  |  Skor Val Terbaik: {best:.4f} (Epoch {best_ep})  ->  {a.out}")


if __name__ == "__main__":
    main()
