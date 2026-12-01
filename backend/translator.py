"""Rule-based transliteration from Sundanese Unicode script to Latin."""

from __future__ import annotations

from dataclasses import dataclass


SWARA = {
    "ᮃ": "a", "ᮄ": "i", "ᮅ": "u", "ᮆ": "é",
    "ᮇ": "o", "ᮈ": "e", "ᮉ": "eu",
}

NGALAGENA = {
    "ᮊ": "k", "ᮌ": "g", "ᮍ": "ng", "ᮎ": "c",
    "ᮏ": "j", "ᮑ": "ny", "ᮒ": "t", "ᮓ": "d",
    "ᮔ": "n", "ᮕ": "p", "ᮘ": "b", "ᮙ": "m",
    "ᮚ": "y", "ᮛ": "r", "ᮜ": "l", "ᮝ": "w",
    "ᮞ": "s", "ᮠ": "h",
    "ᮋ": "q", "ᮐ": "z", "ᮖ": "f", "ᮗ": "v",
    "ᮟ": "x", "ᮮ": "kh", "ᮯ": "sy", "ᮽ": "bh",
}

# Aksara Sunda Kuna yang sudah membawa vokal "eu" (REU, LEU); dibaca utuh seperti swara.
SYLLABLES = {"ᮻ": "reu", "ᮼ": "leu"}
AVAGRAHA = "ᮺ"

DIGITS = {chr(0x1BB0 + d): str(d) for d in range(10)}

VOWEL_MARKS = {
    "ᮤ": "i", "ᮥ": "u", "ᮦ": "é", "ᮧ": "o",
    "ᮨ": "e", "ᮩ": "eu",
}
# Termasuk konsonan sisipan Sunda Kuna (SUBJOINED MA / WA).
MEDIAL_MARKS = {"ᮡ": "y", "ᮢ": "r", "ᮣ": "l", "ᮬ": "m", "ᮭ": "w"}
# Termasuk konsonan akhir Sunda Kuna (FINAL K / FINAL M).
FINAL_SIGNS = {"ᮀ": "ng", "ᮁ": "r", "ᮂ": "h", "ᮾ": "k", "ᮿ": "m"}
PAMAEH = "᮪"
VIRAMA = "᮫"  # pembentuk gugus Sunda Kuna; seperti pamaéh, mematikan vokal inheren.
VOWEL_KILLERS = {PAMAEH, VIRAMA}
ALL_MARKS = set(VOWEL_MARKS) | set(MEDIAL_MARKS) | set(FINAL_SIGNS) | VOWEL_KILLERS
ORPHAN_CATEGORY = "Rarangkén tanpa aksara dasar"


@dataclass(frozen=True)
class Transliteration:
    latin: str
    chars: list[dict[str, str]]


def _learning_detail(cluster: str, latin: str, note: str) -> dict[str, str]:
    """Build learner-facing metadata for one aksara cluster."""
    base = cluster[0] if cluster else ""
    if base in DIGITS:
        category = "Angka Sunda"
    elif base in SWARA or base in SYLLABLES:
        category = "Aksara swara dengan tanda akhir" if len(cluster) > 1 else "Aksara swara"
    elif any(mark in cluster for mark in VOWEL_MARKS):
        category = "Aksara dengan rarangkén vokal"
    elif any(mark in cluster for mark in MEDIAL_MARKS):
        category = "Aksara dengan rarangkén medial"
    elif any(mark in cluster for mark in FINAL_SIGNS):
        category = "Aksara dengan tanda akhir"
    elif any(mark in cluster for mark in VOWEL_KILLERS):
        category = "Aksara dengan pamaéh"
    else:
        category = "Aksara ngalagena"
    return {
        "category": category,
        "explanation": f"Gugus ini dibaca '{latin}'. Aturan pembentuk: {note}.",
    }


def _orphan_mark(mark: str) -> tuple[str, str]:
    """Bacaan rarangkén yang muncul tanpa aksara dasar (biasanya aksara dasarnya terlewat OCR)."""
    if mark in VOWEL_MARKS:
        return VOWEL_MARKS[mark], "rarangkén vokal " + VOWEL_MARKS[mark]
    if mark in MEDIAL_MARKS:
        return MEDIAL_MARKS[mark], "rarangkén medial " + MEDIAL_MARKS[mark]
    if mark in FINAL_SIGNS:
        return FINAL_SIGNS[mark], "tanda akhir " + FINAL_SIGNS[mark]
    return "", "pamaéh"


