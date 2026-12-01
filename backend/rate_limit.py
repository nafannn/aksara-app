"""Pembatas laju sederhana (sliding window, in-memory) untuk endpoint mahal.

Backend berjalan dengan satu worker Gunicorn (model TensorFlow dibagi antar thread),
jadi penyimpanan di memori proses sudah cukup tanpa Redis. Tujuannya melindungi kuota
APIPedia/Google dan CPU dari klien yang mengirim permintaan beruntun.
"""

from __future__ import annotations

from collections import deque
import math
import threading
import time
from typing import Callable


class RateLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 10_000,
    ) -> None:
        self.limit = int(limit)
        self.window = float(window_seconds)
        self._clock = clock
        self._max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.limit > 0

    def hit(self, key: str) -> tuple[bool, int]:
        """Catat satu permintaan; kembalikan (diizinkan, detik_tunggu_bila_ditolak)."""
        if not self.enabled:
            return True, 0
        now = self._clock()
        cutoff = now - self.window
        with self._lock:
            if len(self._hits) >= self._max_keys:
                self._prune(cutoff)
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                return False, max(1, math.ceil(hits[0] + self.window - now))
            hits.append(now)
            return True, 0

    def _prune(self, cutoff: float) -> None:
        stale = [key for key, hits in self._hits.items() if not hits or hits[-1] <= cutoff]
        for key in stale:
            del self._hits[key]
        if len(self._hits) >= self._max_keys:
            # Masih penuh (banyak klien aktif): buang entri tertua agar memori tetap terbatas.
            oldest = sorted(self._hits, key=lambda k: self._hits[k][-1])
            for key in oldest[: len(oldest) // 2]:
                del self._hits[key]
