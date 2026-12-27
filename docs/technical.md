# Dokumentasi Teknis

Dokumen ini menjelaskan implementasi pipeline 14 fase pada `src/main.py`, `src/cbr/config.py`, dan `src/cbr/pipeline.py`. Konfigurasi aktual dari `create_default_large_config()` menjadi acuan perilaku default run.

## Komponen

| Modul | Tanggung jawab |
| --- | --- |
| `src/main.py` | Preflight, pembuatan konfigurasi, pencetakan pengaturan, pemanggilan pipeline |
| `src/cbr/config.py` | Dataclass konfigurasi dan factory run |
| `src/cbr/labeling.py` | Mode label, lookup field, mapping biner, dan status fitur probing |
| `src/cbr/pipeline.py` | Registry/dispatch fase, eksekusi per aplikasi, status, metrik, arsip, laporan |
| `src/cbr/feature_policy.py` | Guard predictor untuk label, identifier, alert, dan refinement evidence |
| `src/cbr/phases/` | Runner fase 1–14 |
| `src/scripts/` | Utilitas terpisah dan generator PDF |

Input berupa EVE JSONL per aplikasi. Split raw EVE adalah tahap eksternal.

## Entry point dan orkestrasi

`main()` menjalankan `_preflight(strict=False)`, membuat konfigurasi, menampilkan pengaturan, lalu memanggil `run_pipeline(cfg)`.

Preflight memeriksa Python minimal 3.10 dan dependency wajib `numpy`, `pandas`, `sklearn`, serta `matplotlib`. Dependency opsional yang hilang ditampilkan sebagai peringatan; kebutuhan paket pada tahap tertentu tetap bergantung pada implementasi fase tersebut.

Launcher tidak memproses argumen CLI untuk input, ukuran sampel, atau toggle fase. Pengaturan run dilakukan melalui factory konfigurasi.

Urutan `run_pipeline()`:

1. Menyiapkan direktori dasar.
2. Menormalisasi aplikasi dan memvalidasi keberadaan input.
3. Memanggil `run_app_pipeline()` untuk setiap aplikasi secara berurutan.
4. Menulis metrik terpusat dan ringkasan run.
5. Mencoba pembuatan PDF setelah run sukses, jika diizinkan.

Urutan per aplikasi:

1. Menyiapkan direktori dan memilih input langsung atau salinan internal.
2. Menulis `app_context.json`.
3. Memeriksa fase 1–14; fase nonaktif menghasilkan status `skipped`.
4. Mengimpor runner fase aktif, memanggilnya, dan mencatat waktu/status/ringkasan.
5. Mengarsipkan hasil jika diaktifkan, menulis `app_status.json`, serta menjalankan cleanup sesuai pengaman.

Exception fase dicatat dan diteruskan; run tidak berlanjut ke aplikasi berikutnya. Setup/validasi sebelum blok penanganan exception dapat berhenti tanpa seluruh log kegagalan. PDF menggunakan subprocess dengan interpreter yang sama; kegagalannya dicatat sebagai status laporan terpisah.

## Default konfigurasi

| Parameter | Nilai factory |
| --- | --- |
| `selected_apps` | `["ssh"]` |
| `phases.phase3`, `phases.phase4` | `False`, `False` |
| Fase lainnya | `True` |
| `labeling.mode` | `alert_refinement` |
| `labeling.input_field` | String kosong; tidak digunakan pada mode default |
| `labeling.value_map` | `{"0": 0, "1": 1}` |
| `labeling.include_probing_features` | `True`; efektif hanya jika fase 3 aktif |
| `split.target_column` | `Target_refined` |
| `split.strategy` | `group_hash` |
| `split.train_ratio`, `split.test_ratio` | `0.8`, `0.2` |
| `split.random_seed` | `42` |
| `split.group_key_columns` | `app`, `window_start`, `src_ip` |
| `export.format`, `export.compression` | `csv`, `None` |
| Copy input, archive-after-app, cleanup | `False` |

