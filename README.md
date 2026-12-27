# CBR EVE JSON Preprocessing

Pipeline pengolahan log Suricata EVE JSON untuk dataset dan eksperimen machine learning.

| Folder | Isi |
| --- | --- |
| `src/` | Pipeline utama dan script pendukung |
| `config/` | Konfigurasi port |
| `docs/` | Overview, panduan teknis dan nonteknis |
| `audits/semtup/` | Audit fitur, korelasi, alur fitur, dan probing |
| `audits/dataset/` | Audit dataset HTTP/TLS |
| `tools/finalization/` | Penyusunan schema akhir |
| `tools/research_figures/` | Generator grafik penelitian |

Jalankan perintah dari root proyek. Data dan hasil eksperimen disediakan terpisah melalui `data/` dan `work_test/`.

## Audit

```powershell
python -m pip install -r audits/semtup/requirements.txt
.\audits\semtup\RUN_ALL.ps1 -ProjectRoot . -App all
python audits/dataset/audit_dataset.py
```

Lihat [panduan audit](audits/semtup/README.md) untuk lokasi artefak dan opsi input.

## Grafik penelitian

```powershell
python -m pip install -r tools/research_figures/requirements_figures.txt
python tools/research_figures/generate_research_figures.py --root .
```

Panduan pipeline: [overview](docs/overview.md), [teknis](docs/technical.md), dan [nonteknis](docs/non-technical.md).

Panduan setup dan menjalankan pipeline: [HOW_TO_RUN.md](HOW_TO_RUN.md). Instal dependensi utama dari `requirements.txt` di root.