def transliterate(text: str) -> Transliteration:
    """Transliterate one Unicode Sundanese string and explain each cluster.

    Teks Latin hanya berisi huruf Latin, angka, dan spasi untuk setiap karakter dalam
    blok Aksara Sunda, sehingga aman diteruskan ke kamus, penerjemah, dan TTS.
    """
    output: list[str] = []
    chars: list[dict[str, str]] = []
    i = 0
    while i < len(text):
        glyph = text[i]
        if glyph.isspace():
            output.append(" ")
            i += 1
            continue
        if glyph in DIGITS:
            latin = DIGITS[glyph]
            detail = _learning_detail(glyph, latin, "angka Sunda")
            chars.append({"glyph": glyph, "latin": latin, "note": "angka Sunda", **detail})
            output.append(latin)
            i += 1
            continue
        if glyph == AVAGRAHA:
            chars.append({
                "glyph": glyph,
                "latin": "",
                "note": "avagraha",
                "category": "Tanda baca",
                "explanation": "Avagraha adalah tanda Sunda Kuna dan tidak dibaca.",
            })
            i += 1
            continue
        if glyph in ALL_MARKS:
            latin, note = _orphan_mark(glyph)
            chars.append({
                "glyph": glyph,
                "latin": latin,
                "note": note,
                "category": ORPHAN_CATEGORY,
                "explanation": (
                    f"Rarangkén ini ({note}) terbaca tanpa aksara dasar di depannya; "
                    "kemungkinan ada aksara yang terlewat saat pemindaian."
                ),
            })
            output.append(latin)
            i += 1
            continue
        if glyph in SWARA or glyph in SYLLABLES:
            cluster = glyph
            latin = SWARA.get(glyph) or SYLLABLES[glyph]
            note = "swara" if glyph in SWARA else "aksara Sunda Kuna " + latin
            i += 1
            # Aksara swara dapat diikuti tanda konsonan akhir (mis. ᮃᮀ 'ang', ᮃᮁ 'ar', ᮃᮂ 'ah').
            while i < len(text) and text[i] in FINAL_SIGNS:
                mark = text[i]
                cluster += mark
                latin += FINAL_SIGNS[mark]
                note += " + tanda akhir " + FINAL_SIGNS[mark]
                i += 1
            detail = _learning_detail(cluster, latin, note)
            chars.append({"glyph": cluster, "latin": latin, "note": note, **detail})
            output.append(latin)
            continue
        if glyph not in NGALAGENA:
            # Preserve unknown characters instead of silently dropping OCR output.
            chars.append({
                "glyph": glyph,
                "latin": glyph,
                "note": "karakter belum dipetakan",
                "category": "Karakter belum dipetakan",
                "explanation": "Karakter ini belum memiliki aturan transliterasi.",
            })
            output.append(glyph)
            i += 1
            continue

        cluster = glyph
        latin = NGALAGENA[glyph]
        vowel = "a"
        suffix = ""
        note = "ngalagena"
        i += 1
        while i < len(text) and text[i] in ALL_MARKS:
            mark = text[i]
            cluster += mark
            if mark in VOWEL_MARKS:
                vowel = VOWEL_MARKS[mark]
                note += " + vokal " + vowel
            elif mark in MEDIAL_MARKS:
                latin += MEDIAL_MARKS[mark]
                note += " + medial " + MEDIAL_MARKS[mark]
            elif mark in FINAL_SIGNS:
                suffix += FINAL_SIGNS[mark]
                note += " + tanda akhir " + FINAL_SIGNS[mark]
            else:
                vowel = ""
                note += " + pamaéh" if mark == PAMAEH else " + virama"
            i += 1
        result = latin + vowel + suffix
        output.append(result)
        chars.append({"glyph": cluster, "latin": result, "note": note, **_learning_detail(cluster, result, note)})
    return Transliteration("".join(output), chars)
