# CBR EVE JSON Preprocessing

Pipeline ini mengolah log **Suricata EVE JSONL** menjadi dataset berlabel, fitur untuk machine learning, hasil seleksi fitur, model, dan laporan penelitian.

**Kesesuaian dataset:** script ini awalnya dirancang dan dioptimalkan untuk **dataset lama yang dipakai pada penelitian sebelumnya**, termasuk bentuk Suricata EVE JSONL, aturan alert, probing, dan label refinement-nya. Dukungan dataset baru disediakan melalui konfigurasi, tetapi kesesuaiannya belum dapat dipastikan sebelum format dan contoh datanya diperiksa. Hasil pengujian sintetis bukan validasi pada dataset baru yang sebenarnya.

Untuk mulai belajar: baca alur di bawah, siapkan environment, lalu ubah konfigurasi sesuai skenario run. Semua perintah dalam panduan ini dijalankan dari **root proyek**.

## 1. Peta proyek

```text
.
├── src/
│   ├── main.py                 # Launcher
│   ├── cbr/
│   │   ├── config.py           # Pengaturan run
│   │   ├── pipeline.py         # Pengatur urutan kerja
│   │   └── phases/             # Implementasi fase 1–14
│   └── scripts/                # Script pendukung; dijelaskan di bagian 7
├── config/ports.txt            # Port fallback untuk splitter
├── docs/                       # Dokumentasi tambahan
├── audits/                     # Kebutuhan audit
├── tools/                      # Kebutuhan audit dan pemeriksaan hasil
├── requirements.txt
└── HOW_TO_RUN.md
```

Folder `data/`, `work_test/`, dan `outputs_test/` berisi input/hasil lokal dan disediakan saat diperlukan.

## 2. Alur kerja main.py

```mermaid
flowchart TD
    A[Raw Suricata EVE JSONL] --> B[Splitter terpisah sebelum pipeline]
    B --> C[data/eve_json/eve_APP.jsonl]
    D[python src/main.py] --> E[Cek Python dan dependency]
    E --> F[Baca create_default_large_config dan cetak konfigurasi]
    F --> G[Siapkan direktori dan validasi file input aplikasi]
    C --> G
    G --> H[Ambil satu aplikasi sesuai selected_apps]
    H --> I[Siapkan input dan app_context.json]
    I --> J[Loop fase 1 sampai 14]
    J --> K{Fase aktif?}
    K -->|Ya| L[Jalankan runner fase dan catat hasil]
    K -->|Tidak| M[Catat skipped]
    L --> N{Masih ada fase?}
    M --> N
    N -->|Ya| J
    N -->|Tidak| O[Arsip opsional dan ringkasan aplikasi]
    O --> P{Masih ada aplikasi?}
    P -->|Ya| H
    P -->|Tidak| Q[Tulis metrik terpusat dan ringkasan run]
    Q --> R[Generate PDF jika diizinkan dan script tersedia]
    R --> S[Selesai]
```

`main.py` menjalankan pengecekan awal, membaca konfigurasi, lalu memanggil `run_pipeline(cfg)`. `pipeline.py` mengatur urutan aplikasi dan fase; pekerjaan tiap fase berada di `src/cbr/phases/`.

Aplikasi diproses **satu per satu**. Semua fase pada konfigurasi run default saat ini aktif. Jika suatu fase melempar exception, pipeline mencatat kegagalan yang tersedia lalu berhenti; aplikasi berikutnya tidak dijalankan. Kegagalan setup/validasi awal dapat terjadi sebelum pencatatan kegagalan lengkap dimulai. Kegagalan pembuatan PDF dicatat tersendiri dan tidak otomatis mengubah run pipeline yang sukses menjadi gagal.

### Peran setiap fase

| Fase | Pekerjaan | Hasil yang perlu dipahami |
| --- | --- | --- |
| 1 | Profiling awal | Ringkasan input; dapat memakai summary pra-pipeline |
| 2 | Validasi aplikasi | Kesesuaian input dengan aplikasi terpilih |
| 3 | Analisis probing | Agregat perilaku, indeks alert, suspicious windows |
| 4 | Label refinement | Policy dan key refinement berbasis bukti alert/probing |
| 5 | Fitur dasar | Manifest, schema, dan preview fitur |
| 6 | Computed features | Aturan/formula dan schema fitur turunan |
| 7 | Cleaning | Policy pembersihan, guard leakage, dan daftar fitur kandidat |
| 8 | Ekspor dataset | Pembacaan raw, penerapan fitur/label/policy, ekspor train/test dan sampel |
| 9 | Visualisasi | Grafik ringkasan dari artefak/sampel |
| 10 | Korelasi dan leakage | Korelasi predictor serta pemeriksaan fitur berisiko |
| 11 | Persiapan modeling | Validasi train/test dan kontrak fitur modeling |
| 12 | Seleksi fitur | Hasil MI, RFE, dan PCA |
| 13 | Training | Pelatihan dan perbandingan model |
| 14 | Evaluasi lanjutan | Evaluasi akhir dan artefak perbandingan/model terbaik |

