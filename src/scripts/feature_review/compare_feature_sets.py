"""No arguments. Run on PC with complete phase8 train.csv/test.csv.

One streaming read per CSV, cached uniform samples; no SQLite, no raw scan.
This is a NEW bounded holdout experiment, not a reproduction of old CV scores.
"""
import hashlib
import json
import time
from review_common import HERE, plan, workspace, write_json, read_json, write_csv

SEED = 42
TRAIN_PER_CLASS = 100_000
TEST_ROWS = 500_000
CHUNK_ROWS = 100_000
TOP_K = 30
TARGET = 'Target_refined'

def sample_csv(path, features, cache, balanced):
    import numpy as np
    import pandas as pd
    stamp = dict(path=str(path.resolve()), size=path.stat().st_size,
                 mtime_ns=path.stat().st_mtime_ns, features=features, target=TARGET,
                 balanced=balanced, per_class=TRAIN_PER_CLASS, test_rows=TEST_ROWS, seed=SEED)
    sig = hashlib.sha256(json.dumps(stamp, sort_keys=True).encode()).hexdigest()
    meta_path = cache.with_suffix('.json')
    if cache.exists() and meta_path.exists() and read_json(meta_path).get('signature') == sig:
        with np.load(cache, allow_pickle=False) as data:
            return data['X'], data['y'], sig
    columns = list(pd.read_csv(path, nrows=0).columns)
    missing = set([TARGET, *features]) - set(columns)
    if missing:
        raise ValueError(f'{path}: kolom hilang: {sorted(missing)}')
    rng = np.random.default_rng(SEED)
    pools = {}
    scanned = 0
    counts = {0: 0, 1: 0}
    start = time.monotonic()
    for chunk in pd.read_csv(path, usecols=[TARGET, *features], chunksize=CHUNK_ROWS):
        y = pd.to_numeric(chunk[TARGET], errors='raise').to_numpy()
        if not np.isin(y, [0, 1]).all():
            raise ValueError('Label harus 0/1, tanpa missing.')
        x = chunk[features].apply(pd.to_numeric, errors='raise').to_numpy(dtype=np.float64)
        x[~np.isfinite(x)] = np.nan
        keys = rng.random(len(y))
        for label in (0, 1):
            counts[label] += int((y == label).sum())
        for group in ((0, 1) if balanced else (None,)):
            mask = y == group if group is not None else np.ones(len(y), dtype=bool)
            values = (keys[mask], x[mask], y[mask].astype(np.int8))
            if group in pools:
                values = tuple(np.concatenate([old, new]) for old, new in zip(pools[group], values))
            k = TRAIN_PER_CLASS if balanced else TEST_ROWS
            if len(values[0]) > k:
                idx = np.argpartition(values[0], k - 1)[:k]
                values = tuple(v[idx] for v in values)
            pools[group] = values
        scanned += len(chunk)
        print(f'\r{path.parent.parent.parent.name}/{path.name}: {scanned:,} baris | {scanned/max(time.monotonic()-start, .01):,.0f}/s', end='', flush=True)
    print()
    values = list(pools.values())
    if not values:
        raise ValueError(f'CSV kosong: {path}')
    x = np.concatenate([v[1] for v in values])
    y = np.concatenate([v[2] for v in values])
    if len(np.unique(y)) != 2:
        raise ValueError('Sampel hanya satu kelas. Tambah ukuran sampel; jangan gunakan hasil evaluasi ini.')
    if balanced:
        # Equalize if the minority has fewer records than requested.
        n = min(int((y == 0).sum()), int((y == 1).sum()))
        idx = np.concatenate([rng.choice(np.flatnonzero(y == c), n, replace=False) for c in (0, 1)])
        x, y = x[idx], y[idx]
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix('.tmp')
    with tmp.open('wb') as handle:
        np.savez_compressed(handle, X=x, y=y)
    tmp.replace(cache)
    write_json(meta_path, dict(signature=sig, source=stamp, rows_scanned=scanned,
                              source_counts=counts, sample_counts={str(c): int((y == c).sum()) for c in (0, 1)}))
    return x, y, sig

