# Paket audit Semtup — HTTP dan TLS

Empat audit mandiri untuk melengkapi evidence revisi skripsi. Disesuaikan dengan `src.zip` dan `new_structure(1).txt` yang diberikan pada 11 Oktober 2026. Paket ini hanya membaca input; tidak melatih model, mengubah label, mengubah split, atau mengubah source pipeline. Pekerjaan paper TLS-only tidak termasuk.

## Mulai di Windows / PowerShell

1. Script audit berada di `audits/semtup/`. Jalankan perintah berikut dari root proyek, sejajar dengan `src`, `config`, dan `docs`.
2. Buka terminal di root proyek; gunakan environment Python penelitian Sir.
3. Instal dependensi, lalu jalankan audit yang diperlukan:

```powershell
python -m pip install -r .\audits\semtup\requirements.txt

python .\audits\semtup\01_profile_raw_features.py --project-root . --app all --resume
python .\audits\semtup\02_audit_correlation.py --project-root . --app all
python .\audits\semtup\03_audit_feature_flow.py --project-root . --app all
python .\audits\semtup\04_audit_probing.py --project-root . --app all
```

`--app http` atau `--app tls` menjalankan satu aplikasi. `all` memproses HTTP kemudian TLS secara berurutan, agar beban tidak bertumpuk.

Alternatif menjalankan semuanya dari PowerShell:

```powershell
.\audits\semtup\RUN_ALL.ps1 -ProjectRoot . -App all
```

Runner menggunakan `--resume` untuk profiling; checkpoint baru juga dapat dibuat dengan flag tersebut. Jika PowerShell membatasi eksekusi file PS1, gunakan empat perintah Python di atas.

Python 3.10 atau lebih baru. Profiling 01 hanya memakai standard library; audit 02–04 membutuhkan dependensi pada `requirements.txt`. Tidak ada pemanggilan API atau koneksi internet saat audit berjalan.

## Path yang dikenali

| Input | Struktur Sir yang digunakan |
|---|---|
| Raw HTTP | `data/eve_json/eve_http.jsonl` |
| Raw TLS | `data/eve_json/eve_tls.jsonl` |
| Alternatif raw | `data/http/` atau `data/tls/`, berisi JSONL/JSONL.GZ; dibaca rekursif |
| Artefak HTTP | `work_test/apps/http/outputs/phase*/` |
| Artefak TLS | `work_test/apps/tls/outputs/phase*/` |
| Output audit | `audit_results/http/` dan `audit_results/tls/` |

Raw discovery menerima tepat satu sumber yang cocok. Jika `data/http/` dan `data/eve_json/eve_http.jsonl` sama-sama ada, pilih dengan `--input` agar tidak dihitung dua kali. Seluruh JSONL di folder input akan dibaca; arahkan ke folder raw yang memang ingin dihitung, bukan folder berisi backup dan hasil audit.

Discovery artefak juga mengenali beberapa layout `work`, `outputs`, dan `outputs_test`. Jika lebih dari satu run tersedia, script berhenti dan meminta path yang eksplisit. Tidak memilih backup secara diam-diam. Folder `finalization` dan rilis dataset tidak dibutuhkan.

Jika path berbeda:

```powershell
python .\audits\semtup\01_profile_raw_features.py --project-root . --app http --input "D:\Penelitian\data\http" --out-dir "D:\audit_results" --resume
python .\audits\semtup\02_audit_correlation.py --project-root . --app http --outputs-dir "D:\Penelitian\work_test\apps\http\outputs" --out-dir "D:\audit_results"
```

Untuk kedua aplikasi, path manual harus berisi placeholder `{app}`:

```powershell
python .\audits\semtup\01_profile_raw_features.py --app all --input "D:\Penelitian\data\{app}" --out-dir "D:\audit_results" --resume
python .\audits\semtup\04_audit_probing.py --app all --outputs-dir "D:\Penelitian\work_test\apps\{app}\outputs" --out-dir "D:\audit_results"
```

`--outputs-dir` harus langsung berisi `phase1`, `phase3`, ...; bukan folder `phase3` saja. `--out-dir` default relatif terhadap terminal saat perintah dijalankan; gunakan path absolut bila terminal berada di folder lain.