Default dataclass tidak selalu sama dengan hasil factory. Pengubahan dataclass saja tidak menggantikan argumen yang ditetapkan eksplisit dalam factory.

## Kontrak label

### alert_refinement

Fase 8 membentuk label dasar positif dari `event_type=alert` atau bukti alert valid. `Target_alert` menyimpan label dasar tersebut. Jika fase 4 aktif, key refinement diproses dengan guard kebijakan dan batas konversi, kemudian diterapkan pada record tanpa bukti alert positif. Bukti alert positif tidak diturunkan oleh refinement keys.

Hasil akhir ditulis ke `Target_refined` dan alias `Target`. `split.target_column` menentukan target yang digunakan kontrak modeling. Pada default fase 4 nonaktif, `Target_refined` mengikuti label dasar dan tidak menunjukkan adanya refinement.

Mekanisme ini dibangun untuk alur dataset lama yang belum memakai field target siap pakai dari pengumpulan honeypot. Label tersebut merupakan label operasional yang dibentuk pipeline.

### existing_labels

`LabelingConfig` menentukan `input_field` dan `value_map`. Lookup mendukung key langsung dan dotted nested path. Key literal memiliki prioritas terhadap nested path dengan nama sama. Nilai dicocokkan setelah `strip()` dan `casefold()`.

Validasi konfigurasi menolak:

- Mode label tidak dikenal.
- `input_field` kosong pada `existing_labels`.
- Mapping kosong, nilai output bukan integer 0/1, atau key mapping yang bertabrakan setelah normalisasi.
- `existing_labels` dengan fase 4 aktif.

Pembacaan record menolak label yang hilang, null, berupa object/list, atau tidak tercakup mapping. Error menyertakan nomor baris JSONL. Nilai boolean memerlukan mapping string `"true"`/`"false"` yang eksplisit. Label multikelas harus dipetakan sesuai desain eksperimen biner.

Fase 8 mempertahankan `Target_alert` sebagai audit, kemudian menulis label input hasil pemetaan ke `Target` dan `Target_refined`. `label_source="existing_labels"` dan `refinement_reason="not_applied_existing_labels"`. `Target_refined` adalah alias kompatibilitas, bukan hasil refinement.

Target fase 8 dibatasi ke `Target`, `Target_refined`, atau `Target_alert`; mode `existing_labels` menolak `Target_alert` sebagai target. Field label input tambahan tidak diekspor otomatis sebagai predictor.

Metadata sumber label disimpan dalam schema/summary fase 8, konteks aplikasi, dan ringkasan pipeline. Diagnostik mode ini tidak menganggap perbedaan terhadap alert sebagai konversi refinement.

### Batas format

Pembaca label menerima record EVE JSONL, bukan CSV/Parquet atau lookup label eksternal. Label berbasis file, folder, interval waktu, atau flow memerlukan adapter yang ditentukan setelah format input tersedia. Missing label tidak ditangani dengan fallback benign atau fallback alert.

Ekspor ditulis secara streaming. Error pada record dapat meninggalkan train/test parsial; hasil run gagal tidak digunakan sebagai dataset final. Output eksperimen berbeda harus memakai direktori terpisah.

## Probing dan dependensi fitur

`probing_features_enabled(cfg)` memerlukan fase 3 aktif dan `include_probing_features=True`.

- Fase 3 menghitung agregat perilaku dan bukti probing/alert.
- Fase 4 menghasilkan policy/key label, bukan predictor baru yang boleh dipakai untuk training.
- Fase 5 mengeluarkan fitur probing dari manifest saat fitur tersebut nonaktif dan menyesuaikan metadata kebutuhan join.
- Fase 6 membentuk formula fitur turunan; formula saat ini tidak bergantung pada agregat probing.
- Fase 7 menyusun policy dan kandidat berdasarkan schema fase 5–6 serta hard leakage guards.
- Fase 8 mengeluarkan kolom probing nonaktif dari schema dan ekspor, serta tidak membaca lookup probing yang dinonaktifkan.
- Refinement keys tidak dibaca pada `existing_labels` atau ketika fase 4 nonaktif.

