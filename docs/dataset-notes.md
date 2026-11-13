# Catatan dataset foto plang (vision/data/real)

Dokumen ini menjelaskan kebijakan pelabelan dan provenance data asli. Foto aslinya **tidak
di-commit** (lihat `.gitignore` dan aturan data di `README.md`); yang ikut repo hanya
`labels.csv` dan dokumen ini.

## Kebijakan label

1. **Label = apa yang tercetak di plang, apa adanya.** Jangan menormalkan ke bentuk baku,
   jangan membetulkan ejaan, jangan menambahkan kata yang tidak terlihat. Model belajar
   transkripsi visual, bukan pengetahuan bahasa.
2. **Label diisi manusia, bukan mesin.** Usulan otomatis (transliterator atau tebakan) hanya
   boleh ada di kolom `label_usulan`. Baris dengan `verified != yes` tidak dipakai training.
3. **Satu baris = satu crop baris aksara**, yaitu citra yang benar-benar masuk model — bukan
   foto plang utuh.
4. `sign_id` menandai plang fisik. Split train/val/test dilakukan **per `sign_id`**, bukan per
   foto, supaya dua foto plang yang sama tidak jatuh di train dan test sekaligus.

## Kolom `labels.csv`

| Kolom | Isi |
|---|---|
| `file` | path crop relatif terhadap `vision/data/real/` |
| `latin` | teks latin di plang (untuk manusia, bukan target model) |
| `sign_id` | id plang fisik; dipakai untuk split |
| `kondisi` | siang / malam / miring / dekat / jauh |
| `varian_awalan` | bentuk penulisan "JL" pada plang: `jl-singkat`, `jalan`, atau `tanpa-awalan` |
| `label` | transkripsi aksara (diisi manusia) |
| `label_usulan` | usulan mesin, boleh salah |
| `verified` | `yes` hanya setelah diperiksa pembaca aksara |
| `sumber`, `lisensi`, `catatan` | provenance dan hal yang perlu diingat |

## Varian penulisan awalan (temuan lapangan)

Plang jalan tidak seragam menulis "JL":

| Plang | Bentuk di plang | Terbaca |
|---|---|---|
| JL. BRAGA | `ᮏ᮪ ᮜ᮪.` — dua aksara masing-masing dengan pamaéh | "j.l." |
| JL. BANDA | ditulis sebagai kata penuh | "jalan" |

Konsekuensi yang harus disadari:

- Transliterasi Latin ikut berbeda ("jl. braga" vs "jalan banda"), sehingga pencarian kamus
  bisa gagal pada salah satu bentuk. Penyeragaman ("JL" → nama jalan) adalah keputusan
  lapisan aplikasi, bukan tugas OCR.
- Evaluasi sebaiknya dipecah per `varian_awalan`; akurasi keseluruhan bisa menyesatkan kalau
  satu varian jauh lebih sering muncul.
- Dataset harus memuat kedua varian, karena keduanya nyata di jalan.

## Kondisi yang perlu seimbang

`kondisi` dicatat agar laporan bisa memecah CER per kondisi. Usahakan tiap plang punya
minimal dua kondisi (mis. siang dekat + malam atau miring), bukan 30 foto plang yang sama
pada satu kondisi.

## Provenance

- Wikimedia Commons: lisensi CC BY / CC BY-SA tercatat di kolom `lisensi`; atribusi wajib
  bila dataset atau model dipakai di luar repo.
- Foto pengguna: milik sendiri, tanpa batasan lisensi.
- Foto dari blog/Instagram tidak dipakai walau teksnya bisa diverifikasi — lisensinya tidak
  jelas.

## Baseline model pada data asli (6 crop, 5 plang)

Diukur dengan `scripts/evaluate.py --real_csv data/real/labels.csv` memakai model
`models/aksara_crnn.keras` yang dilatih hanya dengan data sintetis:

| Plang | Confidence | CER | Hasil |
|---|---|---|---|
| BANDA | 0,948 | **0,000** | `ᮏᮜᮔ᮪ ᮘᮔ᮪ᮓ` tepat |
| Cilaki | 0,831 | 0,522 | separuh benar |
| Cimanuk (foto 1) | 0,694 | 0,667 | salah |
| Braga | 0,678 | 0,875 | salah |
| Cimanuk (foto 2) | 0,640 | 1,750 | salah |
| Bahureksa | 0,508 | 1,923 | salah |

Agregat: **CER 0,9481**, akurasi kata **1/6**. Bandingkan dengan CER 0,0539 pada test
sintetis — selisih ini adalah domain gap, bukan regresi kode.