Fase 5–7 terutama membentuk **manifest, aturan, dan policy**. Penerapan ke dataset penuh berlangsung pada fase 8. Fase 11 menyiapkan kontrak modeling dari ekspor yang sudah ada; bukan membagi ulang seluruh raw.

Pada mode default `alert_refinement`, label berasal dari kebijakan operasional alert/refinement pipeline. Pada mode `existing_labels`, label dibaca dari field input yang dikonfigurasi. Metrik model perlu dibaca dalam konteks sumber label tersebut.

## 3. Menyiapkan environment dan input

Python yang disyaratkan launcher: **3.10 atau lebih baru**. Dependency belum dikunci ke versi tertentu.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Sebelum menjalankan pipeline, siapkan file sesuai aplikasi yang dipilih. Contoh untuk SSH:

```text
data/eve_json/
├── eve_ssh.jsonl
└── split_summary.json
```

`eve_ssh.jsonl` adalah input yang diperiksa keberadaannya. `split_summary.json` menjadi acuan profiling/validasi saat opsi penggunaan summary aktif. Jika hanya memiliki raw EVE campuran, jalankan splitter pada `src/scripts/split_by_port/` terlebih dahulu. `main.py` tidak menjalankan splitter otomatis.

## 4. Apa yang harus diubah untuk menjalankan ini atau itu?

Buka **[src/cbr/config.py](src/cbr/config.py)** dan cari **`create_default_large_config()`**. Inilah fungsi konfigurasi yang dipakai `main.py`. Nilai awal pada class/dataclass dapat berbeda; untuk run biasa, edit fungsi ini.

Sesudah mengubah pengaturan, perintah menjalankannya tetap:

```powershell
.\.venv\Scripts\python.exe src/main.py
```

Launcher saat ini tidak memproses `--input-file`, `--sample-size`, atau `--help`. Ubah konfigurasi melalui source.

### A. Memilih aplikasi

Ubah variabel `selected_apps`:

```python
selected_apps = ["ssh"]                # Default saat ini
selected_apps = ["http"]               # HTTP saja
selected_apps = ["http", "tls"]        # HTTP, kemudian TLS
selected_apps = ["http", "tls", "dns", "ssh"]
```

Pilih **satu** baris yang dibutuhkan, bukan menyalin semua assignment sekaligus. Setiap aplikasi memerlukan `eve_<app>.jsonl` pada folder input.

### A.1 Memilih sumber label: dataset lama atau dataset baru

Ubah blok `labeling = LabelingConfig(...)` dalam `create_default_large_config()`.

| Mode `labeling.mode` | Kapan dipakai | Perilaku fase 8 |
| --- | --- | --- |
| `"alert_refinement"` | Dataset lama; ini default | Membentuk label dari aturan alert dan menerapkan refinement jika fase 4 aktif |
| `"existing_labels"` | Input sudah memiliki label dari proses pengumpulan | Membaca label yang sudah ada, memetakannya ke 0/1, dan mempertahankannya sebagai target; tidak melakukan refinement |

**Untuk dataset lama**, pertahankan:

```python
labeling = LabelingConfig(
    mode="alert_refinement",
    input_field="",
    value_map={"0": 0, "1": 1},
    include_probing_features=True,
)
```

Semua fase tetap `True` untuk run penuh dataset lama.

#### Mengapa dataset lama memakai Target_refined?

Pada alur dataset lama yang menjadi dasar script ini, pipeline **belum menggunakan field label siap pakai dari proses pengumpulan honeypot sebagai target training**. Karena itu, alur lama membentuk target operasional dari bukti yang tersedia pada log:

```text
EVE JSONL dataset lama
  → event_type=alert ATAU bukti alert valid
  → Target_alert (label dasar)
  → analisis probing + policy refinement
  → Target_refined (label akhir default untuk training)
```

Bukti alert dan probing bukan label independen hasil pengumpulan data. `Target_refined` tetap merupakan label yang dibentuk oleh kebijakan pipeline, sehingga evaluasi model terhadapnya mengukur kesesuaian terhadap kebijakan label tersebut. Fase 4 menyusun policy/key; label final benar-benar diterapkan ke baris dataset oleh fase 8.

Pada dataset baru yang sudah diberi label saat pengumpulan, gunakan `existing_labels` setelah nama field dan pemetaannya diketahui. Label yang tersedia itu dipertahankan sebagai target dan tidak diganti oleh alert/refinement. **Label/target dan bukti pembentuk label tidak dimasukkan sebagai predictor untuk training.**


**Untuk dataset baru yang sudah dilabeli**, berikut contoh yang perlu disesuaikan setelah melihat record aslinya:

