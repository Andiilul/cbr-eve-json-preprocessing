# Dokumentasi Nonteknis

## Tujuan sistem

Pipeline mengubah catatan aktivitas jaringan Suricata menjadi data terstruktur untuk penelitian klasifikasi traffic. Fokus utamanya adalah menghasilkan fitur yang dapat dijelaskan, memilih fitur yang relevan, dan menyediakan artefak untuk pelatihan serta evaluasi model.

Implementasi awal disesuaikan dengan dataset EVE pada pengembangan sebelumnya. Penggunaan dataset baru memerlukan pemeriksaan struktur input dan sumber label sebelum pemrosesan penuh.

## Istilah utama

| Istilah | Pengertian |
| --- | --- |
| Record EVE JSONL | Satu catatan aktivitas jaringan pada satu baris JSON |
| Label/target | Kelas yang diprediksi model; pemetaan biner menggunakan 0 untuk benign dan 1 untuk malicious/attack |
| Ekstraksi fitur | Mengambil atribut yang tersedia pada record, seperti ukuran traffic dan atribut protokol |
| Rekayasa fitur | Membentuk informasi turunan, seperti rasio, rate, log, atau agregat perilaku |
| Seleksi fitur | Memilih sebagian fitur asli, misalnya menggunakan MI atau RFE |
| PCA | Mengubah sejumlah fitur menjadi komponen baru; tidak sekadar memilih kolom asli |
| Train/test | Pembagian data untuk pembelajaran dan penilaian model |
| Leakage | Informasi yang membocorkan target atau membuat evaluasi tidak mencerminkan kemampuan yang diukur |

## Input dan alur pemrosesan

Input berupa log EVE JSONL yang telah dipisahkan menjadi HTTP, TLS, DNS, atau SSH. Pemisahan dilakukan sebelum pipeline utama dijalankan.

Alur pemrosesan terdiri atas:

1. Memeriksa input dan konfigurasi.
2. Mendefinisikan fitur dasar, formula fitur turunan, serta aturan cleaning.
3. Membentuk dataset fitur dan label, kemudian membaginya menjadi train/test pada fase 8.
4. Meninjau korelasi dan menentukan predictor yang boleh digunakan.
5. Menghasilkan seleksi fitur pada fase 12.
6. Melatih model dan mengevaluasinya pada fase 13–14 jika diaktifkan.
7. Mencatat metrik, status, dan laporan.

Setiap aplikasi diproses secara berurutan. Dataset lengkap pertama dibentuk pada fase 8; fase 5–7 terutama menghasilkan definisi, aturan, dan policy.

## Kondisi default

Default run memproses **SSH**, dengan **fase 3–4 nonaktif**. Fase lain, termasuk seleksi fitur, training, dan evaluasi, aktif. Pemilihan aplikasi serta fase dapat diubah melalui konfigurasi.

| Tahap | Default | Dampak |
| --- | --- | --- |
| Probing, fase 3 | Nonaktif | Fitur agregat probing tidak disertakan |
| Label refinement, fase 4 | Nonaktif | Label tidak diubah melalui policy refinement |
| Seleksi fitur, fase 12 | Aktif | Menghasilkan daftar MI/RFE dan metadata PCA |
| Training/evaluasi, fase 13–14 | Aktif | Dilanjutkan setelah prasyarat tersedia |

Untuk menghasilkan dataset dan seleksi fitur tanpa training, fase 13–14 dinonaktifkan. Perubahan fase harus mempertimbangkan artefak yang dibutuhkan tahap berikutnya.

## Perbedaan sumber label

### Label dari aturan alert

Dataset lama menjadi dasar mekanisme label pipeline. Label awal dibentuk dari event alert atau bukti alert valid sebagai `Target_alert`. Jika probing dan refinement diaktifkan, policy tambahan diterapkan pada fase 8 untuk menghasilkan `Target_refined`, yaitu label akhir default untuk training.

Pada default saat ini, refinement nonaktif sehingga `Target_refined` mengikuti label dasar alert. Label ini berasal dari aturan operasional pipeline dan tidak sama dengan ground truth independen.

### Label yang sudah tersedia