Yang perlu dicatat saat menulis laporan: kegagalannya **tidak seragam**. Plang BANDA
terbaca tepat, jadi model tidak buta terhadap foto asli; yang gagal adalah plang dengan
tipografi dekoratif (huruf jalan) yang tidak pernah dilihat model. Confidence juga bukan
ambang tolak: satu sampel yang tepat bernilai 0,948, tetapi sampel salah ada di 0,83
(Cilaki) — lebih tinggi daripada beberapa yang salah total.

`n = 6` hanya cukup untuk menunjukkan arah, bukan untuk menyimpulkan akurasi sistem.
Angka ini adalah baseline "sebelum", bukan hasil akhir.

Setelah 10 sampel tambahan dari arsip pengguna diverifikasi (campuran tulisan tangan, render
digital, dan foto plang), angka yang diperbarui pada **n = 16**:

| Metrik | Nilai |
|---|---|
| CER | **0,9304** |
| Akurasi kata | 2/16 (0,125) |
| Confidence rata-rata (benar) | 0,9738 |
| Confidence rata-rata (salah) | 0,6729 |

Dua yang tepat: plang BANDA dan kartu `ᮠᮁᮒ` (harta) — keduanya memakai bentuk huruf yang
dekat dengan Noto. Menarik bahwa `harta` hanya 5 karakter, jadi keberhasilan pada kata pendek
tidak berarti model paham struktur rarangkén.

## Eksperimen augmentasi (20 epoch, 3000 gambar sintetis)

Dua model dilatih dengan resep identik (3000 train / 300 val, 20 epoch, lr 2e-3,
seed sama) — bedanya hanya augmentasi:

| Model | Augmentasi | CER sintetis-test | Kata sintetis | CER foto asli (n=6) |
|---|---|---|---|---|
| `aksara_crnn.keras` | (dataset lama, ±12.000 gambar) | **0,0534** | 0,773 | 0,9481 |
| `exp_basic.keras` | jitter kecerahan saja | 0,1678 | 0,478 | 0,7922 |
| `exp_strong.keras` | + erosi/dilasi stroke, blur, skala horizontal, noise | 0,2023 | 0,370 | **0,7532** |

Kesimpulan:

1. **Augmentasi tipografi benar-benar membantu foto asli**, dari CER 0,7922 ke 0,7532
   pada dataset dan epoch yang sama. Efeknya konsisten, bukan kebetulan.
2. **Harganya nyata**: CER sintetis naik 0,1678 → 0,2023. Model jadi kurang jago pada
   font yang dipakai untuk membuat data latih.
3. **Belum cukup.** CER 0,75 pada foto asli tetap tidak terpakai; akurasi kata tetap 1/6.
   Augmentasi tidak bisa menggantikan data asli.
4. Model lama unggul di sintetis (0,0534) karena dilatih dengan jauh lebih banyak gambar,
   tetapi paling buruk di foto asli (0,9481) — indikasi kuat overfit ke Noto Sans Sundanese.

Dua batas yang terlihat dari eksperimen ini: ukuran kanvas 32×192 (detail rarangkén hilang
pada kata 12+ gugus) dan volume data. Keduanya perlu diubah bersama, bukan salah satu saja.

## Label literal vs bentuk baku

Plang kadang menulis bentuk yang tidak baku (mis. "jala.dra." untuk "jl. dr.", atau
menyisipkan `ᮃ` sehingga terbaca "kosaasiha"). Dataset menyimpan dua kolom:

| Kolom | Isi | Dipakai untuk |
|---|---|---|
| `label` | transkripsi **literal** dari yang tercetak | training & evaluasi |
| `label_baku` | bentuk yang seharusnya menurut kaidah | analisis, bukan target model |

Untuk `jl. achmad sobana` label literalnya belum dicatat (pembaca baru mengisi bentuk
baku), jadi `label_baku` terisi sementara `catatan` menandai hal ini.

Contoh nyata dari arsip: `jl. rd. kosasih kel. cikaret` di plang terbaca
"jala.dra. kosaasiha kela. cikaareta" — bukan penulisan yang benar, tetapi itulah yang
harus dipelajari model.

## Eksperimen leave-one-style-out (uji = plang)

Pertanyaan: apakah data asli dari gaya lain membantu model membaca plang?

- Latih: sintetis 3000 gambar + **21 sampel asli non-plang** (tulisan tangan 7, cetak 11,
  neon 1, ukir 1, dinding 1), oversampling ×20, 8 epoch, `--init` dari model yang dipakai.
- Uji: **10 plang** yang tidak pernah dilihat model (split per gaya, lihat
  `scripts/make_real_splits.py`).

| Model | Sintetis test (n=1000) | Plang uji (n=10) | 21 sampel latih (in-sample) |
|---|---|---|---|
| `aksara_crnn.keras` | 0,0534 | 1,0625 (kata 1/10) | 0,6485 |
| `exp_realft.keras` | 0,0562 | 1,0000 (kata 1/10) | **0,0000 (21/21 tepat)** |

Kesimpulan:

