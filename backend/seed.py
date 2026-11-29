"""Create the local vocabulary database and insert starter records."""

from pathlib import Path
import sys

try:
    from .db import connect
except ImportError:  # pragma: no cover - exercised by direct execution
    from db import connect

_VISION_DIR = Path(__file__).resolve().parent.parent / "vision"
if _VISION_DIR.is_dir() and str(_VISION_DIR) not in sys.path:
    sys.path.insert(0, str(_VISION_DIR))

try:
    from aksara.latin2aksara import latin_to_aksara
except ImportError:  # pragma: no cover - direct execution without vision on path
    latin_to_aksara = lambda word: word


ROOT = Path(__file__).resolve().parent


COMMON_WORDS = {
    "imah": "Rumah",
    "cai": "Air",
    "dahar": "Makan",
    "sare": "Tidur",
    "hadé": "Baik atau bagus",
    "geulis": "Cantik atau indah",
    "wilujeng": "Selamat",
    "wilujeng sumping": "Selamat datang",
    "sampurasun": "Salam pembuka khas Sunda (permisi / selamat sejahtera)",
    "hatur nuhun": "Terima kasih",
    "aksara sunda": "Sistem tulisan tradisional masyarakat Sunda",
    "sunda": "Suku bangsa, bahasa, dan budaya di Jawa Barat, atau nama jalan di Kota Bandung",
    "kujang": "Senjata tradisional dan pusaka khas masyarakat Sunda",
    "pusaka": "Benda warisan leluhur yang bernilai sejarah atau budaya",
    "harta": "Kekayaan atau barang berharga",
    "waktu": "Masa atau saat",
    "tugu": "Tiang besar atau monumen peringatan",
    "peuyeum": "Makanan fermentasi singkong khas Jawa Barat (tapai singkong)",
    "paréntah": "Perintah atau suruhan",
    "kacida": "Sangat atau amat sekali",
    "kukumbah": "Mencuci atau membersihkan dengan air",
    "tungkul": "Menunduk (lambang kerendahan hati)",
    "guruna": "Gurunya (pendidik atau pengajarnya)",
    "indungna": "Ibunya",
    "bala": "Kotor atau banyak sampah berserakan",
}

BANDUNG_PLACES = {
    "bandung": "Ibu kota Provinsi Jawa Barat",
    "braga": "Nama jalan dan kawasan bersejarah di Kota Bandung",
    "banda": "Nama jalan di Kota Bandung",
    "bahureksa": "Nama jalan di Kota Bandung",
    "cimanuk": "Nama jalan di Kota Bandung",
    "cilaki": "Nama jalan di Kota Bandung",
    "aceh": "Nama jalan di Kota Bandung",
    "acéh": "Nama jalan di Kota Bandung (Jl. Aceh)",
    "asia afrika": "Nama jalan bersejarah di Kota Bandung",
    "dago": "Nama kawasan dan jalan di Kota Bandung (Jl. Ir. H. Juanda)",
    "riau": "Nama kawasan jalan di Kota Bandung (Jl. L.L.R.E. Martadinata)",
    "cihampelas": "Nama jalan dan kawasan wisata belanja di Kota Bandung",
    "dipatiukur": "Nama jalan di Kota Bandung",
    "pasteur": "Nama kawasan dan jalan gerbang barat Kota Bandung",
    "setiabudi": "Nama jalan di kawasan utara Kota Bandung",
    "merdeka": "Nama jalan utama di pusat Kota Bandung",
    "surapati": "Nama jalan di Kota Bandung",
    "pasirkaliki": "Nama jalan di Kota Bandung",
    "pasir koja": "Nama jalan di Kota Bandung",
    "wangsareja": "Nama jalan di Kota Bandung",
    "nursijan": "Nama jalan di Kota Bandung",
    "dalem kaum": "Nama jalan bersejarah di sekitar Alun-Alun Kota Bandung",
    "moch toha": "Nama jalan utama di bagian selatan Kota Bandung (Jl. Moch. Toha)",
    "soekarno": "Nama jalan di pusat Kota Bandung (Jl. Dr. Ir. Soekarno)",
    "soekarno hatta": "Nama jalan arteri utama di Kota Bandung",
    "otto iskandardinata": "Nama jalan utama di Kota Bandung (Otista)",
    "ahmad yani": "Nama jalan utama di Kota Bandung",
    "wastu kencana": "Nama jalan di pusat pemerintahan Kota Bandung",
    "pajajaran": "Nama jalan di Kota Bandung (mengambil nama keraton Sunda Pakuan Pajajaran)",
    "pajagalan": "Nama jalan di kawasan Astanaanyar, Kota Bandung",
    "naripan": "Nama jalan di pusat Kota Bandung",
    "lengkong kecil": "Nama jalan dan kawasan kuliner di Kota Bandung",
    "léngkong kecil": "Nama jalan dan kawasan kuliner di Kota Bandung (Jl. Lengkong Kecil)",
    "dewi sartika": "Nama jalan dan tokoh pahlawan pendidikan perempuan di Kota Bandung",
    "déwi sartika": "Nama jalan dan tokoh pahlawan pendidikan perempuan di Kota Bandung",
    "djundjunan": "Nama jalan terusan Pasteur di Kota Bandung (Jl. Dr. Djundjunan)",
    "lembang": "Kawasan dataran tinggi di Kabupaten Bandung Barat",
    "buah batu": "Nama jalan dan kawasan di Kota Bandung",
    "tamansari": "Nama jalan dan kawasan kampus di Kota Bandung",
    "siliwangi": "Nama jalan di Kota Bandung",
}


def records() -> list[tuple[str, str, str, str | None, str]]:
    entries = {**COMMON_WORDS, **BANDUNG_PLACES}
    return [(latin_to_aksara(latin), latin, meaning, None, "local") for latin, meaning in entries.items()]


def main() -> None:
    with connect(ROOT / "data" / "vocab.db") as connection:
        connection.executemany(
            """
            INSERT INTO vocabulary (aksara, latin, meaning, audio_file, source)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(aksara) DO UPDATE SET
                latin = excluded.latin,
                meaning = excluded.meaning,
                audio_file = COALESCE(vocabulary.audio_file, excluded.audio_file),
                source = 'local'
            """,
            records(),
        )
    print("Vocabulary database ready")


if __name__ == "__main__":
    main()
