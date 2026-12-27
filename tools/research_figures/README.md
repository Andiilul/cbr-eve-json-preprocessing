# HTTP/TLS Research Figure Generator (Rebuilt)

Script ini dibuat ulang dari awal untuk menghasilkan grafik penelitian HTTP dan TLS dari artefak pipeline.

## Fitur utama
- HTTP dan TLS diproses terpisah.
- Distribusi benign vs malicious.
- Correlation table dan heatmap (before/after).
- Perbandingan sebelum vs sesudah label refinement.
- Perbandingan train vs test.
- 12 gambar kombinasi model × feature selection per APP (`{APP}_{Model}_{FS}.png`).
- F1 comparison per skenario holdout.
- Performance heatmap per skenario.
- ROC AUC summary.
- Menyalin ROC asli pipeline bila tersedia.
- Confusion matrix best model per skenario jika TN/FP/FN/TP atau gambar asli tersedia.
- Warna dan anotasi dibuat lebih kontras agar angka mudah dibaca.

## Cara pakai
```powershell
pip install -r tools/research_figures/requirements_figures.txt
python tools/research_figures/generate_research_figures.py --root .
```

Output akan disimpan ke `research_figures/`.

## Catatan
Script ini **tidak** merekonstruksi ROC dari AUC saja. Jika FPR/TPR tidak tersedia, script hanya membuat AUC summary dan/atau menyalin PNG ROC asli dari pipeline.