Menonaktifkan fase 3 mengubah feature set, tetapi tidak otomatis menggagalkan fase 5–7. Menjalankan fase 3 untuk fitur agregat tidak mengharuskan fase 4 aktif. Artefak fase lain yang digunakan ulang tetap harus berasal dari konfigurasi/run yang konsisten.

## Pemetaan fase

Seluruh path `phaseN/` di bawah relatif terhadap `work_test/apps/<app>/outputs/` pada konfigurasi default.

| Fase | Modul dalam `src/cbr/phases/` | Kontrak utama |
| --- | --- | --- |
| 1 | `phase1.py` | Ringkasan awal; memakai summary pra-pipeline jika tersedia |
| 2 | `phase2_app_filter.py` | Validasi/ringkasan aplikasi |
| 3 | `phase3_probing_analysis.py` | Agregat probing, alert index, suspicious windows, summary |
| 4 | `phase4_label_refinement.py` | Policy/key refinement dan diagnostik guard |
| 5 | `phase5_feature_engineering.py` | `feature_manifest.json`, `base_feature_schema.json`, preview |
| 6 | `phase6_computed_features.py` | `computed_feature_rules.json`, `computed_feature_schema.json` |
| 7 | `phase7_cleaning.py` | `cleaning_policy.json`, `leakage_drop_list.json`, `training_feature_list.json` |
| 8 | `phase8_export_dataset.py` | Train/test, schema, peran kolom, sampel, summary dan manifest |
| 9 | `phase9_visualization.py` | Visualisasi artefak/sampel |
| 10 | `phase10_correlation_leakage.py` | Korelasi dan daftar predictor/drop |
| 11 | `phase11_modeling_split.py` | `modeling_manifest.json`, `modeling_features.txt`, readiness |
| 12 | `phase12_fs.py` | MI/RFE, feature sets, metadata dan bundle PCA opsional |
| 13 | `phase13_train.py` | Pelatihan model dan hasil perbandingan |
| 14 | `phase14_advanced_eval.py` | Evaluasi lanjutan dan ringkasan model |

Beberapa artefak ditulis dengan nama berawalan fase/aplikasi serta alias pendek. Manifest dan summary run menjadi rujukan file aktual.

## Ekstraksi, engineering, dan ekspor

Fase 5 mendefinisikan atribut umum, atribut aplikasi, agregat yang tersedia, label/audit, dan placeholder fitur turunan. Fase 6 mendefinisikan formula untuk rate, ratio, log, encoding, interaksi, serta fitur lain yang diimplementasikan. Fase 7 menghasilkan kebijakan; ketiganya tidak mematerialisasikan dataset penuh.

Fase 8 membaca input aplikasi, mengekstrak fitur dasar, menggabungkan lookup yang diizinkan, menetapkan label, menghitung fitur turunan, menerapkan cleaning, menentukan split, dan menulis hasil secara streaming.

Default ekspor adalah `train.csv` dan `test.csv`. Format JSONL/kompresi mengubah ekstensi aktual. Artefak pendukung meliputi:

- `schema.json`, `feature_roles.json`: kolom dan peran fitur.
- `export_summary.json`, `split_summary.json`, `manifest.json`: metadata ekspor, label, pembagian data, dan referensi file.
- `visualization_sample.csv`, `corr_leak_sample.csv`: sampel analisis, bukan dataset lengkap.
- Ringkasan kelas, missing value, ketersediaan fitur, dan agregat visualisasi.

CSV dapat mempertahankan identifier dan kolom audit untuk traceability. Daftar predictor tidak ditentukan dengan mengambil seluruh kolom CSV.

## Kontrak modeling dan seleksi fitur

Fase 10 mengevaluasi korelasi dan menghasilkan kebijakan predictor. Fase 11 memvalidasi ekspor dan menyusun daftar fitur yang disetujui melalui `modeling_manifest.json` serta `modeling_features.txt`; tidak melakukan pembagian ulang raw.