## 01 — Profiling seluruh raw field

Input: JSONL atau JSONL.GZ, satu file atau satu folder. Default membaca seluruh raw, bukan hanya sampel awal.

Output pada `01_profile/`:

- `raw_profile.json`: seluruh field dan metadata scope/status.
- `field_list.txt`: daftar path field.
- `feature_profile.csv`: presence, missing, null, empty string, tipe, unique, numeric range, mean, dan sample standard deviation.
- `top_values.csv`: Top-20 value per field, count, dan persentase terhadap seluruh object JSON valid.
- `profile_checkpoint.sqlite`: hitungan exact di disk dan checkpoint resume.

Field menggunakan JSON Pointer, misalnya `/http/http_method` atau `/tls/ja3/hash`. Nama berisi `/` dan `~` di-escape sesuai JSON Pointer. Nested object diekspansi; container object juga dicatat presence/type, tetapi unique/top value container tidak dihitung karena setiap field anak sudah diprofilkan. Array tetap diprofilkan sebagai nilai lengkap. Object di dalam array juga diekspansi menurut indeks, misalnya `/http/headers/0/name`; field menurut indeks dihitung terpisah. Scalar array elements direpresentasikan dalam nilai array induk.

Unique dan top value dihitung exact menggunakan canonical JSON beserta tipe; `1`, `1.0`, `true`, dan `"1"` tetap dapat dibedakan. Null tidak termasuk unique/top non-null. Nilai panjang dipotong hanya pada tampilan (default 500 karakter); hitungan di SQLite menggunakan nilai utuh. Untuk container object, gunakan profil anak; jangan menafsirkan angka unique 0 sebagai nilai konstan.

Presence/missing menggunakan jumlah object JSON valid sebagai denominator. JSON non-object, baris kosong, dan malformed dilaporkan terpisah. Null berbeda dari missing dan string kosong. Numeric statistics hanya memakai angka JSON finite; string numerik tidak otomatis dikonversi dan boolean tidak dianggap angka.

Opsi:

| Opsi | Default | Fungsi |
|---|---:|---|
| `--top-k` | 20 | Jumlah top value yang diekspor |
| `--checkpoint-rows` | 5000 | Commit state dan hitungan per jumlah baris input |
| `--max-rows` | 0 | Batas baris tambahan per invocation; 0 = seluruh input |
| `--display-chars` | 500 | Batas panjang value pada laporan |
| `--array-mode` | objects | `objects`: expand object child per indeks; `atomic`: hanya array induk |
| `--resume` | off | Lanjutkan checkpoint; bila belum ada, mulai baru |

Quick check dan lanjutkan:

```powershell
python .\audits\semtup\01_profile_raw_features.py --app http --max-rows 100000 --out-dir .\audit_results --resume
python .\audits\semtup\01_profile_raw_features.py --app http --out-dir .\audit_results --resume
```

Run pertama berstatus `partial`. Run kedua melanjutkan dari offset yang telah di-commit, tanpa menghitung ulang prefix. `--max-rows` adalah batas **baris tambahan**, bukan ukuran sampel acak. Tanpa `--max-rows`, semua input dibaca. Mode array harus sama ketika resume.

Ctrl+C menyimpan checkpoint bila proses dapat menangani interrupt. Setelah mati paksa/power loss, lanjutkan dengan `--resume`: transaksi terakhir yang belum commit dibaca ulang. Jangan menghapus database SQLite beserta file `-wal`/`-shm` saat audit berjalan atau memindahkannya sebagian. Input dicek berdasarkan path, ukuran, dan mtime; jika berubah, gunakan output baru. Untuk `.gz`, offset adalah offset decompressed; seek saat resume dapat membutuhkan decompression ulang prefix.

Profiling exact seluruh data dapat lama dan menggunakan disk besar, terutama pada field berkardinalitas tinggi. RAM menyimpan satu batch; SQLite menyimpan seluruh nilai distinct yang diperlukan. Letakkan output pada disk dengan ruang cukup. `--array-mode atomic` mengurangi field menurut indeks bila daftar array sangat panjang.

