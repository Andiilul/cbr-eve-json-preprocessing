# CBR EVE JSON Preprocessing

Pipeline pengolahan log Suricata EVE JSONL untuk ekstraksi fitur, rekayasa fitur, seleksi fitur, pelatihan model, dan evaluasi.

Implementasi ini dioptimalkan untuk dataset Suricata EVE yang digunakan pada pengembangan awal. Dukungan label eksternal tersedia melalui konfigurasi `existing_labels`, dengan batasan format yang dijelaskan pada bagian [Konfigurasi label](#konfigurasi-label). Kompatibilitas dengan dataset lain harus diverifikasi menggunakan sampel data yang representatif.

## Struktur proyek

```text
.
├── src/
│   ├── main.py
│   ├── cbr/
│   │   ├── config.py
│   │   ├── labeling.py
│   │   ├── pipeline.py
│   │   └── phases/
│   └── scripts/
├── config/
├── docs/
├── audits/
├── tools/
├── tests/
├── requirements.txt
└── HOW_TO_RUN.md
```

| Lokasi | Fungsi |
| --- | --- |
| `src/main.py` | Entry point pipeline |
| `src/cbr/config.py` | Konfigurasi aplikasi, penyimpanan, label, fase, sampling, dan model |
| `src/cbr/labeling.py` | Pembacaan label yang tersedia dan pengaturan fitur probing opsional |
| `src/cbr/pipeline.py` | Orkestrasi aplikasi, fase, status, metrik, dan laporan |
| `src/cbr/phases/` | Implementasi fase 1–14 |
| `src/scripts/` | Utilitas persiapan data, analisis, dan pelaporan |
| `config/ports.txt` | Port fallback untuk pemisahan aplikasi |
| `docs/` | Dokumentasi tambahan |

## Instalasi dan eksekusi

Launcher memerlukan Python **3.10 atau lebih baru**. Jalankan perintah dari root proyek.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Konfigurasi run berada pada fungsi **`create_default_large_config()`** dalam [src/cbr/config.py](src/cbr/config.py). Setelah konfigurasi dan input disiapkan:

```powershell
.\.venv\Scripts\python.exe src/main.py
```

Launcher membaca konfigurasi dari source. Argumen `--input-file`, `--sample-size`, dan `--help` tidak diproses oleh `main.py` saat ini. Versi dependency belum dikunci; kompatibilitas environment perlu diverifikasi sebelum pemrosesan skala besar.

## Input

Input pipeline berupa **Suricata EVE JSONL yang telah dipisahkan berdasarkan aplikasi**. Pemisahan raw EVE dilakukan oleh utilitas terpisah dan tidak dipanggil otomatis oleh `main.py`.

Struktur default untuk aplikasi SSH:

```text
data/eve_json/
├── eve_ssh.jsonl
└── split_summary.json
```

Nama file mengikuti pola `eve_<app>.jsonl`, dengan aplikasi yang didukung: `http`, `tls`, `dns`, dan `ssh`. Summary pra-pipeline digunakan untuk profiling/validasi sesuai konfigurasi. File input aplikasi tetap diperiksa saat hanya fase akhir yang diaktifkan.

## Alur pipeline

```mermaid
flowchart TD
    A[main.py] --> B[Validasi Python dan dependency]
    B --> C[Baca dan tampilkan konfigurasi]
    C --> D[Validasi input dan siapkan direktori]
    D --> E[Proses satu aplikasi]
    E --> F[Siapkan input dan konteks aplikasi]
    F --> G[Periksa fase 1 sampai 14]
    G --> H{Fase aktif?}
    H -->|Ya| I[Jalankan fase dan simpan status]
    H -->|Tidak| J[Catat skipped]
    I --> K{Fase berikutnya?}
    J --> K
    K -->|Ada| G
    K -->|Tidak| L[Arsip opsional dan ringkasan aplikasi]
    L --> M{Aplikasi berikutnya?}
    M -->|Ada| E
    M -->|Tidak| N[Tulis metrik dan ringkasan run]
    N --> O[Generate PDF jika diaktifkan]
    O --> P[Selesai]
```

| Fase | Fungsi | Keluaran utama | Default run |
| --- | --- | --- | --- |
| 1 | Profiling awal | Ringkasan input | Aktif |
| 2 | Validasi aplikasi | Ringkasan kesesuaian input | Aktif |
| 3 | Analisis probing | Agregat perilaku, indeks alert, dan suspicious windows | **Nonaktif** |
| 4 | Label refinement | Policy dan key refinement | **Nonaktif** |
| 5 | Definisi fitur dasar | Manifest, schema, dan preview | Aktif |
| 6 | Definisi fitur turunan | Formula dan schema computed features | Aktif |
| 7 | Cleaning dan kebijakan fitur | Policy, daftar drop, dan kandidat predictor | Aktif |
| 8 | Materialisasi dataset | Dataset train/test, schema, sampel, dan ringkasan ekspor | Aktif |
| 9 | Visualisasi | Grafik ringkasan | Aktif |
| 10 | Korelasi dan leakage | Analisis korelasi dan kebijakan predictor | Aktif |
| 11 | Persiapan modeling | Kontrak fitur dan validasi train/test | Aktif |
| 12 | Seleksi fitur | MI, RFE, dan metadata PCA | Aktif |
| 13 | Pelatihan model | Hasil training dan perbandingan model | Aktif |
| 14 | Evaluasi lanjutan | Evaluasi akhir dan artefak model terbaik | Aktif |

Fase 5–7 mendefinisikan manifest, formula, dan policy. Penerapannya ke seluruh record dilakukan pada fase 8. Fase 11 memvalidasi ekspor yang tersedia dan tidak melakukan split ulang raw data.

Aplikasi diproses secara berurutan. Exception pada fase menghentikan run dan diteruskan setelah pencatatan status yang tersedia. Kegagalan setup awal dapat terjadi sebelum log kegagalan lengkap dibuat. Status pembuatan PDF dicatat terpisah dari status pemrosesan pipeline.

## Konfigurasi run

Nilai berikut ditetapkan dalam `create_default_large_config()`. Nilai default pada deklarasi dataclass dapat berbeda dari konfigurasi run yang dibuat fungsi tersebut.

### Aplikasi dan penyimpanan

| Parameter | Default run | Fungsi |
| --- | --- | --- |
| `selected_apps` | `["ssh"]` | Urutan aplikasi yang diproses |
| `split_app_dir` | `project_root / "data" / "eve_json"` | Direktori input hasil pemisahan aplikasi |
| `prepipeline_summary` | `split_app_dir / "split_summary.json"` | Summary pra-pipeline |
| `internal_work_root` | `project_root / "work_test"` | Direktori kerja dan artefak fase |
| `archive_output_dir` | `project_root / "outputs_test"` | Direktori metrik, log, laporan, dan arsip opsional |
| `copy_app_to_internal_before_run` | `False` | Menyalin input ke direktori kerja sebelum pemrosesan |
| `archive_app_outputs_after_app` | `False` | Mengarsipkan artefak setelah aplikasi selesai |
| `cleanup_internal_after_app` | `False` | Membersihkan direktori kerja setelah pengarsipan berhasil |

Contoh pemrosesan HTTP dan TLS:

```python
selected_apps = ["http", "tls"]
split_app_dir = Path(r"E:\dataset\eve_json")
prepipeline_summary = split_app_dir / "split_summary.json"
```

Gunakan direktori kerja dan output terpisah untuk dataset atau konfigurasi eksperimen berbeda. Perubahan label, split, atau definisi fitur memerlukan pembentukan ulang dataset dan artefak turunannya.

### Pemilihan fase

Pengaturan berada pada blok `PhaseToggles(...)` dalam factory konfigurasi.

| Skenario | Fase aktif | Ketentuan |
| --- | --- | --- |
| Default | 1–2 dan 5–14 | Tanpa probing dan refinement |
| Ekstraksi dan engineering sampai ekspor | 1–2 dan 5–8 | Menghasilkan dataset tanpa seleksi/training |
| Pemrosesan sampai seleksi fitur | 1–2 dan 5–12 | `phase13=False`, `phase14=False` |
| Alur lama dengan probing/refinement | 1–14 | `alert_refinement`, `phase3=True`, `phase4=True` |
| Training dan evaluasi ulang | 13–14 | Dataset serta kontrak fase 11 dan hasil fase 12 yang konsisten |
| Evaluasi akhir ulang | 14 | Hasil training dan artefak pendukung yang sesuai |

Fase yang dinonaktifkan dicatat sebagai `skipped`. Mengaktifkan fase akhir tidak menjalankan ulang prasyarat secara otomatis. Keberadaan direktori fase tidak membuktikan bahwa fase tersebut berhasil.

### Konfigurasi label

| Mode | Sumber target | Ketentuan |
| --- | --- | --- |
| `alert_refinement` | Aturan alert, ditambah refinement jika fase 4 aktif | Default; fase 4 nonaktif berarti tidak ada refinement |
| `existing_labels` | Field label yang sudah tersedia pada record input | Nama field dan pemetaan wajib ditentukan; fase 4 harus nonaktif |

**Alur dataset lama.** Pipeline awal tidak menggunakan field label siap pakai dari proses pengumpulan honeypot sebagai target training. Label dasar dibentuk dari `event_type=alert` atau bukti alert valid menjadi `Target_alert`. Jika probing dan refinement diaktifkan, fase 3 menyediakan bukti perilaku, fase 4 membentuk policy/key, dan fase 8 menerapkannya menjadi **`Target_refined`**, yaitu target training default.

Dengan **fase 3–4 nonaktif pada konfigurasi default saat ini**, policy refinement tidak diterapkan dan `Target_refined` mengikuti label dasar alert. Nama kolom tersebut tidak membuktikan bahwa refinement telah dilakukan. Label hasil aturan pipeline merupakan target operasional, bukan ground truth independen.

Konfigurasi default:

```python
labeling = LabelingConfig(
    mode="alert_refinement",
    input_field="",
    value_map={"0": 0, "1": 1},
    include_probing_features=True,
)
```

`include_probing_features=True` hanya menyertakan agregat jika fase 3 juga aktif. Dengan fase 3 nonaktif, fitur agregat tidak dimasukkan ke manifest dan ekspor.

Untuk label yang sudah tersedia pada dataset:

```python
labeling = LabelingConfig(
    mode="existing_labels",
    input_field="metadata.label",
    value_map={"benign": 0, "attack": 1},
    include_probing_features=False,
)
```

`metadata.label` dan nilai pemetaannya adalah contoh konfigurasi. Nama field serta arti label harus sesuai data aktual; traffic honeypot tidak otomatis diasumsikan seluruhnya berlabel positif.

Ketentuan mode `existing_labels`:

- Input tetap EVE JSONL. `input_field` dapat berupa key langsung atau dotted path seperti `metadata.label`. Literal key diprioritaskan jika key langsung dan nested path sama-sama tersedia.
- `value_map` memetakan nilai eksplisit ke integer `0` (benign) atau `1` (malicious/attack). Pencocokan mengabaikan kapitalisasi dan spasi tepi. Boolean memerlukan pemetaan `"false"`/`"true"` yang sesuai.
- Label hilang, null, bertipe tidak valid, atau tidak terpetakan menyebabkan error dengan nomor baris. Ekspor parsial dari run gagal tidak digunakan sebagai dataset final.
- `phase4=False` wajib. Agregat perilaku masih dapat digunakan dengan `phase3=True` dan `include_probing_features=True` tanpa mengubah label yang tersedia.
- `Target` dan `Target_refined` memuat label hasil pemetaan. `Target_refined` berfungsi sebagai alias kompatibilitas; tidak dilakukan refinement. `Target_alert` tetap merupakan kolom audit dan tidak digunakan sebagai target pada mode ini.
- Fase 8 mengabaikan lookup probing yang dinonaktifkan serta refinement keys yang tidak digunakan. Sumber label dan pengaturannya dicatat dalam metadata ekspor.

CSV/Parquet, label pada file terpisah, label berbasis folder, dan pencocokan label melalui waktu/flow belum didukung oleh pembaca label ini. Dukungan format tersebut memerlukan adapter setelah struktur data diketahui. Label tambahan juga harus dipertahankan oleh tahap persiapan/split input.

Ringkasan awal dan beberapa bagian laporan masih berorientasi alert. Distribusi target dan metadata fase 8 menjadi acuan kelas dataset pada mode `existing_labels`; laporan perlu ditinjau sebelum digunakan untuk dataset dengan sumber label berbeda.

### Sampling, seleksi fitur, dan model

| Parameter | Fungsi |
| --- | --- |
| `visualization_sample_rows` | Batas sampel visualisasi |
| `corr_leak_sample_rows` | Batas sampel korelasi/leakage |
| `fs_sample_rows`, `fs_per_class_rows` | Target sampel seleksi fitur dan jumlah per kelas |
| `mi_max_rows`, `rfe_max_rows`, `pca_max_rows` | Batas tambahan per metode seleksi |
| `fs_top_k` | Target jumlah fitur terpilih |
| `pca_default_n_components` | Pengaturan komponen PCA |
| `modeling_train_rows`, `modeling_train_per_class_rows` | Target sampel training |
| `modeling_natural_test_min_rows`, `modeling_natural_test_max_rows` | Ukuran natural holdout |
| `modeling_balanced_test_rows`, `modeling_balanced_test_per_class_rows` | Ukuran balanced holdout |
| `modeling_test_rows` | Parameter holdout yang perlu dijaga konsisten; factory mengisinya dari balanced-test rows |
| `read_chunksize`, `evaluation_chunk_rows` | Ukuran pemrosesan bertahap |

Untuk balanced sampling, jumlah total dan per kelas harus konsisten. Jumlah aktual bergantung pada data dan implementasi fase. Pengurangan sampel modeling tidak menghilangkan kebutuhan pemindaian input pada fase preprocessing.

Model dan metode seleksi diatur pada `ModelingConfig(...)`:

```python
methods=["MI", "RFE", "PCA"],
models=["DT", "RFC", "LSVC", "XGB"],
```

MI/RFE memilih fitur asli; PCA membentuk komponen transformasi. Model yang tersedia pada konfigurasi tersebut adalah decision tree, random forest, linear SVC, dan XGBoost.

### Split dan target

Default `SplitConfig` menggunakan `target_column="Target_refined"`, `strategy="group_hash"`, rasio train/test `0.8/0.2`, dan seed `42`. Group key menggabungkan aplikasi, window waktu, dan source IP. Strategi ini tidak menjamin source IP eksklusif antar-split pada window berbeda.

Target, identifier, bukti alert/refinement, serta kolom audit yang dilarang oleh feature policy tidak digunakan sebagai predictor. Kebijakan predictor diterapkan sebelum seleksi fitur dan training.

### Laporan PDF

Laporan otomatis dicoba setelah pipeline berhasil. Untuk menonaktifkannya pada satu sesi PowerShell:

```powershell
$env:CBR_DISABLE_AUTO_PDF = "1"
.\.venv\Scripts\python.exe src/main.py
Remove-Item Env:CBR_DISABLE_AUTO_PDF
```

## Keluaran

Path berikut relatif terhadap root proyek dan mengikuti konfigurasi default. `<app>` diganti dengan aplikasi yang diproses.

| Keluaran | Lokasi | Isi |
| --- | --- | --- |
| Dataset preprocessing | `work_test/apps/<app>/outputs/phase8/train.csv` dan `test.csv` | Dataset fitur dan label; default CSV tanpa kompresi |
| Schema ekspor | `phase8/schema.json`, `phase8/feature_roles.json` | Struktur dan peran kolom |
| Metadata ekspor/split | `phase8/export_summary.json`, `split_summary.json`, `manifest.json` | Jumlah baris, sumber label, pembagian data, dan referensi artefak |
| Definisi fitur dasar | `phase5/feature_manifest.json`, `base_feature_schema.json` | Fitur ekstraksi, agregat yang tersedia, dan metadata fitur |
| Formula engineering | `phase6/computed_feature_rules.json`, `computed_feature_schema.json` | Formula dan schema fitur turunan |
| Policy cleaning | `phase7/cleaning_policy.json`, `leakage_drop_list.json`, `training_feature_list.json` | Aturan cleaning dan kandidat predictor |
| Kontrak modeling | `phase11/modeling_features.txt`, `modeling_manifest.json` | Predictor yang disetujui dan metadata input modeling |
| Feature set terpilih | `phase12/selected_features.json`, `feature_sets.json` | MI, RFE, irisan/gabungan MI–RFE, dan keterangan PCA |
| Ranking fitur | `phase12/mi_ranking.csv`, `rfe_ranking.csv` | Skor dan ranking seleksi |
| Metadata seleksi | `phase12/summary.json`, `sample_class_summary.csv` | Status, sampel, jumlah fitur, dan warning |
| Artefak PCA opsional | `phase12/phase12_<app>_pca_scaler.joblib`, `pca_meta.json` | Objek transformasi, urutan kolom, dan metadata |

Selain baris pertama, path `phaseN/...` pada tabel mengacu ke `work_test/apps/<app>/outputs/`. Sebagian file memiliki nama berawalan fase/aplikasi serta alias pendek. Referensi aktual tersedia dalam manifest/summary run.

Keluaran global:

```text
outputs_test/
├── metrics_json/
├── _run_logs/
│   ├── pipeline_summary.json
│   └── pdf_report_status.json
└── reports/
```

Artefak detail tetap berada di direktori kerja ketika `archive_app_outputs_after_app=False`. Perubahan format, kompresi, dan direktori penyimpanan mengubah lokasi atau ekstensi aktual. Semua artefak yang digunakan bersama harus berasal dari dataset, aplikasi, konfigurasi, dan run yang konsisten.

### Penggunaan hasil seleksi

**MI/RFE:** fase 12 menyimpan daftar fitur, bukan CSV baru yang hanya berisi fitur terpilih. Gunakan dataset fase 8 dan pilih kolom berdasarkan key `MI` atau `RFE` pada `selected_features.json`, dengan urutan yang sama pada train/test. Kolom target diambil terpisah. Seluruh fitur harus cocok dengan kontrak fase 11 dan schema ekspor. Seleksi dilakukan pada sampel train; imputasi/scaling tambahan juga di-fit hanya pada train.

**PCA:** daftar `PCA_feature_columns` merupakan fitur input, bukan kolom komponen yang sudah tersedia di CSV. Penggunaan transformasi identik memerlukan objek PCA/scaler terlatih, urutan kolom, dan penanganan nilai yang sesuai source. Penyimpanan joblib bersifat opsional dan dapat gagal; metadata JSON saja tidak cukup untuk merekonstruksi transformasi terlatih. Fase 12 tidak mengekspor train/test hasil transformasi PCA.

`visualization_sample.csv` dan `corr_leak_sample.csv` merupakan sampel analisis, bukan pengganti dataset train/test penuh. Rekomendasi metode yang dicatat source tidak membuktikan metode tersebut terbaik untuk setiap dataset.

## Referensi src/scripts/

Utilitas berikut dijalankan terpisah, kecuali generator PDF yang dapat dipanggil otomatis oleh pipeline. Beberapa utilitas memakai path atau layout eksperimen lama yang perlu disesuaikan. Script JavaScript memerlukan Node.js.

| Script | Fungsi dan pengaturan utama |
| --- | --- |
| `split_by_port/split_eve_by_app.py` | Pemisahan aplikasi secara incremental; periksa raw input, aplikasi, output, dan port fallback |
| `split_by_app/rebuild_split_summary_from_existing_apps.py` | Membangun ulang summary dari input aplikasi yang tersedia tanpa split ulang; summary lama dicadangkan |
| `chunking_json/extract_json_lines.js` | Mengambil N baris pertama; argumen input, output, dan jumlah baris; bukan random sampling |
| `inspect_raw/inspect_raw.js` | Inspeksi fitur, target, dan sampel JSONL; input, headN, randN, target, flattenDepth |
| `inspect_raw/inspect_raw.py` | File kosong; belum memiliki implementasi |
| `scan_json_paths/scan_json_paths.py` | Inventarisasi dotted key paths; `--jsonl`, `--max-lines`, `--out`; nilai 0 pada max-lines memindai seluruh file |
| `profile_eve_core/profile_eve_core.py` | Profil `app_proto`, `event_type`, dan alert dengan checkpoint; periksa `RAW_EVE` dan lokasi output |
| `split_by_port_strictrule/split_eve_by_app_strictrule.py` | Reklasifikasi/perbandingan aturan HTTP/TLS; `INPUT_MODE`, `RAW_EVE`, `OUTPUT_DIR`, `WRITE_JSONL` |
| `check_label/check_label.py` | Fungsi distribusi kelas pada DataFrame; default kolom `Target` |
| `sample_size/sample_size.py` | Estimasi memori per baris dan kapasitas sampel; path CSV dan asumsi RAM ditetapkan pada source |
| `make_medium/make_medium.py` | Subset train/test balanced pada layout lama; `BASE_DIR`, jumlah baris, dan kuota kelas |
| `build_dataset_release/build_dataset.py` | Penggabungan ekspor train/test fase 8 ke rilis HTTP/TLS terkompresi beserta metadata |
| `feature_review/check_counter_dependencies.py` | Audit dependensi counter pada source dan manifest fitur |
| `feature_review/compare_feature_sets.py` | Perbandingan BASIC, ENGINEERED, MI, dan RFE menggunakan DT/RFC pada sampel yang sama |
| `feature_review/review_common.py` | Helper bersama utilitas review fitur |

Review dependensi dan perbandingan fitur tidak otomatis mengoreksi nilai counter pada dataset. Rincian tersedia pada [panduan review fitur](src/scripts/feature_review/README.txt).

### Generator PDF

File berikut berada di `src/scripts/generate_pdf/`.

| File | Fungsi |
| --- | --- |
| `generate_pdf.py` | Entry point penyusunan laporan dari artefak pipeline |
| `context.py` | Pemuatan konteks dan format nilai |
| `style.py` | Tata letak, tabel, gambar, dan komponen laporan |
| `_title/main.py` | Bagian judul/pembuka |
| `phases/_genpdf_common.py` | Helper pembacaan dan penyajian ringkasan fase |
| `phases/genpdf_1.py` | Bagian gabungan profiling dan validasi fase 1–2 |
| `phases/genpdf_2.py` | Bagian kosong karena fase 2 digabung pada bagian fase 1 |
| `phases/genpdf_3.py` | Analisis probing |
| `phases/genpdf_4.py` | Label refinement |
| `phases/genpdf_5.py` | Fitur dasar |
| `phases/genpdf_6.py` | Computed features |
| `phases/genpdf_7.py` | Cleaning dan kebijakan fitur |
| `phases/genpdf_8.py` | Ekspor dataset |
| `phases/genpdf_9.py` | Visualisasi |
| `phases/genpdf_10.py` | Korelasi dan leakage |
| `phases/genpdf_11.py` | Kesiapan modeling |
| `phases/genpdf_12.py` | Seleksi fitur |
| `phases/genpdf_13.py` | Training dan perbandingan model |
| `phases/genpdf_14.py` | Evaluasi lanjutan |
| `__init__.py`, `phases/__init__.py` | Inisialisasi package Python |

`PATCH_NOTES.txt` berisi catatan perubahan. Modul penyusun bagian laporan tidak menjalankan ulang fase pipeline.

## Pengujian

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_label_modes.py -v
```

Pengujian mencakup konfigurasi default, pemetaan/validasi label, pemeliharaan label input, pengabaian lookup yang dinonaktifkan, schema tanpa probing, serta alur sintetis hingga seleksi MI/RFE. Pengujian ini tidak menggantikan validasi pada dataset aktual.

## Dokumentasi tambahan

- [Setup Windows](HOW_TO_RUN.md)
- [Overview](docs/overview.md)
- [Dokumentasi teknis](docs/technical.md)
- [Dokumentasi nonteknis](docs/non-technical.md)

## Audit dan tools

Folder berikut digunakan untuk kebutuhan audit dan pemeriksaan hasil; tidak wajib dijalankan pada alur normal `main.py`.

| Folder | Fungsi |
| --- | --- |
| `audits/semtup/` | Audit profil fitur, korelasi, alur fitur, dan probing; lihat [panduan audit](audits/semtup/README.md) |
| `audits/dataset/` | Audit dataset HTTP/TLS dan konsistensi hasil pemisahan |
| `tools/finalization/` | Penyusunan dan pemeriksaan schema akhir |
| `tools/research_figures/` | Visualisasi artefak untuk pemeriksaan dan penyajian hasil |

Generator grafik pada `tools/` terpisah dari generator PDF otomatis pada `src/scripts/generate_pdf/`.
