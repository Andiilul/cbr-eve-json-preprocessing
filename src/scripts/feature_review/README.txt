JALANKAN TANPA PARAMETER (VS Code Run Python File)

Salin SELURUH folder feature_review ke PC:
eve-progress/src/scripts/feature_review/
review_common.py harus berada bersama kedua script.

1. check_counter_dependencies.py
   Membaca source + manifest/daftar fitur/seleksi lama. Tidak membaca raw atau CSV besar.
   Output: counter-review-results/REPORT.txt, feature_impact.csv, code_evidence.json.
   Ini audit dependensi, bukan pengukuran ulang bias counter dan bukan perbaikan dataset.

2. compare_feature_sets.py
   Perlu Python dengan numpy, pandas, scikit-learn di environment pipeline PC.
   Membandingkan BASIC -> ENGINEERED -> MI / RFE memakai DT dan RFC.
   BASIC: role base_feature pada manifest Phase5 (termasuk encoding) yang diizinkan Phase11.
   ENGINEERED: semua fitur yang diizinkan Phase11 dan lolos feature_policy saat ini.
   Semua tahap memakai baris train/test sama; imputer dan selektor hanya fit di train.
   Selektor RFE memakai DT, berbeda dengan RF-RFE eksperimen lama. Ini eksperimen baru.
   Tidak melakukan CV atau tuning berdasarkan test. Nilai kelas 1 mengacu label operasional.

   Default: train maksimal 100 ribu per kelas; test acak natural maksimal 500 ribu.
   Ukuran tersebut bisa diubah pada konstanta awal script, tanpa parameter terminal.
   CSV tetap dibaca SELURUHNYA satu kali per file untuk sampling merata, bukan hanya awal file.
   Membaca train/test HTTP lalu TLS secara linear, jadi pemindaian pertama bisa lama.
   Tidak membaca raw 400GB dan tidak memakai SQLite. Tidak mengubah source/dataset/model lama.
   Cache sampel disimpan di feature-comparison-results/<app>/. Run berikut memakai cache
   jika ukuran/mtime/path file, kolom, seed dan konfigurasi sampling cocok.
   Jika pemindaian terputus, file CSV itu dibaca lagi dari awal; ini bukan resume per-byte.
   Hasil comparison.csv ditulis setiap model selesai. Training ulang mulai dari awal
   saat script dijalankan lagi (sampel valid tetap digunakan).
   Progress scan satu baris; pemilihan fitur/training diberi status per tahap.
   Output akhir per aplikasi: comparison.csv, feature_sets.json, experiment.json,
   dan cache train/test beserta metadata sampling.

PERHATIAN PENULISAN
Eksperimen menggunakan counter CSV lama. Perbandingan tidak otomatis memperbaiki counter.
Jika ingin mengukur dampak koreksi counter, perlu definisi agregasi flow/window lalu ekspor
fitur terkoreksi dan jalankan eksperimen baru. Tidak boleh mengklaim sudah dikoreksi.
Label/evaluasi operasional dan revisi draft/PPT tidak membutuhkan script baru.
