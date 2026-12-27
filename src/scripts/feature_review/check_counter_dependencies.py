"""Run directly. Read code/small artifacts only; no raw/CSV scan or SQLite."""
import ast
from review_common import HERE, DIRECT, INDIRECT, plan, workspace, read_json, write_json, write_csv

def function_source(path, name):
    text = path.read_text(encoding='utf-8-sig')
    tree = ast.parse(text)
    node = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    return ast.get_source_segment(text, node), node.lineno

def main():
    root = workspace()
    out = HERE / 'counter-review-results'
    phases = root / 'src/cbr/phases'
    update, update_line = function_source(phases / 'phase3_probing_analysis.py', '_update_bucket')
    score, score_line = function_source(phases / 'phase3_probing_analysis.py', '_score_components')
    computed, computed_line = function_source(phases / 'phase8_export_dataset.py', '_apply_computed_features')
    row_inputs = []
    for node in ast.walk(ast.parse(computed)):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'row_stat_inputs' for t in node.targets):
            row_inputs = list(ast.literal_eval(node.value))
    verified = (all(n in row_inputs for n in DIRECT) and 'total_pkts' in update
                and 'total_bytes' in update and 'total_pkts' not in score and 'total_bytes' not in score)
    rows = []
    for app in ('http', 'tls'):
        outputs, allowed, basic = plan(root, app)
        selections = read_json(outputs / 'phase12/feature_sets.json')
        for name in allowed:
            rows.append(dict(app=app, feature=name, stage='basic' if name in basic else 'engineering',
                             counter_window_dependency='direct' if name in DIRECT else 'indirect_row_statistics' if name in INDIRECT else 'not_identified_by_this_check',
                             selected_MI=name in selections.get('MI', []), selected_RFE=name in selections.get('RFE', [])))
    write_csv(out / 'feature_impact.csv', rows)
    write_json(out / 'code_evidence.json', dict(workspace=str(root), expected_dependencies_verified=verified,
        update_bucket=dict(line=update_line, source=update), score_components=dict(line=score_line, source=score),
        computed_features=dict(line=computed_line, source=computed), row_stat_inputs=row_inputs))
    text = ('PEMERIKSAAN KODE DAN ARTEFAK, BUKAN AUDIT ULANG DATA\n'
            f'Pola dependensi yang diharapkan terverifikasi: {verified}\n'
            '1. Phase3 menjumlahkan snapshot counter setiap record ke total window.\n'
            '2. Pengulangan snapshot dapat membesarkan empat fitur volume window.\n'
            '3. row_sum/mean/std/max memakai fitur tersebut dan dapat ikut berubah.\n'
            '4. Skor probing tidak memakai total packet/byte secara langsung.\n'
            '5. Counter per-record tetap snapshot; jangan menyebut jumlah snapshot sebagai total trafik unik.\n'
            '6. Ini belum menghitung besarnya bias atau membuktikan semua fitur lain aman.\n'
            '7. Jangan otomatis mengganti agregat dengan max: perlu aturan flow, reset, arah, dan window.\n'
            '8. Perbandingan memakai CSV lama tetap mengukur pipeline lama; belum memperbaiki counter.\n'
            'Lihat feature_impact.csv untuk irisan fitur terpilih MI/RFE.\n')
    if not verified:
        text += 'PERINGATAN: Kode berbeda; periksa code_evidence.json sebelum memakai kesimpulan di atas.\n'
    out.mkdir(parents=True, exist_ok=True)
    (out / 'REPORT.txt').write_text(text, encoding='utf-8')
    print(text, '\nOutput:', out)

if __name__ == '__main__':
    main()