```python
labeling = LabelingConfig(
    mode="existing_labels",
    input_field="metadata.label",        # CONTOH, bukan asumsi format dataset baru
    value_map={"benign": 0, "attack": 1}, # Sesuaikan nilai sebenarnya
    include_probing_features=False,
)
```

Dalam blok `PhaseToggles(...)`, ubah dua baris ini dan pertahankan fase lainnya sesuai tujuan run:

```python
phase3=False,
phase4=False,
```

Kemudian gunakan direktori run terpisah, misalnya:

```python
internal_work_root = project_root / "work_dataset_baru"
archive_output_dir = project_root / "outputs_dataset_baru"
```

Jangan menyalin contoh konfigurasi begitu saja sebelum nama field dan arti label diketahui. Pipeline tidak mengasumsikan seluruh traffic honeypot pasti berlabel 1.

#### Bentuk label yang didukung saat ini

Input tetap **Suricata EVE JSONL per aplikasi**. Label bisa berupa field langsung atau nested:

```json
{"timestamp":"2026-01-01T00:00:00Z","app_proto":"http","label":1}
```

Untuk contoh di atas gunakan `input_field="label"` dan `value_map={"0": 0, "1": 1}`. Untuk record `{"metadata":{"label":"attack"}}`, gunakan `input_field="metadata.label"`. Jika literal key `"metadata.label"` dan nested key tersedia sekaligus, literal key diprioritaskan.

Pencocokan nilai label mengabaikan spasi tepi dan kapitalisasi. Pemetaan harus eksplisit ke integer **0 = benign, 1 = malicious/attack**. Nilai boolean perlu mapping seperti `{"false": 0, "true": 1}` jika itu yang benar untuk data tersebut. Label multikelas perlu keputusan pemetaan sendiri sebelum memakai pipeline biner ini.

Field hilang, null, nilai tidak dipetakan, atau tipe label yang tidak didukung menyebabkan **error dengan nomor baris**, bukan otomatis dianggap benign. Error dapat terjadi setelah sebagian ekspor ditulis; jangan menyerahkan hasil run gagal sebagai dataset final.

Input CSV/Parquet, label pada file terpisah, label berdasarkan folder, atau pencocokan ground-truth melalui waktu/flow **belum didukung oleh perubahan ini**. Jika bentuk dataset baru seperti itu, diperlukan adapter setelah formatnya diketahui. Script splitter juga perlu diperiksa bila label ditambahkan sebelum split: label harus tetap ikut pada tiap record yang masuk fase 8.

#### Probing untuk fitur dipisahkan dari refinement label

- `phase3=False` membuat fitur agregat probing tidak dihitung dan tidak disertakan dalam schema/CSV fase 8; fitur tersebut tidak ditampilkan sebagai hasil ukur nol.
- Jika agregat perilaku masih diperlukan sebagai fitur, gunakan `phase3=True`, `include_probing_features=True`, dan tetap `phase4=False` pada mode `existing_labels`. Fase 3 dapat membuat bukti probing/alert, tetapi fase 8 tetap memakai label yang sudah tersedia.
- `include_probing_features=False` mengecualikan kolom agregat probing dari ekspor meskipun fase 3 dijalankan.
- Mode `existing_labels` mensyaratkan `phase4=False`; konfigurasi ditolak jika refinement masih aktif.
- Fase 8 tidak membaca lookup probing jika fiturnya dinonaktifkan, dan tidak membaca refinement keys pada mode `existing_labels` atau ketika fase 4 dinonaktifkan. Ini mencegah pemakaian lookup lama secara diam-diam. Artefak fase lain tetap harus konsisten; gunakan direktori baru dan jalankan ulang fase pembentuk dataset/kontrak.

#### Target, audit, dan metadata hasil

Target output memakai `Target` atau `Target_refined` melalui `split.target_column`. Pada mode `existing_labels`, keduanya berisi label yang sudah dipetakan; nama `Target_refined` dipertahankan sebagai **alias kompatibilitas**, bukan tanda bahwa refinement dilakukan. `Target_alert` tetap menjadi kolom audit aturan alert dan tidak boleh dipilih sebagai target pada mode ini.

Sumber label tercatat pada `phase8/export_summary.json` bagian `labeling` dan pada schema/diagnostik fase 8. `label_source` per baris bernilai `existing_labels`. Fase 5 menyesuaikan manifest dan kebutuhan join; fase 6–7 menggunakan schema/policy, dan fase modeling memakai kontrak fitur serta target output fase 8 seperti biasa.

Ringkasan awal/summary splitter dan beberapa bagian laporan lama masih berorientasi alert. Untuk jumlah kelas dataset baru, jadikan **distribusi target dan metadata label fase 8** sebagai acuan; jangan menganggap setiap hitungan alert adalah hitungan label ground-truth. Nama/visualisasi laporan lama perlu ditinjau saat laporan dataset baru digunakan untuk publikasi.