1. Fine-tune **menghafal** 21 sampel sampai sempurna (CER 0%), tetapi perpindahan ke plang
   hampir nol (1,0625 → 1,0000). Kenaikan apa pun di set latih tidak boleh dilaporkan
   sebagai perbaikan sistem.
2. Retensi sintetis aman (0,0534 → 0,0562) — resep fine-tune tidak merusak model, jadi
   masalahnya bukan pada cara melatih, melainkan pada data.
3. **Gaya penulisan adalah faktor dominan.** Contoh dari tulisan tangan dan cetak tidak
   mengajari tipografi plang; untuk plang dibutuhkan contoh plang.
4. CER bisa melewati 1,0 karena kesalahan sisipan dihitung sebagai edit; ini normal untuk
   CTC dan bukan bug.

## Percobaan resep lain: semuanya datar

Semua baris dilatih pada data sintetis 3.000 gambar, 20 epoch, kanvas 32×192 kecuali
disebut lain, lalu diuji pada 31 foto asli dan 10 plang yang tak pernah dilihat.

| Percobaan | Sintetis (n=1000) | Foto asli (n=31) | **Plang (n=10)** |
|---|---|---|---|
| satu font, augmentasi basic | 0,1678 | **0,7918** | 0,9062 |
| satu font, augmentasi strong | 0,2023 | 0,8601 | **0,8750** |
| empat weight font, basic (3.000) | 0,1787 | 0,8635 | 1,0078 |
| kanvas 64×320, basic | 0,1941 | 0,8737 | 1,0625 |
| empat weight font, 12.000 gambar | **0,0373** | 0,8123 | 1,0156 |
| model produksi (12.000, satu font) | 0,0534 | 0,8294 | 1,0625 |

Yang boleh disimpulkan:

1. **Tidak ada resep yang menurunkan CER plang secara berarti.** Semuanya tinggal di
   0,87–1,06. Dengan n=10, selisih antar baris berada dalam derau, jadi peringkat
   antar percobaan ini tidak boleh diklaim sebagai "yang terbaik".
2. **Menambah keragaman tanpa menambah jumlah contoh membuat hasil lebih buruk.**
   Kanvas 64×320 (4× piksel), empat weight font, dan augmentasi strong semuanya
   membagi anggaran 3.000 gambar ke lebih banyak variasi — model jadi kurang terlatih
   (loss akhir 2,85 di 4-font vs 0,25 di satu font).
3. **Volume sintetis akhirnya menolong domain sintetis, bukan foto.** Empat font × 12.000
   gambar memberi CER sintetis terbaik yang pernah dicapai (0,0373) dan foto asli 0,8123,
   tetapi plang tetap 1,0156 — angka yang sama dengan model satu font 12.000 (1,0625)
   dalam batas derau. Artinya kemampuan sintetis sudah **jenuh**: menambah data sintetis
   tidak lagi menggerakkan foto.
4. Kesimpulan keseluruhan: model **kekurangan contoh pada gaya target**, bukan
   kekurangan resep. Variasi sintetis hanya berguna bila volumenya ikut naik, dan
   tetap tidak menggantikan contoh plang asli.

## Pemilihan baris otomatis (autocrop)

`preprocess.select_text_line()` memilih satu pita teks bila foto memuat lebih dari satu baris
(mis. baris Latin di atas baris aksara). Pita dideteksi dari profil proyeksi horizontal pada
**resolusi penuh** — bila diturunkan ke 96 px dulu, baris Latin dan aksara menyatu jadi satu blok —
lalu pita dengan luas tinta terbesar dipertahankan. Bisa dimatikan dengan
`AKSARA_LINE_AUTOCROP=0` untuk membandingkan.

Hasil pada 31 foto asli:

| Versi | CER | F1 karakter |
|---|---|---|
| tanpa autocrop | 0,8294 | 0,3808 |
| dengan autocrop | **0,7918** | **0,3972** |

Perbaikan kecil tetapi nyata dan tanpa regresi; `exact match` tetap 2/31.

Catatan kejujuran: percobaan pada *screenshot* aplikasi pernah memberi CER 0,07 untuk plang
Dipatiukur setelah dipotong manual ke baris aksaranya. Angka itu **tidak boleh dilaporkan sebagai
akurasi sistem**, karena (a) crop dipilih dengan mencari 28 variasi dan mengambil yang terbaik —
bias pencarian, dan (b) masukannya screenshot yang memuat UI aplikasi, bukan foto yang dikirim
aplikasi.

## Status

Per November 2026: 5 sumber berbeda (Cimanuk, Bahureksa, Braga, Banda, frasa Cilaki) dan 6
crop, semuanya sudah diverifikasi pembaca aksara. Masih jauh di bawah kebutuhan ±20–30 plang
untuk fine-tune yang bisa dipertanggungjawabkan.