## 02 — Korelasi sebelum dan sesudah leakage removal

Default input: `phase8/corr_leak_sample.csv`. Ini sampel yang sudah tersedia dalam pipeline, **bukan seluruh populasi**. Seluruh baris di file tersebut dipakai kecuali `--max-rows` diberikan.

Target default `Target_refined`; pilih eksplisit lewat `--target` jika nama target berbeda. Target harus 0/1 dan memiliki dua kelas. Target yang tidak valid menyebabkan error; `--allow-invalid-target` dapat dipakai untuk audit yang secara eksplisit mengecualikan baris tersebut.

Sebelum: seluruh kolom yang memiliki nilai numerik, kecuali target yang sedang dianalisis. Sesudah: kolom numerik yang sama setelah `phase7/leakage_drop_list.json` dan kebijakan pada source disaring. Target dan baris sama; korelasi fitur yang dipertahankan memang tidak berubah hanya karena kolom lain dihapus. Kolom target alternatif tetap dapat muncul pada tabel sebelum sebagai bukti leakage, lalu dikeluarkan dari predictor sesudah.

Tidak memberikan kode ordinal baru pada kategori. Kolom hash yang sudah dimaterialisasi oleh pipeline tetap diperlakukan sebagai kolom numerik. Kolom nonnumerik, konstan, dan all-missing dilaporkan terpisah; korelasi yang tidak terdefinisi bukan 0. Kolom konstan tetap dapat berada di daftar predictor menurut policy, tetapi tidak muncul sebagai korelasi valid pada grafik.

Metode: Pearson, setara point-biserial untuk target biner. `--missing zero` default mengikuti numeric conversion pipeline (missing/nonfinite/non-numeric cells → 0). `--missing pairwise` mengecualikan cell nonfinite untuk tiap pasangan fitur–target; jumlah pasangan dicatat. Angka tidak memakai pembulatan sebelum dihitung.

Output pada `02_correlation/`:

- `correlation_all.csv`, `correlation_noleak.csv`: seluruh predictor numerik dan korelasinya, termasuk status konstan/tidak terdefinisi.
- `column_diagnostics.csv`, `removed_features.csv`: diagnostic dan alasan kolom dikeluarkan.
- `approved_nonleak_features.json`: predictor numerik setelah policy filter, **bukan pengganti kontrak model asli**.
- `top_correlation_before.png`, `top_correlation_after.png`: Top-30 berdasarkan |r|.
- `heatmap_before.png`, `heatmap_after.png` dan `.csv`: hubungan antarf fitur Top-20 + target.
- `correlation_summary.json`, `interpretation.md`: provenance, metode, scope, counts.

Heatmap memakai sampel uniform random priority, seed 42, maksimal 20.000 baris dari seluruh input yang dibaca. Korelasi fitur terhadap target pada tabel/grafik bar memakai seluruh baris audit yang valid. Perbedaan scope heatmap dicatat dalam JSON dan judul.

Untuk membaca seluruh `train.csv` + `test.csv` secara chunked:

```powershell
python .\audits\semtup\02_audit_correlation.py --app all --source full
```

Ini audit deskriptif; tidak menjalankan feature selection menggunakan test. Pearson target diakumulasi dengan centered streaming moments agar penggunaan RAM terbatas. Raw JSONL tidak bisa menggantikan input ini karena fitur hasil engineering dan target refined harus sudah dimaterialisasi.

Opsi utama: `--source sample|full`, `--input CSV_atau_CSV.GZ`, `--target`, `--chunksize 50000`, `--max-rows 0`, `--missing zero|pairwise`, `--top-k 30`, `--heatmap-top 20`, `--heatmap-rows 20000`, `--seed 42`. Jika drop policy tidak tersedia, default berhenti; `--allow-policy-fallback` mengizinkan kebijakan source snapshot saja dan menandainya dalam laporan. Audit 02 tidak memiliki checkpoint; jalankan ulang jika terhenti.

## 03 — Feature flow

Input utama: schema/manifest/rules dari feature engineering dan computed features; cleaning schema, drop list, candidates; export schema + header CSV; approved modeling list; kontrak modeling; MI/RFE/PCA metadata. Raw field count dilengkapi dari output audit 01.

