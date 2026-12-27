# Menjalankan pipeline di Windows

Jalankan perintah berikut dari root proyek. Source memerlukan Python 3.10 atau lebih baru. Daftar dependensi belum dikunci ke versi tertentu.

## Menyiapkan environment

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Gunakan interpreter `.venv` yang sama saat instalasi dan menjalankan script.

## Mengatur input dan output

Edit `create_default_large_config()` di `src/cbr/config.py` sebelum menjalankan pipeline. Periksa aplikasi yang dipilih, lokasi input, direktori kerja, arsip/output, ukuran sampel, dan fase yang diaktifkan. Path bawaan perlu disesuaikan dengan komputer dan dataset yang digunakan.

Launcher saat ini membaca konfigurasi dari fungsi tersebut. Opsi `--help`, `--sample-size`, dan `--input-file` pada panduan lama tidak diproses oleh launcher ini.

## Menjalankan pipeline

```powershell
.\.venv\Scripts\python.exe src/main.py
```

Launcher menampilkan konfigurasi run sebelum menjalankan pipeline. Lokasi hasil mengikuti konfigurasi storage dan pipeline; periksa pengaturan tersebut untuk menemukan artefak run.

## Audit dan grafik

Panduan audit tersedia di [audits/semtup/README.md](audits/semtup/README.md). Panduan grafik tersedia di [tools/research_figures/README.md](tools/research_figures/README.md). Dependensi khusus tersedia di masing-masing folder.

## Memeriksa masalah dependency

```powershell
.\.venv\Scripts\python.exe -m pip -V
.\.venv\Scripts\python.exe -c "import numpy, pandas, sklearn, matplotlib; print('Core dependencies OK')"
```

Jika instalasi gagal, periksa kecocokan versi Python dengan paket yang gagal dipasang. Gunakan environment terpisah untuk mencoba kombinasi versi lain.