Pengujian mode label lokal dapat dijalankan dengan:

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_label_modes.py -v
```

### B. Mengganti input dan lokasi hasil

| Pengaturan dalam factory | Default saat ini | Ubah jika… |
| --- | --- | --- |
| `split_app_dir` | `project_root / "data" / "eve_json"` | Input hasil splitter ada di lokasi lain |
| `prepipeline_summary` | `split_app_dir / "split_summary.json"` | Summary berada di lokasi lain |
| `internal_work_root` | `project_root / "work_test"` | Ingin lokasi kerja atau run terpisah |
| `archive_output_dir` | `project_root / "outputs_test"` | Ingin lokasi log, metrik, laporan, dan arsip berbeda |
| `copy_app_to_internal_before_run` | `False` | Ingin menyalin input ke direktori kerja sebelum diproses |
| `archive_app_outputs_after_app` | `False` | Ingin menyalin artefak aplikasi ke direktori arsip setelah selesai |
| `cleanup_internal_after_app` | `False` | Ingin membersihkan direktori kerja setelah pengarsipan berhasil |

Contoh path input di drive lain:

```python
split_app_dir = Path(r"E:\dataset\eve_json")
prepipeline_summary = split_app_dir / "split_summary.json"
```

Untuk eksperimen terpisah, ubah **kedua** direktori kerja dan output agar tidak bercampur dengan artefak lama. Jika menyalakan copy input, sediakan ruang sebesar input aplikasi yang diproses. Cleanup dijaga agar tidak menghapus work saat pengarsipan belum berhasil.

### C. Memilih fase

Ubah blok `phases = PhaseToggles(...)` dalam factory. Default lokal sekarang **semua `True`**.

| Tujuan | Fase yang dibuat `True` | Prasyarat |
| --- | --- | --- |
| Run penuh dari input aplikasi | 1–14 | Input JSONL dan konfigurasi lengkap |
| Preprocessing sampai dataset | 1–8 | Input aplikasi |
| Preprocessing sampai seleksi fitur | 1–12 | Input aplikasi |
| Mengulang seleksi fitur dan modeling | 12–14 | Ekspor train/test dan artefak/kontrak fase sebelumnya yang sesuai |
| Training dan evaluasi saja | 13–14 | Train/test, kontrak fase 11, serta hasil seleksi fase 12 |
| Evaluasi akhir saja | 14 | Hasil training fase 13 dan artefak pendukung yang sesuai |

Fase lain pada skenario parsial dibuat `False`. Mengaktifkan fase akhir tidak otomatis menjalankan ulang fase prasyarat. Artefak lama harus berasal dari aplikasi, dataset, konfigurasi, dan run yang sesuai. File input aplikasi tetap diperiksa pada awal pipeline, termasuk saat hanya fase akhir yang aktif.

Contoh training dan evaluasi saja:

```python
phases = PhaseToggles(
    phase1=False, phase2=False, phase3=False, phase4=False,
    phase5=False, phase6=False, phase7=False, phase8=False,
    phase9=False, phase10=False, phase11=False, phase12=False,
    phase13=True, phase14=True,
)
```

Setelah kebutuhan parsial selesai, kembalikan semua fase ke `True` untuk run penuh.

### D. Mengurangi ukuran eksperimen

Ubah variabel sampling pada bagian atas factory dan argumen `ModelingConfig(...)` yang terkait:

| Pengaturan | Peran |
| --- | --- |
| `visualization_sample_rows` | Batas sampel untuk visualisasi |
| `corr_leak_sample_rows` | Sampel analisis korelasi/leakage |
| `fs_sample_rows`, `fs_per_class_rows` | Target sampel seleksi fitur dan jumlah per kelas |
| `mi_max_rows`, `rfe_max_rows`, `pca_max_rows` | Batas tambahan untuk tiap metode seleksi fitur |
| `modeling_train_rows`, `modeling_train_per_class_rows` | Target sampel training dan jumlah per kelas |
| `modeling_natural_test_min_rows`, `modeling_natural_test_max_rows` | Konfigurasi ukuran natural holdout |
| `modeling_balanced_test_rows`, `modeling_balanced_test_per_class_rows` | Ukuran balanced holdout dan jumlah per kelas |
| `modeling_test_rows` | Tetap perlu konsisten dengan pengaturan holdout; factory mengisinya dari balanced-test rows |
| `read_chunksize`, `evaluation_chunk_rows` | Ukuran pembacaan/evaluasi bertahap |

Untuk balanced sampling, jaga total dan target per kelas konsisten, misalnya 20.000 total = 10.000 per kelas. Angka tersebut adalah target/batas konfigurasi; jumlah aktual bergantung pada data dan implementasi fase. Mengurangi sampel modeling tidak berarti seluruh pembacaan raw dilewati: fase preprocessing masih dapat memindai seluruh input.

### E. Memilih model dan metode seleksi fitur

Pada `ModelingConfig(...)` di factory:

```python
methods=["MI", "RFE", "PCA"],
models=["DT", "RFC", "LSVC", "XGB"],
```

Contoh percobaan lebih kecil:

```python
methods=["MI"],
models=["DT", "RFC"],
```

MI = mutual information, RFE = recursive feature elimination, PCA = principal component analysis. DT = decision tree, RFC = random forest classifier, LSVC = linear support vector classifier, XGB = XGBoost. `fs_top_k` mengatur target jumlah fitur; `pca_default_n_components` mengatur komponen PCA. Sesuaikan parameter model dan batas baris jika diperlukan.

### F. Mengubah split atau kebijakan label

| Pengaturan | Kapan disentuh |
| --- | --- |
| `SplitConfig.train_ratio`, `test_ratio`, `random_seed` | Mengubah proporsi/reproduksibilitas split; default 0,8 / 0,2, seed 42 |
| `SplitConfig.strategy`, `group_key_columns` | Mengubah cara mengelompokkan split; default `group_hash` dengan `app`, `window_start`, `src_ip` |
| `SplitConfig.target_column` | Mengganti target modeling; default `Target_refined` |
| `ProbingConfig(...)` | Mengubah window, syarat refinement, dan batas konversi label |

Default group hash mengelompokkan kombinasi **aplikasi + window + source IP**. Ini tidak menjamin source IP eksklusif antara train dan test untuk semua window. Jika kebijakan split, fitur, atau label berubah, jalankan ulang fase pembentuk dataset dan tahap turunannya; jangan mencampur artefak lama dengan kebijakan baru.

### G. Menonaktifkan PDF otomatis untuk satu sesi

PDF otomatis dicoba setelah pipeline berhasil. Di PowerShell:

```powershell
$env:CBR_DISABLE_AUTO_PDF = "1"
.\.venv\Scripts\python.exe src/main.py
Remove-Item Env:CBR_DISABLE_AUTO_PDF
```

Generator PDF berada di `src/scripts/generate_pdf/`. Statusnya tersimpan terpisah sehingga kegagalan laporan dapat diperiksa tanpa menganggap seluruh training gagal.

## 5. Di mana hasilnya?

Dengan konfigurasi default dan aplikasi SSH:

```text
work_test/apps/ssh/outputs/
├── app_context.json
├── app_status.json
├── phase1/
├── ...
└── phase14/