Hard guards pada `feature_policy.py` mengecualikan target alternatif, identifier, direct alert evidence, dan refinement evidence. Agregat perilaku yang tidak langsung mengandung nilai alert dapat tetap menjadi kandidat, dengan peninjauan sesuai eksperimen.

Fase 12:

1. Membaca kontrak predictor dan sampel train yang dibatasi konfigurasi.
2. Menyiapkan fitur numerik; nilai nonfinite/missing diisi nol dan kolom konstan dikeluarkan.
3. Memeriksa cakupan kelas dan predictor yang tersedia.
4. Menghitung MI, RFE, dan PCA sesuai implementasi.
5. Menulis ranking, daftar seleksi, metadata, summary, dan manifest.

MI menggunakan mutual information; kegagalannya tidak diganti diam-diam dengan metode ranking lain. RFE memakai estimator random forest dengan fallback importance yang dicatat. PCA menggunakan scaling dan objek transformasi terlatih. Metadata aktual, warning, dan status harus dibaca untuk mengetahui metode yang berhasil dijalankan.

`selected_features.json` memuat key `MI`, `RFE`, `PCA_feature_columns`, serta irisan/gabungan MI–RFE. Feature set MI/RFE memilih kolom asli pada dataset fase 8. PCA memerlukan urutan fitur dan transformasi yang sesuai; `PCA_feature_columns` bukan daftar komponen yang sudah tersedia di CSV.

Bundle `phase12_<app>_pca_scaler.joblib` bersifat opsional. Fase 12 tidak menulis CSV subset MI/RFE atau dataset transformasi PCA. Rekomendasi default yang dicatat source bukan kesimpulan bahwa satu metode selalu unggul.

## Penyimpanan dan status

```text
work_test/apps/<app>/outputs/
├── app_context.json
├── app_status.json
├── phase1/
├── ...
└── phase14/

outputs_test/
├── metrics_json/
├── _run_logs/
│   ├── pipeline_summary.json
│   └── pdf_report_status.json
└── reports/
```

Pengarsipan aplikasi default nonaktif; output detail tetap pada direktori kerja. Cleanup dijaga agar tidak menghapus hasil tanpa arsip yang berhasil. Keberadaan folder fase saja tidak menunjukkan sukses karena direktori disiapkan sebelum eksekusi.

Status, warning, readiness, jumlah kelas, serta daftar fitur aktual perlu diperiksa sebelum menggunakan hasil. Fase 12 dapat menghasilkan artefak berstatus skipped jika prasyarat tidak memadai.

## Reproduksibilitas dan validasi

Simpan konfigurasi, versi source/dependency, identitas input, sumber label, strategi split, seed, dan identitas run bersama hasil eksperimen. Group hash default memakai aplikasi, window waktu, dan source IP; source IP yang sama dapat muncul pada train/test di window berbeda.

Pengujian mode label:

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_label_modes.py -v
```

Tes mencakup default fase, validasi/mapping label, pemeliharaan label input, lookup nonaktif, schema fitur, serta alur sintetis sampai MI/RFE. Validasi pada dataset aktual dan evaluasi kesesuaian label tetap diperlukan. Beberapa bagian laporan/summary awal masih berorientasi alert; untuk `existing_labels`, distribusi target dan metadata fase 8 menjadi acuan.

## Audit dan tools

`audits/` dan `tools/` merupakan utilitas kebutuhan audit dan pemeriksaan hasil. Utilitas tersebut tidak dipanggil sebagai tahap wajib `main.py`. Generator PDF otomatis berada di `src/scripts/generate_pdf/` dan terpisah dari `tools/research_figures/`.

## Referensi

- [README: pengaturan dan referensi script](../README.md)
- [Overview](overview.md)
- [Dokumentasi nonteknis](non-technical.md)
- [Setup Windows](../HOW_TO_RUN.md)
