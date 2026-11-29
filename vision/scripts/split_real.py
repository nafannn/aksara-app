"""Pisahkan foto asli per PLANG (`sign_id`) secara berstrata menurut `gaya` agar bebas kebocoran data.

Masukan : data/real/labels.csv  dengan kolom  file,label,sign_id[,gaya,kondisi,...]
Keluaran: data/real/{train,val,test}.csv  (`sign_id` yang sama selalu masuk split yang sama)
"""
import collections
import csv
import os
import random
import sys


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else "data/real/labels.csv"
    rows = [r for r in csv.DictReader(open(path, encoding="utf-8")) if r.get("file") and r.get("label")]
    if not rows:
        print("CSV kosong:", path)
        return 1

    # Kelompokkan sign_id berdasarkan gaya utamanya supaya proporsi plang seimbang di tiap split
    sign_gaya: dict[str, str] = {}
    for r in rows:
        sid = r["sign_id"]
        if sid not in sign_gaya or r.get("gaya") == "plang":
            sign_gaya[sid] = r.get("gaya", "-")

    by_gaya: dict[str, list[str]] = collections.defaultdict(list)
    for sid, gaya in sorted(sign_gaya.items()):
        by_gaya[gaya].append(sid)

    rng = random.Random(7)
    where: dict[str, str] = {}
    for gaya, signs in sorted(by_gaya.items()):
        rng.shuffle(signs)
        n = len(signs)
        if n == 1:
            where[signs[0]] = "train"
        elif n == 2:
            where[signs[0]], where[signs[1]] = "train", "test"
        else:
            n_test = max(1, int(round(n * 0.20)))
            n_val = max(1, int(round(n * 0.15)))
            n_train = max(1, n - n_val - n_test)
            for idx, s in enumerate(signs):
                where[s] = "train" if idx < n_train else ("val" if idx < n_train + n_val else "test")

    out_dir = os.path.dirname(path)
    for split in ("train", "val", "test"):
        sub = [r for r in rows if where[r["sign_id"]] == split]
        out_p = os.path.join(out_dir, f"{split}.csv")
        with open(out_p, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(sub)
        g_cnt = dict(collections.Counter(r.get("gaya", "-") for r in sub))
        print(f"{split:5s}: {len(sub):2d} foto, {len({r['sign_id'] for r in sub}):2d} plang | gaya={g_cnt}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