outputs_test/
├── metrics_json/               # Ringkasan/metrik terpusat
├── _run_logs/
│   ├── pipeline_summary.json
│   └── pdf_report_status.json
└── reports/                    # PDF jika berhasil dibuat
```

Artefak detail fase berada di direktori kerja. Karena `archive_app_outputs_after_app=False`, jangan menganggap seluruh file fase otomatis tersedia di `outputs_test/<app>/`. Ringkasan menyimpan status dan referensi artefak; keberadaan direktori saja belum membuktikan fasenya berhasil karena pipeline menyiapkan direktori fase lebih dahulu.

### 5.1 Hasil utama untuk tim feature extraction, engineering, dan selection

Semua path berikut relatif terhadap root proyek dan mengikuti konfigurasi default. Ganti `<app>` dengan `ssh`, `http`, `tls`, atau `dns` sesuai run. Aplikasi default sekarang SSH; hasil HTTP/TLS baru dibuat jika aplikasi tersebut dipilih dan run berhasil.

**Folder acuan:** `work_test/apps/<app>/outputs/`.

| Kebutuhan tim | File/folder yang diserahkan | Makna |
| --- | --- | --- |
| Dataset setelah preprocessing | `phase8/train.csv`, `phase8/test.csv` | Dataset hasil ekstraksi, engineering, penerapan label/policy, dan split; default CSV tanpa kompresi |
| Struktur dan peran kolom | `phase8/schema.json`, `phase8/feature_roles.json` | Penjelasan struktur ekspor dan peran kolom; tidak semua kolom ekspor merupakan predictor |
| Jejak ekspor dan pembagian data | `phase8/export_summary.json`, `phase8/split_summary.json`, `phase8/manifest.json` | Jumlah data, konfigurasi/ringkasan split, dan referensi artefak |
| Definisi fitur hasil ekstraksi | `phase5/feature_manifest.json`, `phase5/base_feature_schema.json` | Manifest/schema fitur dasar dan deklarasinya |
| Formula fitur turunan | `phase6/computed_feature_rules.json`, `phase6/computed_feature_schema.json` | Aturan dan schema computed features |
| Kontrak predictor sebelum seleksi | `phase11/modeling_features.txt`, `phase11/modeling_manifest.json` | Daftar predictor yang disetujui dan kontrak input modeling |
| Daftar fitur hasil seleksi | `phase12/selected_features.json`, `phase12/feature_sets.json` | Daftar MI, RFE, irisan/gabungan MI–RFE, dan keterangan input PCA |
| Bukti ranking seleksi | `phase12/mi_ranking.csv`, `phase12/rfe_ranking.csv` | Skor/ranking fitur dan hasil seleksi |
| Ringkasan seleksi | `phase12/summary.json`, `phase12/sample_class_summary.csv` | Status, sampel train yang digunakan, jumlah fitur, warning, dan informasi seleksi |
| Hasil transformasi PCA yang dapat digunakan ulang | `phase12/phase12_<app>_pca_scaler.joblib`, `phase12/pca_meta.json` | Bundle PCA/scaler, urutan fitur input, dan metadata; penyimpanan joblib bersifat opsional dan bisa gagal |

Sebagian artefak mempunyai versi nama berawalan fase/aplikasi dan alias pendek. Contoh: `phase12_http_selected_features.json` dan `selected_features.json`. Gunakan satu versi yang konsisten dari run yang sama; periksa `manifest.json`/`summary.json` untuk rujukan aktual.

### 5.2 Contoh lokasi dataset dan fitur terpilih

Jika `selected_apps = ["http", "tls"]`, hasil yang dicari tim lain adalah:

```text
work_test/apps/
├── http/outputs/
│   ├── phase8/
│   │   ├── train.csv
│   │   ├── test.csv
│   │   ├── schema.json
│   │   └── feature_roles.json
│   ├── phase11/
│   │   ├── modeling_features.txt
│   │   └── modeling_manifest.json
│   └── phase12/
│       ├── selected_features.json
│       ├── feature_sets.json
│       ├── mi_ranking.csv
│       ├── rfe_ranking.csv
│       ├── pca_meta.json
│       └── phase12_http_pca_scaler.joblib  # Jika berhasil disimpan
└── tls/outputs/
    └── ...                               # Struktur yang sama untuk TLS
