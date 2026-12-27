"""Shared settings. Copy this entire folder into eve-progress/src/scripts/."""
import csv
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Optional: change this ONLY if scripts are placed outside eve-progress.
WORKSPACE_OVERRIDE = None
LOCAL_COPY = Path('G:/eternal-suffering/letsgo semhas/semtup into-codex/eve-progress')
DIRECT = {'total_bytes_window', 'total_pkts_window',
          'bytes_per_event_window', 'pkts_per_event_window'}
INDIRECT = {'row_sum', 'row_mean', 'row_std', 'row_max'}

def workspace():
    candidates = [Path(WORKSPACE_OVERRIDE)] if WORKSPACE_OVERRIDE else list(HERE.parents)
    candidates.append(LOCAL_COPY)
    for root in candidates:
        if (root / 'src/cbr/phases/phase8_export_dataset.py').is_file() and (root / 'work_test/apps').is_dir():
            return root
    raise FileNotFoundError('Letakkan folder feature_review di eve-progress/src/scripts/.')

def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temp.replace(path)

def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        return
    with path.open('w', newline='', encoding='utf-8-sig') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

def plan(root, app):
    outputs = root / 'work_test/apps' / app / 'outputs'
    spec = importlib.util.spec_from_file_location('review_feature_policy', root / 'src/cbr/feature_policy.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    names = (outputs / 'phase11/modeling_features.txt').read_text(encoding='utf-8-sig').splitlines()
    allowed = [n.strip() for n in names if n.strip() and not module.is_forbidden_model_feature(n.strip(), 'Target_refined')]
    manifest = read_json(outputs / 'phase5/feature_manifest.json')['feature_specs']
    base = {s['name'] for s in manifest if s.get('role') == 'base_feature'}
    # Encoding is necessary to expose categorical raw attributes to the model.
    encoded_base = base | {n + '_h' for n in base}
    basic = [n for n in allowed if n in encoded_base]
    if not basic:
        raise RuntimeError('Tidak ditemukan base_feature pada manifest.')
    return outputs, allowed, basic
