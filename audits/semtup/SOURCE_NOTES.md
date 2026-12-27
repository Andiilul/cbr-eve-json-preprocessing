# Catatan source yang menjadi acuan

Acuan adalah source yang dilampirkan, bukan asumsi dari angka skripsi lama. Paket mengaudit artefak yang sudah ada; keberhasilan audit memerlukan artefak yang berasal dari run yang ingin dijelaskan.

- `phase3_probing_analysis.py`: agregasi menurut aplikasi, source IP, dan window waktu; membuat probing features, alert index, suspicious windows, score distribution, serta summary. Label dasar positif ketika `event_type=alert` atau valid alert evidence. Valid alert memerlukan severity positif dan tidak memakai dua kategori generic protocol decode yang diabaikan oleh source.
- `phase4_label_refinement.py`: membangun policy/key dari agregat; bukan menulis ulang seluruh raw menjadi dataset berlabel. Same-window eligible dapat mengubah label no-alert bila guard terpenuhi. Near-window dan extreme-probe mengikuti flag policy; source default memperlakukannya sebagai suspicious-only. Source memakai beberapa guard: dukungan alert minimum, fanout, known impact, per-key cap, dan batas konversi global. Parameter aktual harus diambil dari artefak.
- `phase5_feature_engineering.py`: membuat manifest/schema dan preview terbatas; berisi direct extraction, probing/label declarations, dan computed placeholders. Jumlah deklarasi di sini bukan jumlah predictor numerik final.
- `phase6_computed_features.py`: membuat formula rules/schema; sebagian nama dapat sudah muncul sebagai placeholder dalam base schema. Gabungkan nama dengan union.
- `phase7_cleaning.py`: membangun cleaning/leakage/candidate policy dan schema; bukan membuat cleaned dataset checkpoint. Drop policy mencakup critical guard names walaupun tidak ada di schema. Karena itu, panjang drop list tidak dapat langsung dikurangkan dari jumlah kolom.
- `phase8_export_dataset.py`: membaca raw, mengekstrak dan menghitung fitur, join evidence probing/refinement, menerapkan cleaning serta guard, lalu menulis train/test dan summary. Audit columns dapat tetap ada dalam ekspor untuk traceability, tetapi dikeluarkan dari modeling.
- `phase10_correlation_leakage.py`: memakai `corr_leak_sample.csv`, mengonversi kolom ke numeric, mengisi missing/nonfinite dengan 0, lalu membandingkan seluruh numeric predictors dan predictor setelah policy drop. Audit 02 mengikuti default numeric handling ini, dengan opsi pairwise dan validasi target lebih ketat.
- `phase11_modeling_split.py`: menyiapkan kontrak/readiness dari train/test yang sudah diekspor dan daftar fitur yang disetujui. Kontrak yang dipakai FS/training harus dilihat dari artefak, bukan hanya schema training flags.
- `phase12_fs.py`: membaca sampel train serta kontrak model; menulis MI, RFE, dan PCA metadata. MI/RFE adalah nama fitur asli, sedangkan jumlah komponen PCA dibaca terpisah.
- `feature_policy.py`: melarang label/target alternatif, bukti alert, label evidence, refinement scores, identifier dan direct event_type proxy masuk modeling. Behavioral aggregates seperti event_count/fanout destination counts tetap reviewable; tidak semua window features otomatis leakage. Snapshot file ini disertakan sebagai `pipeline_feature_policy.py` untuk menjaga kesesuaian audit dengan source lampiran.

## Hal yang perlu dicocokkan dengan narasi skripsi

Dalam source lampiran, fungsi `_split_destination` untuk strategy `group_hash` menyusun key dari **application + window_start + src_ip**, lalu meng-hash dengan seed. Jadi fungsi ini bukan split eksklusif berdasarkan source IP saja. Source IP yang sama dapat masuk train dan test pada window yang berbeda. Nama `group_hash` sendiri tidak membuktikan bahwa source IP terpisah total.

Temuan ini menjelaskan implementasi pada source yang dikirim. Ia belum membuktikan konfigurasi/source historis yang menghasilkan dataset lama. Cocokkan `phase8/split_summary.json`, `export_summary.json`, dan source versi run terkait sebelum mengganti narasi. Audit 04 menyertakan split summary yang tersedia di `upstream_evidence`; paket tidak mengubah split.

Audit korelasi yang memakai sampel harus disebut audit pada sampel; profiling `partial` tidak boleh dilaporkan sebagai seluruh raw. Proporsi natural dan balanced sample tidak dipertukarkan. Audit feature flow menyebut satuan kolom/fitur/komponen secara terpisah agar angka tidak disamakan.

Tidak ada angka populasi, jumlah final predictor, atau jumlah konversi label yang ditanam ke script dari history. Semua dihitung/dibaca dari file input.
