"""SQLite storage and prefix-aware fuzzy lookup for the AKSARA vocabulary.

Lookup tidak pernah mengembalikan tebakan sebagai fakta: hasil cocok persis ditandai
``match="exact"``, hasil mirip ditandai ``match="fuzzy"`` beserta skornya, supaya
lapisan API bisa memberi tahu pengguna bahwa maknanya berasal dari kata terdekat.
"""

from __future__ import annotations

from difflib import SequenceMatcher
from pathlib import Path
import re
import sqlite3


SCHEMA = """
CREATE TABLE IF NOT EXISTS vocabulary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    aksara TEXT NOT NULL UNIQUE,
    latin TEXT NOT NULL,
    meaning TEXT,
    audio_file TEXT,
    source TEXT NOT NULL DEFAULT 'local'
)
"""

FUZZY_THRESHOLD = 0.75
MIN_FUZZY_LENGTH = 4

_COLUMNS = "aksara, latin, meaning, audio_file, source"

# Plang jalan fisik memakai beragam awalan ("jalan", "jl", "jl.", "jala") sebelum nama jalan.
_STREET_PREFIX_RE = re.compile(
    r"^(?:jalan|jln\.?|jl\.?|j\.l\.?|jala\.?|ja\.la\.?)\s+(?:(?:dr\.?|dra\.?|ir\.?|rd\.?|ri\.?)\s+)*",
    re.IGNORECASE,
)


def strip_street_prefix(latin: str) -> str:
    """Kupas awalan jalan/gelar di depan teks Latin bila menyisakan nama inti yang bermakna."""
    cleaned = re.sub(r"\s+", " ", latin.strip())
    stripped = _STREET_PREFIX_RE.sub("", cleaned).strip()
    return stripped if len(stripped) >= 3 else cleaned


# Model OCR kadang menghilangkan spasi ("jalanbraga", "jlbraga"), jadi awalan jalan
# juga dikenali tanpa pemisah pada bentuk ringkas (huruf/angka saja).
_COMPACT_PREFIX_RE = re.compile(r"^(?:jalan|jln|jl|jala)")


def compact_latin(latin: str) -> str:
    """Bentuk ringkas untuk perbandingan: huruf kecil, tanpa spasi atau tanda baca."""
    return "".join(ch for ch in latin.casefold() if ch.isalnum())


def compact_queries(latin: str) -> list[str]:
    """Bentuk ringkas ``latin`` beserta versi tanpa awalan jalan (jika tersisa nama yang cukup panjang)."""
    full = compact_latin(latin)
    queries = [full] if full else []
    match = _COMPACT_PREFIX_RE.match(full)
    if match and len(full) - match.end() >= MIN_FUZZY_LENGTH:
        queries.append(full[match.end():])
    return queries


def connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute(SCHEMA)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(vocabulary)")}
    if "source" not in columns:
        connection.execute(
            "ALTER TABLE vocabulary ADD COLUMN source TEXT NOT NULL DEFAULT 'local'"
        )
        connection.commit()
    return connection


def best_fuzzy_match(connection: sqlite3.Connection, latin: str) -> dict | None:
    """Kata kamus paling mirip dengan ``latin`` (atau nama inti tanpa awalan jalan)."""
    raw_q = re.sub(r"\s+", " ", latin.strip().lower())
    core_q = strip_street_prefix(raw_q).lower()
    queries = [q for q in dict.fromkeys([raw_q, core_q]) if len(q) >= MIN_FUZZY_LENGTH]
    compact_qs = [q for q in compact_queries(latin) if len(q) >= MIN_FUZZY_LENGTH]
    if not queries and not compact_qs:
        return None

    best = None
    best_score = 0.0
    for candidate in connection.execute(f"SELECT {_COLUMNS} FROM vocabulary").fetchall():
        cand_latin = candidate["latin"].lower()
        if len(cand_latin) < MIN_FUZZY_LENGTH:
            continue
        cand_compact = compact_latin(cand_latin)
        score = max(
            [SequenceMatcher(None, q, cand_latin).ratio() for q in queries]
            + [SequenceMatcher(None, q, cand_compact).ratio() for q in compact_qs]
        )
        if score > best_score:
            best, best_score = dict(candidate), score
    if best is None or best_score < FUZZY_THRESHOLD:
        return None
    return {**best, "match": "fuzzy", "score": round(best_score, 3)}


def find_word(connection: sqlite3.Connection, aksara: str, latin: str) -> dict | None:
    """Cari entri kamus: persis dulu (penuh atau tanpa awalan jalan), lalu kemiripan latin."""
    row = connection.execute(
        f"SELECT {_COLUMNS} FROM vocabulary WHERE aksara = ? OR lower(latin) = lower(?)",
        (aksara, latin.strip()),
    ).fetchone()
    if row:
        return {**dict(row), "match": "exact", "score": 1.0}

    core_latin = strip_street_prefix(latin)
    if core_latin.lower() != latin.strip().lower():
        row_core = connection.execute(
            f"SELECT {_COLUMNS} FROM vocabulary WHERE lower(latin) = lower(?)",
            (core_latin,),
        ).fetchone()
        if row_core:
            return {**dict(row_core), "match": "exact", "score": 1.0}

    # Beda spasi/tanda baca saja ("jalanbraga", "dewisartika") tetap dianggap kata yang sama.
    wanted = set(compact_queries(latin))
    if wanted:
        for candidate in connection.execute(f"SELECT {_COLUMNS} FROM vocabulary").fetchall():
            if compact_latin(candidate["latin"]) in wanted:
                return {**dict(candidate), "match": "exact", "score": 1.0}

    return best_fuzzy_match(connection, latin)


def remember_audio(connection: sqlite3.Connection, aksara: str, audio_file: str) -> None:
    """Simpan nama berkas audio hasil sintesis agar permintaan berikutnya memakai cache."""
    connection.execute(
        "UPDATE vocabulary SET audio_file = ? WHERE aksara = ? AND (audio_file IS NULL OR audio_file != ?)",
        (audio_file, aksara, audio_file),
    )
    connection.commit()