Audit membedakan:

- Raw field/container dan raw leaf/value field.
- Base declarations, computed declarations, serta union-nya tanpa duplikasi nama.
- Kandidat berdasarkan schema, approved low risk, medium risk review.
- Kolom dataset yang diekspor, termasuk audit/label/identifier.
- Predictor yang lolos leakage diagnosis dan kontrak input modeling.
- Fitur MI/RFE yang dipilih serta input dan jumlah komponen PCA.

Jumlah actual tidak diisi dengan angka 85/84/41/30. Nama pada drop policy yang tidak muncul di ekspor tidak dianggap sebagai fitur aktual yang dibuang. Medium-risk review tidak digabung diam-diam dengan approved list. MI/RFE memilih fitur asli; PCA menghasilkan komponen baru.

Output pada `03_feature_flow/`:

- `feature_flow.json`, `feature_flow.md`: counts, provenance, transisi membership, dan narasi.
- `stage_counts.csv`, `stage_changes.csv`: jumlah pada tiap konsep dan nama yang ditambah/dikeluarkan.
- `feature_inventory.csv`: semua fitur, membership tahap, group/role/dtype/risk, raw source, inputs/formula bila tercatat, dan alasan dikeluarkan.
- `dropped_features.csv`: fitur dengan alasan drop/exclusion yang tersedia.
- `consistency_checks.csv`: header vs schema, duplikasi, forbidden predictor, subset MI/RFE/PCA, jumlah seleksi vs k, dan kontrak modeling.
- `column_counts.png`, `feature_counts.png`: jumlah kolom dan jumlah kandidat/fitur/komponen dalam grafik terpisah.
- File `.txt` per tahap yang mempunyai daftar nama.

Tidak semua alasan hilangnya fitur dapat disimpulkan dari nama/schema. Jika tidak masuk kontrak tetapi tidak mempunyai alasan drop yang tercatat, laporan menyebut ketidakhadiran dalam kontrak dan mengarahkan ke diagnostic korelasi; tidak otomatis menyebutnya redundant/konstan/leakage.

Default raw-profile: `<out-dir>/<app>/01_profile/raw_profile.json`. Alternatif:

```powershell
python .\audits\semtup\03_audit_feature_flow.py --app all --raw-profile "D:\audit_results\{app}\01_profile\raw_profile.json"
```

Artefak yang tidak tersedia ditandai `partial_evidence`; pemeriksaan gagal ditandai `needs_review`. Metadata FS tidak memerlukan rerun MI/RFE/PCA. Audit 03 tidak membuat dataset baru.

## 04 — Audit probing dan label refinement

Input wajib: `phase3/probe_features.jsonl`, probing summary, `phase4/suspicious_keys.jsonl`, refinement summary, label policy. Input tambahan: export/split summary dari phase8.

Audit melakukan stream seluruh record probing/key, membangun index SQLite di output, kemudian memeriksa:

- Grouping key `(app, window_start, src_ip)`, timezone dan alignment window menurut parameter yang tercatat.
- Duplikasi dan selected key tanpa probing window yang sesuai.
- Jumlah event/alert/no-alert, probe scores, level, fanout, serta jumlah source IP/window distinct.
- Konsistensi nilai key dengan probing window asal.
- Dukungan alert, threshold score, per-key cap, fanout, same-window requirement, dan keputusan suspicious-only menurut policy artefak.
- Jumlah window/key/aksi terhadap summary dan estimasi konversi setelah guard.
- Dampak aktual label awal vs refined dari **recorded export summary**, dengan level evidence yang dinyatakan jelas.

Dukungan alert mengikuti source: maksimum dari beberapa counter alert yang direkam; ini bukan penjumlahan counter yang dapat mengacu ke event sama. Batas minimal dan guard dibaca dari policy/summary, bukan di-hardcode menjadi 2/500/5%.

Default memverifikasi evidence **yang tersimpan**; tidak menjalankan ulang agregasi dari raw JSONL. Jangan menyebutnya sebagai raw recomputation. Jumlah key yang mengizinkan perubahan target berbeda dari jumlah baris yang berubah; estimasi phase4 juga dapat berbeda dari realisasi ekspor akibat guard berikutnya.

