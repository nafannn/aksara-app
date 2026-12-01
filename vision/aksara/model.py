"""CRNN + CTC (A3): Residual CNN -> 2x BiLSTM -> logits per frame (blank = indeks 0).

Pada resolusi default 48x256:
- 4 tahap pooling vertikal (48 -> 24 -> 12 -> 6 -> 3) mempertahankan 3 zona vertikal
  khas Aksara Sunda: rarangkén atas, badan aksara, dan rarangkén bawah / pamaéh.
- 2 tahap pooling horizontal (256 -> 128 -> 64) menghasilkan T = 64 langkah waktu CTC.
"""
import numpy as np
import tensorflow as tf
from tensorflow import keras
from tensorflow.keras import layers

from .charset import NUM_CLASSES, decode_ids
from .config import IMG_H, IMG_W


def conv_block(x, ch):
    x = layers.Conv2D(ch, 3, padding="same", use_bias=False)(x)
    x = layers.BatchNormalization()(x)
    return layers.ReLU()(x)


def res_block(x, ch):
    shortcut = x
    if x.shape[-1] != ch:
        shortcut = layers.Conv2D(ch, 1, padding="same", use_bias=False)(shortcut)
        shortcut = layers.BatchNormalization()(shortcut)
    y = conv_block(x, ch)
    y = layers.Conv2D(ch, 3, padding="same", use_bias=False)(y)
    y = layers.BatchNormalization()(y)
    y = layers.Add()([shortcut, y])
    return layers.ReLU()(y)


def build_model(width_mult: float = 1.0, img_h: int = IMG_H, img_w: int = IMG_W) -> keras.Model:
    c = lambda n: max(8, int(n * width_mult))
    inp = keras.Input((img_h, img_w, 1))
    x = conv_block(inp, c(24))
    x = layers.MaxPool2D(2)(x)                                             # H/2, W/2
    x = conv_block(x, c(48))
    x = layers.MaxPool2D(2)(x)                                             # H/4, W/4
    x = res_block(x, c(96))
    x = layers.MaxPool2D((2, 1))(x)                                        # H/8, W/4
    x = res_block(x, c(128))
    x = layers.MaxPool2D((2, 1))(x)                                        # H/16, W/4

    t, h, ch = x.shape[2], x.shape[1], x.shape[3]
    x = layers.Permute((2, 1, 3))(x)                                       # (T, H', C)
    x = layers.Reshape((t, h * ch))(x)
    x = layers.Dense(192, activation="relu")(x)
    x = layers.Dropout(0.20)(x)
    # Keep `dropout` outside `LSTM(...)` so cuDNN (GPU) and oneDNN (CPU) fused kernels remain active.
    x = layers.Bidirectional(layers.LSTM(128, return_sequences=True))(x)
    x = layers.Dropout(0.15)(x)
    x = layers.Bidirectional(layers.LSTM(96, return_sequences=True))(x)
    x = layers.Dropout(0.15)(x)
    out = layers.Dense(NUM_CLASSES)(x)                                     # logits
    return keras.Model(inp, out, name="aksara_crnn")


def ctc_loss(labels, label_len, logits):
    """labels: (B,L) int32 padded; label_len: (B,); logits: (B,T,C)."""
    T = tf.shape(logits)[1]
    logit_len = tf.fill([tf.shape(logits)[0]], T)
    loss = tf.nn.ctc_loss(labels, logits, label_len, logit_len,
                          logits_time_major=False, blank_index=0)
    return tf.where(tf.math.is_finite(loss), loss, tf.zeros_like(loss))


def greedy_decode_details(logits: np.ndarray) -> list[dict]:
    """logits (B,T,C) -> list[{"text", "confidence", "min_char_confidence"}].

    - ``confidence``: rata-rata geometrik probabilitas puncak tiap run token non-blank.
      Nilainya cenderung tinggi (~0,9) bahkan pada bacaan salah, karena satu karakter
      ragu "tenggelam" di antara banyak karakter yakin.
    - ``min_char_confidence``: probabilitas karakter paling ragu. Pada uji sintetis metrik
      ini jauh lebih peka terhadap bacaan salah sehingga cocok untuk ambang peringatan.
    """
    probs = tf.nn.softmax(logits, axis=-1).numpy()
    ids = probs.argmax(-1)
    out = []
    for p, seq in zip(probs, ids):
        chars, confs, prev = [], [], 0
        for t, k in enumerate(seq):
            if k != 0:
                if k != prev:
                    chars.append(int(k))
                    confs.append(float(p[t, k]))
                else:
                    confs[-1] = max(confs[-1], float(p[t, k]))
            prev = k
        conf = float(np.exp(np.mean(np.log(np.clip(confs, 1e-8, 1.0))))) if confs else 0.0
        out.append({
            "text": decode_ids(chars),
            "confidence": conf,
            "min_char_confidence": float(min(confs)) if confs else 0.0,
        })
    return out


def greedy_decode(logits: np.ndarray):
    """logits (B,T,C) -> list[(teks, confidence)] (lihat ``greedy_decode_details``)."""
    return [(d["text"], d["confidence"]) for d in greedy_decode_details(logits)]


def beam_candidates(logits: np.ndarray, top_paths: int = 8, beam_width: int = 24) -> list[dict]:
    """Bacaan alternatif untuk SATU citra (logits (1,T,C)) via CTC beam search.

    Kembalikan list ``{"text", "log_prob"}`` terurut dari yang paling mungkin. Dipakai
    backend untuk koreksi berbasis kamus: bila bacaan teratas tidak ada di kamus tetapi
    alternatif yang hampir sama mungkinnya ada, alternatif itu yang dipilih.
    """
    # Decoder beam TensorFlow menganggap kelas TERAKHIR sebagai blank, sedangkan model
    # memakai indeks 0; geser kelas supaya blank berada di akhir.
    shifted = np.concatenate([logits[..., 1:], logits[..., :1]], axis=-1)
    time_major = np.transpose(shifted, (1, 0, 2)).astype(np.float32)
    seq_len = np.full([time_major.shape[1]], time_major.shape[0], dtype=np.int32)
    decoded, log_probs = tf.nn.ctc_beam_search_decoder(
        time_major, seq_len, beam_width=beam_width, top_paths=top_paths
    )
    out, seen = [], set()
    for rank, sparse in enumerate(decoded):
        ids = tf.sparse.to_dense(sparse).numpy()
        text = decode_ids([int(i) + 1 for i in ids[0]]) if ids.size else ""
        if text in seen:
            continue
        seen.add(text)
        out.append({"text": text, "log_prob": float(log_probs[0, rank])})
    return out