Jika data telah diberi label saat pengumpulan, mode `existing_labels` membaca label tersebut dari field yang ditentukan. Pipeline menggunakan pemetaan eksplisit ke 0/1 dan tidak menggantinya dengan aturan alert/refinement. Nama `Target_refined` tetap tersedia sebagai alias untuk kompatibilitas.

Sumber label tidak ditentukan hanya berdasarkan asal traffic honeypot. Nama field, arti nilai, dan bukti pelabelan harus sesuai data sebenarnya. Jika label hilang atau tidak dapat dipetakan, pemrosesan berhenti dengan error.

### Hubungan probing dengan fitur

Fase 3 juga menghitung informasi perilaku, seperti jumlah event serta jumlah tujuan IP/port unik pada suatu window. Label yang sudah tersedia tidak otomatis menghilangkan kegunaan fitur tersebut.

Probing dapat diaktifkan untuk memperoleh fitur perilaku sementara refinement tetap nonaktif. Jika fase 3 dinonaktifkan, fitur agregatnya dikeluarkan dari hasil; tahap rekayasa fitur lainnya tetap berjalan.

## Lokasi dan penggunaan hasil

Dengan konfigurasi penyimpanan default:

| Hasil | Lokasi |
| --- | --- |
| Dataset hasil preprocessing | `work_test/apps/<app>/outputs/phase8/train.csv` dan `test.csv` |
| Penjelasan kolom | `phase8/schema.json` dan `feature_roles.json` pada folder output aplikasi |
| Predictor yang disetujui | `phase11/modeling_features.txt` |
| Daftar fitur terpilih | `phase12/selected_features.json` dan `feature_sets.json` |
| Ranking fitur | `phase12/mi_ranking.csv` dan `rfe_ranking.csv` |
| Ringkasan run | `outputs_test/_run_logs/pipeline_summary.json` |
| Metrik terpusat | `outputs_test/metrics_json/` |
| Laporan PDF | `outputs_test/reports/`, jika berhasil dibuat |

`phaseN/` mengacu pada folder `work_test/apps/<app>/outputs/`. Artefak hanya tersedia setelah tahap terkait dijalankan. Path dapat berubah sesuai konfigurasi.

Daftar MI/RFE digunakan untuk memilih kolom dari dataset fase 8. Pipeline tidak membuat CSV terpisah yang sudah dibatasi ke fitur terpilih. PCA memerlukan objek transformasi terlatih dan urutan kolom input; daftar fitur saja tidak cukup.

Dataset ekspor dapat memuat kolom audit dan target. Tidak semua kolom tersebut boleh digunakan sebagai predictor. Sampel visualisasi/korelasi juga tidak menggantikan dataset train/test penuh.

## Interpretasi hasil

- Status, warning, jumlah baris, dan distribusi kelas perlu diperiksa bersama; keberadaan file atau folder saja tidak menjamin run berhasil.
- Pemilihan fitur menggunakan sampel train. Test digunakan untuk penilaian sesuai implementasi evaluasi dan tidak digunakan untuk memilih fitur pada fase 12.
- Metrik mencerminkan target dan pembagian data yang digunakan. Hasil terhadap label operasional tidak otomatis membuktikan performa terhadap ground truth independen.
- Split default memakai kombinasi aplikasi, window waktu, dan source IP. Source IP yang sama masih dapat muncul pada train/test pada window berbeda.
- Gangguan pembuatan PDF memiliki status tersendiri dan tidak otomatis berarti seluruh pemrosesan dataset gagal.

## Batasan penggunaan

Input utama tetap EVE JSONL per aplikasi. Data tabular atau label pada file terpisah memerlukan penyesuaian. Dukungan mode label telah diuji pada data sintetis; validasi pada dataset aktual tetap diperlukan. Beberapa ringkasan dan bagian laporan lama masih memakai istilah serta statistik berbasis alert.

`audits/` dan `tools/` merupakan utilitas kebutuhan audit dan pemeriksaan hasil; keduanya tidak wajib dijalankan untuk pemrosesan normal.

## Referensi

- [README: konfigurasi dan eksekusi](../README.md)
- [Overview](overview.md)
- [Dokumentasi teknis](technical.md)