def main():
    import numpy as np
    from sklearn.impute import SimpleImputer
    from sklearn.feature_selection import mutual_info_classif, RFE
    from sklearn.tree import DecisionTreeClassifier
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, roc_auc_score, confusion_matrix
    root = workspace()
    out = HERE / 'feature-comparison-results'
    for app in ('http', 'tls'):
        outputs, features, basic = plan(root, app)
        train, test = outputs / 'phase8/train.csv', outputs / 'phase8/test.csv'
        if not train.exists() or not test.exists():
            raise FileNotFoundError(f'{app}: perlu CSV lengkap di {train.parent}. Jalankan di PC workspace.')
        dest = out / app
        x, y, train_sig = sample_csv(train, features, dest / 'train_sample.npz', True)
        xt, yt, test_sig = sample_csv(test, features, dest / 'test_sample.npz', False)
        # Fit all transformations/selectors ONLY on train. Missing values -> train median.
        nonempty = ~np.isnan(x).all(axis=0)
        names = [f for f, keep in zip(features, nonempty) if keep]
        imputer = SimpleImputer(strategy='median')
        x = imputer.fit_transform(x[:, nonempty])
        xt = imputer.transform(xt[:, nonempty])
        variable = np.ptp(x, axis=0) > 0
        x, xt = x[:, variable], xt[:, variable]
        names = [f for f, keep in zip(names, variable) if keep]
        base_idx = [i for i, f in enumerate(names) if f in basic]
        if not base_idx:
            raise ValueError('Semua fitur basic konstan/kosong di train; periksa dataset.')
        k = min(TOP_K, len(names))
        print(f'{app}: memilih MI dan RFE di TRAIN ({len(y):,} baris, {len(names)} fitur)...', flush=True)
        # MI original pipeline uses numeric encoding; document this choice explicitly.
        discrete = [n.endswith('_h') or n.endswith('_class') or n.startswith('dport_is_') for n in names]
        mi = mutual_info_classif(x, y, discrete_features=discrete, random_state=SEED)
        mi_idx = np.argsort(-mi, kind='stable')[:k].tolist()
        selector = RFE(DecisionTreeClassifier(max_depth=16, class_weight='balanced', random_state=SEED),
                       n_features_to_select=k, step=5).fit(x, y)
        stages = dict(basic=base_idx, engineered=list(range(len(names))),
                      selected_MI=mi_idx, selected_RFE=np.flatnonzero(selector.support_).tolist())
        write_json(dest / 'feature_sets.json', {s: [names[i] for i in indices] for s, indices in stages.items()})
        rows = []
        for stage, indices in stages.items():
            for model_name in ('DT', 'RFC'):
                print(f'{app}: {stage} / {model_name} ...', flush=True)
                model = (DecisionTreeClassifier(max_depth=16, class_weight='balanced', random_state=SEED)
                         if model_name == 'DT' else RandomForestClassifier(n_estimators=100, max_depth=16,
                           min_samples_leaf=2, class_weight='balanced_subsample', random_state=SEED, n_jobs=-1))
                started = time.monotonic()
                model.fit(x[:, indices], y)
                pred = model.predict(xt[:, indices])
                score = model.predict_proba(xt[:, indices])[:, list(model.classes_).index(1)]
                tn, fp, fn, tp = confusion_matrix(yt, pred, labels=[0, 1]).ravel().tolist()
                rows.append(dict(app=app, stage=stage, model=model_name, n_features=len(indices),
                    train_rows=len(y), test_rows=len(yt), accuracy=accuracy_score(yt, pred),
                    precision=precision_score(yt, pred, zero_division=0), recall=recall_score(yt, pred, zero_division=0),
                    f1=f1_score(yt, pred, zero_division=0), roc_auc=roc_auc_score(yt, score),
                    tn=tn, fp=fp, fn=fn, tp=tp, seconds=time.monotonic()-started))
                write_csv(dest / 'comparison.csv', rows)
        write_json(dest / 'experiment.json', dict(seed=SEED, train_sample_signature=train_sig,
            test_sample_signature=test_sig, target=TARGET, train_sampling='uniform random per class, balanced',
            test_sampling='uniform random, natural proportions in expectation',
            basic_definition='Phase5 base_feature intersect Phase11 whitelist, including hash encodings',
            selection='MI and DT-RFE fitted on same training sample; not original Phase12 RF-RFE',
            evaluation='single existing holdout; no new CV, no hyperparameter tuning on test',
            limitations=['Operational heuristic target, not independent ground truth',
                         'Old CSV features/counters are not corrected by this experiment',
                         'Does not prove independence of flows/sources across existing split',
                         'Sampled experiment; do not replace full-data scores without identifying this experiment'] ))
        print('Output:', dest)

if __name__ == '__main__':
    main()