Output pada `04_probing/`:

- `probing_audit.json`, `probing_audit.md`: grouping, parameter, counts, checks, finding_counts, actual impact, dan upstream evidence.
- `probing_examples.json`: contoh per aksi, guard demotion jika ada, dan window dengan score tertinggi.
- `refinement_actions.csv`, `label_transitions.csv`, `consistency_checks.csv`, `findings.csv`.
- `refinement_key_actions.png`, `initial_vs_refined_labels.png` jika transisi row-level tersedia.
- `probing_index.sqlite`: index audit di disk; dibangun ulang setiap invocation.

`finding_counts` menghitung seluruh kejadian; `findings.csv` hanya contoh terbatas agar output tidak membengkak. `--examples 5` menetapkan batas contoh per kategori. Contoh score tertinggi bukan sampel representatif seluruh populasi.

Untuk menguji ulang dampak dengan membaca seluruh CSV ekspor:

```powershell
python .\audits\semtup\04_audit_probing.py --app all --verify-export
```

`--verify-export` menghitung ulang transisi target pada seluruh train/test, membandingkan dengan summary, serta memeriksa bahwa setiap baris 0→1 memiliki selected key yang mengizinkan konversi. Baris alert 1→0 dilaporkan sebagai finding. Verifikasi ini tidak menuntut setiap key eligible pasti mengubah semua baris karena export guard dapat menurunkan konversi. Tidak menafsirkan row label sebagai ground truth independen dari kebijakan Suricata.

Opsi lain: `--chunksize 100000`, `--examples 5`. Audit 04 tidak memiliki checkpoint; gunakan mode default ringan terlebih dahulu, kemudian verifikasi ekspor bila diperlukan.

## Membaca status dan memakai evidence untuk revisi

| Revisi/evidence | Output utama |
|---|---|
| Karakteristik dan seluruh field HTTP/TLS | `01_profile/feature_profile.csv`, `top_values.csv`, `raw_profile.json` |
| Hubungan predictor terhadap label sebelum/sesudah leakage removal | `02_correlation/correlation_*.csv`, grafik, dan `column_diagnostics.csv` |
| Menjelaskan jumlah kolom → kandidat → input model → MI/RFE/PCA | `03_feature_flow/stage_counts.csv`, `feature_inventory.csv`, `feature_flow.md` |
| Menjelaskan same/near window, dukungan alert, suspicious only, guard, dan dampak label | `04_probing/probing_audit.json`, `label_transitions.csv`, `probing_audit.md` |

`complete` berarti evidence yang diminta audit berhasil diproses sesuai scope, bukan sertifikasi seluruh penelitian. `partial` menandakan prefix profiling. `partial_evidence` berarti artefak tambahan tidak tersedia. `needs_review` berarti ditemukan ketidaksesuaian. Audit 02 dapat menandai `bounded_prefix` jika `--max-rows` digunakan.

Review finding/check yang gagal sebelum angka dipakai di skripsi. Audit 03/04 tetap menghasilkan laporan ketika ada finding, sehingga exit code 0 tidak menggantikan pembacaan status JSON. Input tidak ditemukan, argumen ambigu, target invalid, atau format tidak cocok menyebabkan error nonzero. Grafik top-K tidak menggantikan daftar seluruh fitur di CSV.

## Pengujian paket

```powershell
python -m unittest discover -s .\audits\semtup\tests -v
```

Pengujian memakai fixture sintetis HTTP/TLS, sesuai layout dan format artefak source: checkpoint/resume tanpa duplikasi, missing/null/type/top value, Pearson dibanding NumPy, chunking/pairwise, kolom konstan/nonnumerik, policy filter, flow membership, guard detection, dan recount transisi label. Tidak ada dataset penelitian atau output audit nyata yang disisipkan ke ZIP. Paket belum dijalankan pada raw/dataset penuh Sir karena lampiran berisi source dan daftar struktur saja.

Baca `SOURCE_NOTES.md` untuk temuan penting source, termasuk perbedaan kunci split dengan narasi sebelumnya. `source_reference.json` mencatat hash file source yang menjadi acuan.
