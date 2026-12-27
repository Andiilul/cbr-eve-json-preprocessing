# Overview

CBR EVE JSON Preprocessing merupakan pipeline berbasis Python untuk mengubah log Suricata EVE JSONL menjadi dataset fitur, hasil seleksi fitur, model klasifikasi, dan artefak evaluasi.

## Ruang lingkup

Fokus pipeline mencakup ekstraksi fitur dasar, rekayasa fitur turunan dan agregat opsional, pengendalian leakage, serta seleksi fitur MI/RFE dan transformasi PCA. Implementasi awal dioptimalkan untuk dataset EVE yang digunakan pada pengembangan sebelumnya. Dataset lain memerlukan verifikasi struktur record, sumber label, dan kesesuaian fitur.

Pemrosesan menerima file yang telah dipisahkan berdasarkan aplikasi. Pemisahan raw EVE dilakukan oleh script pendukung sebelum `main.py` dijalankan.

## Arsitektur

```mermaid
flowchart LR
    A[EVE JSONL per aplikasi] --> B[Konfigurasi dan validasi]
    B --> C[Manifest fitur, formula, dan policy]
    C --> D[Ekspor train/test: fase 8]
    D --> E[Korelasi dan kontrak modeling]
    E --> F[Seleksi fitur: fase 12]
    F --> G[Training dan evaluasi: fase 13–14]
    G --> H[Metrik dan laporan]
```

`src/main.py` membaca konfigurasi dari `create_default_large_config()` pada `src/cbr/config.py`. `src/cbr/pipeline.py` menjalankan aplikasi secara berurutan dan memeriksa status aktif setiap fase.

## Konfigurasi default

| Pengaturan | Nilai |
| --- | --- |
| Aplikasi | SSH |
| Fase aktif | 1–2 dan 5–14 |
| Fase nonaktif | 3: probing; 4: label refinement |
| Sumber label | `alert_refinement`, tanpa refinement selama fase 4 nonaktif |
| Target modeling | `Target_refined` |
| Input | `data/eve_json/eve_<app>.jsonl` |
| Artefak fase | `work_test/apps/<app>/outputs/` |
| Metrik, log, laporan | `outputs_test/` |
| Salin input, arsip aplikasi, cleanup | Nonaktif |

Default ini merupakan nilai factory konfigurasi yang dipakai launcher; bukan seluruh nilai awal dataclass.

## Sumber label

- **`alert_refinement`:** label dasar berasal dari `event_type=alert` atau bukti alert valid. Refinement diterapkan hanya jika fase 4 aktif. Alur lama dengan probing/refinement memerlukan fase 3–4 diaktifkan secara eksplisit.
- **`existing_labels`:** target dibaca dari field label yang tersedia pada record EVE JSONL, menggunakan nama field dan pemetaan eksplisit ke 0/1. Fase 4 wajib nonaktif. Fase 3 dapat tetap aktif jika fitur agregat perilaku diperlukan.

`Target_refined` merupakan label akhir default yang dikonsumsi modeling. Pada default saat ini, nilainya mengikuti label dasar alert karena refinement nonaktif. Pada mode `existing_labels`, nama tersebut menjadi alias kompatibilitas bagi label input yang dipetakan, bukan hasil refinement.

Label yang dibentuk dari alert/refinement merupakan target operasional. Label input dari proses pengumpulan memiliki sumber berbeda; evaluasi harus menjelaskan sumber label yang digunakan.

## Keluaran utama

Path `phaseN/` berikut relatif terhadap `work_test/apps/<app>/outputs/`.

| Keluaran | Lokasi |
| --- | --- |
| Dataset preprocessing | `phase8/train.csv`, `phase8/test.csv` |
| Schema dan peran kolom | `phase8/schema.json`, `phase8/feature_roles.json` |
| Metadata ekspor dan label | `phase8/export_summary.json` |
| Predictor yang disetujui | `phase11/modeling_features.txt`, `phase11/modeling_manifest.json` |
| Daftar fitur MI/RFE | `phase12/selected_features.json`, `phase12/feature_sets.json` |
| Ranking seleksi | `phase12/mi_ranking.csv`, `phase12/rfe_ranking.csv` |
| PCA | `phase12/pca_meta.json` dan bundle PCA/scaler opsional |

Fase 12 tidak membuat CSV subset MI/RFE maupun train/test hasil transformasi PCA. Hasil seleksi dipakai bersama dataset fase 8 dan kontrak fase 11. Dengan arsip aplikasi nonaktif, artefak detail tidak otomatis tersalin ke `outputs_test/<app>/`.

## Batasan

Pembaca label mendukung field langsung atau nested pada EVE JSONL. CSV/Parquet dan label pada file terpisah memerlukan adapter. Dukungan konfigurasi telah diuji secara sintetis, tetapi tidak menjamin kompatibilitas dengan dataset yang belum diperiksa. Beberapa bagian laporan dan summary awal masih berorientasi alert.

Folder `audits/` dan `tools/` digunakan untuk kebutuhan audit dan pemeriksaan hasil, terpisah dari alur normal pipeline.

## Referensi

- [Konfigurasi, eksekusi, keluaran, dan referensi script](../README.md)
- [Dokumentasi teknis](technical.md)
- [Dokumentasi nonteknis](non-technical.md)
- [Setup Windows](../HOW_TO_RUN.md)