```

Ini adalah lokasi yang akan digunakan source, bukan pernyataan bahwa dataset sudah tersedia. Keberadaan hasil perlu diperiksa setelah run selesai. Jika `internal_work_root` diubah, ganti awalan `work_test/` sesuai konfigurasi. Format/kompresi ekspor yang diubah juga mengubah ekstensi dataset.

### 5.3 Cara tim lain memakai hasil MI/RFE

1. Ambil `phase8/train.csv` dan `phase8/test.csv` dari aplikasi dan run yang sama.
2. Baca `target_column` dalam `phase12/selected_features.json`; default saat ini `Target_refined`.
3. Pilih daftar pada key `MI` atau `RFE`. Nama dan urutannya menjadi kolom `X_train` dan `X_test`. Ambil kolom target secara terpisah sebagai `y_train` dan `y_test`.
4. Cocokkan daftar tersebut dengan kontrak fase 11 dan kolom dataset. Hentikan jika ada kolom terpilih yang hilang atau artefak tidak cocok; jangan diam-diam mengganti daftar fitur.
5. Jika training membutuhkan imputasi, scaling, atau transformasi tambahan, fit hanya pada train dan gunakan hasil fit yang sama pada test.

**Fase 12 tidak mengekspor dataset hasil subset MI/RFE.** Dataset utama tetap di fase 8; tim penerima melakukan pemilihan kolom memakai JSON. Jangan mengirim `visualization_sample.csv` atau `corr_leak_sample.csv` sebagai pengganti dataset penuh. Jangan memakai seluruh kolom CSV sebagai predictor: ekspor dapat memuat target, identifier, atau kolom audit yang tidak diizinkan untuk modeling.

Seleksi fase 12 memakai sampel train dan tidak memakai test untuk memilih fitur. `recommended_default="MI"` adalah rekomendasi yang ditulis source, bukan bukti bahwa MI pasti terbaik untuk setiap aplikasi.

### 5.4 PCA memerlukan perlakuan berbeda

MI/RFE memilih nama fitur asli. PCA membentuk komponen baru dari sejumlah kolom input. Key `PCA_feature_columns` dan `feature_sets.json` bagian PCA menjelaskan **fitur input**, bukan daftar kolom komponen PCA yang sudah ada di CSV fase 8.

Untuk memakai transformasi PCA yang sama, tim penerima memerlukan objek PCA/scaler yang telah di-fit, urutan kolom input yang sama, dan penanganan numeric/missing/nonfinite yang sesuai source. Baca metadata dan periksa isi bundle joblib; JSON saja tidak menyimpan seluruh transformasi terlatih. Jika bundle tidak berhasil disimpan atau tidak sesuai, transformasi yang identik belum dapat dijamin; lakukan fitting ulang hanya pada train dan dokumentasikan sebagai fitting ulang.

Fase 12 juga tidak mengekspor train/test yang sudah ditransformasi menjadi komponen PCA.

### 5.5 Paket serah terima yang disarankan

Untuk tim penerima, salin **`phase8/`, `phase11/`, dan `phase12/`** dari run yang sama. Dataset fase 8 berpotensi besar; bila membatasi ukuran paket, pertahankan minimal train/test, schema, feature roles, ringkasan split/ekspor, kontrak modeling, daftar seleksi, ranking, dan ringkasan seleksi pada tabel di atas.

Karena fokus penelitian adalah extraction dan engineering, sertakan juga **`phase5/`, `phase6/`, `phase7/`, dan `phase10/`** sebagai jejak definisi fitur, formula, cleaning, dan alasan fitur dibuang. Bila perlu menelusuri pembentukan label, sertakan policy/ringkasan fase 3–4 yang relevan.

Tambahkan catatan singkat dalam paket: aplikasi, identitas dataset/run, versi source/config yang dipakai, nama target, strategi split, jumlah baris tiap split, metode seleksi, serta jumlah fitur aktual. Periksa status, readiness, warning, dan apakah daftar seleksi tidak kosong sebelum menyerahkan. Jangan memakai artefak dari run berbeda hanya karena nama filenya sama.

Untuk menghasilkan keluaran extraction → engineering → selection tanpa training, aktifkan fase 1–12 dan matikan 13–14 untuk run khusus tersebut. Default proyek tetap seluruh fase aktif. Tim lain tidak perlu menjalankan training milik pipeline untuk memakai dataset dan daftar fitur hasil seleksi.

## 6. Urutan belajar yang disarankan

1. Baca `src/main.py` untuk memahami launcher dan pengecekan awal.
2. Baca `create_default_large_config()` pada `src/cbr/config.py` untuk mengenali input, aplikasi, fase, dan batas sampel.
3. Baca `run_pipeline()`, `run_app_pipeline()`, dan `_run_phase()` pada `src/cbr/pipeline.py` untuk memahami kontrol eksekusi.
4. Pelajari fase 3–8 untuk memahami pembentukan label, fitur, dan dataset.
5. Pelajari fase 11–14 untuk memahami kontrak modeling, seleksi fitur, training, dan evaluasi.
6. Cocokkan source dengan artefak run yang sedang dibahas. Dokumentasi tambahan: [overview](docs/overview.md), [teknis](docs/technical.md), [nonteknis](docs/non-technical.md), dan [setup Windows](HOW_TO_RUN.md).

## 7. src/scripts/ — kegunaan setiap script

Folder ini berada di **`src/scripts/`**, bukan `/scripts` di root. Sebagian script merupakan utilitas mandiri atau eksperimen lama dengan path yang ditulis langsung di source. Periksa input/output dan pengaturan pada script sebelum menjalankannya. Script `.js` memakai Node.js.

### Menyiapkan dan memeriksa data

| Script relatif terhadap `src/scripts/` | Kegunaan | Yang perlu diperiksa/diubah |
| --- | --- | --- |
| `split_by_port/split_eve_by_app.py` | Memisahkan EVE JSONL ke aplikasi terpilih secara incremental sebelum pipeline | Pengaturan/argumen raw input, aplikasi, output; port fallback pada `config/ports.txt` |
| `split_by_app/rebuild_split_summary_from_existing_apps.py` | Membangun ulang `split_summary.json` dari file aplikasi yang sudah ada tanpa split ulang; membuat backup summary lama | Folder input file `eve_<app>.jsonl` |
| `chunking_json/extract_json_lines.js` | Mengambil N baris pertama dari file besar untuk contoh data; bukan random sample | Argumen input, output, jumlah baris |
| `inspect_raw/inspect_raw.js` | Memeriksa fitur/path, target, serta statistik sampel JSONL; menghasilkan `inspect_result.txt` | Input, headN, randN, nama target, dan flattenDepth |
| `inspect_raw/inspect_raw.py` | File kosong saat ini | Belum ada implementasi Python |
| `scan_json_paths/scan_json_paths.py` | Mendaftar dotted key paths JSONL, termasuk nested field | `--jsonl`, `--max-lines`, `--out`; `--max-lines 0` untuk seluruh file |
| `profile_eve_core/profile_eve_core.py` | Memprofilkan `app_proto`, `event_type`, dan alert pada raw EVE; mendukung checkpoint | Konstanta `RAW_EVE`, direktori output, pengaturan checkpoint |
| `split_by_port_strictrule/split_eve_by_app_strictrule.py` | Membandingkan/reklasifikasi HTTP/TLS memakai aturan ketat, termasuk kelompok associated, conflict, dan unknown | `INPUT_MODE`, `RAW_EVE`, `OUTPUT_DIR`, `WRITE_JSONL`; default tidak menulis JSONL baru |

Contoh mengambil data kecil untuk inspeksi:

```powershell
node src/scripts/chunking_json/extract_json_lines.js E:/eve.json data/eve_sample.jsonl 100000
```

### Dataset, resource, dan review fitur

| Script relatif terhadap `src/scripts/` | Kegunaan | Yang perlu diperiksa/diubah |
| --- | --- | --- |
| `check_label/check_label.py` | Menyediakan fungsi `check_label_distribution()` untuk menghitung jumlah dan persentase label pada DataFrame | Kolom label default `Target`; panggil fungsi dari kode yang memuat DataFrame |
| `sample_size/sample_size.py` | Mengestimasi pemakaian memori per baris dan perkiraan kapasitas sampel berdasarkan asumsi RAM/headroom | Path CSV hardcoded, jumlah baris sampel, asumsi RAM; hasil hanya perkiraan |
| `make_medium/make_medium.py` | Membentuk subset medium dari ekspor modeling dengan target jumlah train/test dan kelas | `BASE_DIR`, `TRAIN_ROWS`, `TEST_ROWS`, dan target per kelas; memakai layout hasil lama |
| `build_dataset_release/build_dataset.py` | Menggabungkan train/test fase 8 ke paket rilis HTTP/TLS terkompresi beserta metadata kompresi | Lokasi artefak fase 8 dan tujuan rilis; tidak menjalankan preprocessing atau relabeling ulang |
| `feature_review/check_counter_dependencies.py` | Audit dependensi counter dari source dan manifest/daftar fitur | Lokasi source/artefak yang dibaca melalui helper; bukan koreksi dataset |
| `feature_review/compare_feature_sets.py` | Eksperimen BASIC → ENGINEERED → MI/RFE dengan DT/RFC menggunakan baris train/test yang sama | Konstanta sampel/cache dan lokasi CSV; ini eksperimen baru, bukan pengganti hasil lama |
| `feature_review/review_common.py` | Helper bersama untuk script review fitur | Dipakai oleh dua script di atas; simpan bersama keduanya |

Panduan review fitur: [src/scripts/feature_review/README.txt](src/scripts/feature_review/README.txt). Review dependensi atau perbandingan fitur tidak otomatis memperbaiki counter pada dataset yang sudah diekspor.

### Pembuatan laporan PDF

`src/scripts/generate_pdf/` membaca artefak yang sudah dihasilkan. Entry point-nya `generate_pdf.py`; module lainnya mendukung penyusunan laporan.

| File di `src/scripts/generate_pdf/` | Kegunaan |
| --- | --- |
| `generate_pdf.py` | Mengatur pemuatan konteks, penyusunan bagian laporan, dan penulisan PDF; dipanggil otomatis setelah pipeline sukses jika diizinkan |
| `context.py` | Memuat/menyiapkan konteks artefak dan helper format nilai |
| `style.py` | Mendefinisikan gaya, tabel, gambar, dan komponen tata letak PDF |
| `_title/main.py` | Menyusun bagian judul/pembuka laporan |
| `phases/_genpdf_common.py` | Helper bersama untuk membaca dan menyajikan ringkasan fase |
| `phases/genpdf_1.py` | Bagian laporan gabungan fase 1 dan 2 |
| `phases/genpdf_2.py` | Mengembalikan bagian kosong karena fase 2 digabung ke bagian fase 1 |
| `phases/genpdf_3.py` | Bagian laporan analisis probing |
| `phases/genpdf_4.py` | Bagian laporan label refinement |
| `phases/genpdf_5.py` | Bagian laporan fitur dasar |
| `phases/genpdf_6.py` | Bagian laporan computed features |
| `phases/genpdf_7.py` | Bagian laporan cleaning dan kebijakan fitur |
| `phases/genpdf_8.py` | Bagian laporan ekspor dataset |
| `phases/genpdf_9.py` | Bagian laporan visualisasi |
| `phases/genpdf_10.py` | Bagian laporan korelasi dan leakage |
| `phases/genpdf_11.py` | Bagian laporan kesiapan modeling |
| `phases/genpdf_12.py` | Bagian laporan seleksi fitur |
| `phases/genpdf_13.py` | Bagian laporan training/perbandingan model |
| `phases/genpdf_14.py` | Bagian laporan evaluasi lanjutan |
| `__init__.py`, `phases/__init__.py` | Penanda/package initializer Python |

File `PATCH_NOTES.txt` memuat catatan perubahan generator; bukan script yang dijalankan. Script pembentuk bagian PDF tidak menjalankan ulang fase pipeline.

## 8. audits/ dan tools/

Kedua folder ini disimpan untuk **kebutuhan audit dan pemeriksaan hasil penelitian**. Tidak perlu dijalankan untuk alur normal `main.py`.

| Folder | Kegunaan dalam kebutuhan audit |
| --- | --- |
| `audits/semtup/` | Memeriksa profil fitur, korelasi, alur fitur, dan probing; panduan ada di [README audit](audits/semtup/README.md) |
| `audits/dataset/` | Audit dataset HTTP/TLS dan konsistensi hasil pemisahan |
| `tools/finalization/` | Membantu penyusunan/pemeriksaan schema akhir |
| `tools/research_figures/` | Membuat grafik dari artefak untuk pemeriksaan dan penyajian hasil |

Tools tersebut dijalankan terpisah sesuai kebutuhan audit. Generator PDF otomatis milik pipeline berada di `src/scripts/generate_pdf/` dan berbeda dari generator grafik pada `tools/`.
