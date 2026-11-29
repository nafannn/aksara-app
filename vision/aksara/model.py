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


def greedy_decode(logits: np.ndarray):
    """logits (B,T,C) -> list[(teks, confidence)].

    Confidence dihitung sebagai rata-rata geometrik probabilitas puncak tiap run token
    non-blank yang diemit CTC.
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
        out.append((decode_ids(chars), conf))
    return out
