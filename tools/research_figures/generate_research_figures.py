#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import shutil
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import Normalize
import numpy as np
import pandas as pd

APP_ORDER = ["HTTP", "TLS"]
METHOD_ORDER = ["MI", "RFE", "PCA"]
MODEL_ORDER = ["DT", "RFC", "LSVC", "XGB"]
SCENARIO_ORDER = ["balanced_holdout", "natural_holdout", "legacy_holdout", "cv"]


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def load_json(path: Path) -> Any:
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def safe_read_csv(path: Path) -> Optional[pd.DataFrame]:
    try:
        return pd.read_csv(path)
    except Exception:
        # Try a slower / more forgiving parser
        try:
            return pd.read_csv(path, engine='python', on_bad_lines='skip')
        except Exception:
            return None


def normalize_app(text: Any) -> Optional[str]:
    if text is None:
        return None
    s = str(text).strip().lower()
    if 'http' in s:
        return 'HTTP'
    if 'tls' in s:
        return 'TLS'
    return None


def normalize_method(text: Any) -> Optional[str]:
    if text is None:
        return None
    s = str(text).strip().lower()
    if s in {'mi', 'mutualinfo', 'mutual_info', 'mutual information'}:
        return 'MI'
    if s in {'rfe'}:
        return 'RFE'
    if s in {'pca'}:
        return 'PCA'
    return str(text).strip().upper()


def normalize_model(text: Any) -> Optional[str]:
    if text is None:
        return None
    s = str(text).strip().lower().replace(' ', '')
    mapping = {
        'dt': 'DT',
        'decisiontree': 'DT',
        'decision_tree': 'DT',
        'decision-tree': 'DT',
        'rfc': 'RFC',
        'randomforest': 'RFC',
        'random_forest': 'RFC',
        'random-forest': 'RFC',
        'linearsvc': 'LSVC',
        'linear_svc': 'LSVC',
        'linear-svc': 'LSVC',
        'lsvc': 'LSVC',
        'svc': 'LSVC',
        'xgb': 'XGB',
        'xgboost': 'XGB',
    }
    return mapping.get(s, str(text).strip().upper())


def normalize_scenario(text: Any) -> Optional[str]:
    if text is None:
        return None
    s = str(text).strip().lower().replace(' ', '_').replace('-', '_')
    if 'balanced' in s:
        return 'balanced_holdout'
    if 'natural' in s:
        return 'natural_holdout'
    if 'legacy' in s:
        return 'legacy_holdout'
    if s in {'cv', 'cross_validation', 'crossvalidation'}:
        return 'cv'
    return s


def first_existing(files: Sequence[Path]) -> Optional[Path]:
    for f in files:
        if f.exists():
            return f
    return None


def list_recursive(root: Path, suffixes: Sequence[str]) -> List[Path]:
    out: List[Path] = []
    if not root.exists():
        return out
    for p in root.rglob('*'):
        if p.is_file() and p.suffix.lower() in suffixes:
            out.append(p)
    return out


def smart_float(x: Any) -> float:
    if pd.isna(x):
        return math.nan
    try:
        return float(x)
    except Exception:
        try:
            return float(str(x).replace(',', ''))
        except Exception:
            return math.nan


@dataclass
class ReportItem:
    category: str
    status: str
    output: str
    source: List[str]
    note: str = ''


class Reporter:
    def __init__(self) -> None:
        self.items: List[ReportItem] = []
        self.console: List[str] = []

    def log(self, message: str) -> None:
        print(message)
        self.console.append(message)

    def add(self, category: str, status: str, output: Path, source: Sequence[Path], note: str = '') -> None:
        self.items.append(ReportItem(category, status, str(output), [str(s) for s in source], note))

    def save(self, path: Path) -> None:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({
                'items': [asdict(x) for x in self.items],
                'console': self.console,
            }, f, indent=2)


def set_title(ax, title: str):
    ax.set_title(title, fontsize=16, fontweight='bold', pad=10)


def add_bar_labels(ax, fmt: str = '{:.4f}', rotation: int = 0):
    for p in ax.patches:
        height = p.get_height()
        if pd.isna(height):
            continue
        ax.annotate(fmt.format(height),
                    (p.get_x() + p.get_width() / 2.0, height),
                    ha='center', va='bottom', fontsize=8, rotation=rotation,
                    xytext=(0, 3), textcoords='offset points')


def pick_text_color(value: float, vmin: float, vmax: float) -> str:
    if math.isnan(value):
        return 'black'
    rng = (vmax - vmin) if (vmax - vmin) != 0 else 1.0
    norm = (value - vmin) / rng
    return 'white' if norm > 0.55 else 'black'


def render_heatmap(matrix: np.ndarray,
                   row_labels: Sequence[str],
                   col_labels: Sequence[str],
                   title: str,
                   cbar_label: str,
                   out_path: Path,
                   cmap: str = 'YlGnBu',
                   fmt: str = '{:.4f}',
                   vmin: Optional[float] = None,
                   vmax: Optional[float] = None) -> None:
    ensure_dir(out_path.parent)
    fig, ax = plt.subplots(figsize=(10, 7), dpi=200)
    if vmin is None:
        finite = matrix[np.isfinite(matrix)]
        vmin = float(np.min(finite)) if finite.size else 0.0
    if vmax is None:
        finite = matrix[np.isfinite(matrix)]
        vmax = float(np.max(finite)) if finite.size else 1.0
        if vmax == vmin:
            vmax = vmin + 1.0

    masked = np.ma.masked_invalid(matrix)
    im = ax.imshow(masked, cmap=cmap, aspect='auto', vmin=vmin, vmax=vmax)
    cbar = fig.colorbar(im, ax=ax)
    cbar.set_label(cbar_label, rotation=90)
    ax.set_xticks(np.arange(len(col_labels)))
    ax.set_xticklabels(col_labels, rotation=45, ha='right')
    ax.set_yticks(np.arange(len(row_labels)))
    ax.set_yticklabels(row_labels)
    set_title(ax, title)

    for i in range(matrix.shape[0]):
        for j in range(matrix.shape[1]):
            value = matrix[i, j]
            if np.isnan(value):
                txt = 'NA'
                color = 'black'
            else:
                txt = fmt.format(value)
                color = pick_text_color(float(value), vmin, vmax)
            ax.text(j, i, txt, ha='center', va='center', fontsize=10, fontweight='bold', color=color)

    fig.tight_layout()
    fig.savefig(out_path, bbox_inches='tight')
    plt.close(fig)


def render_confusion_matrix(cm: np.ndarray,
                            labels: Sequence[str],
                            title: str,
                            subtitle: str,
                            out_path: Path) -> None:
    ensure_dir(out_path.parent)
    fig, ax = plt.subplots(figsize=(7, 6), dpi=220)
    vmax = float(np.max(cm)) if np.isfinite(cm).any() else 1.0
    if vmax <= 0:
        vmax = 1.0
    im = ax.imshow(cm, cmap='Blues', vmin=0, vmax=vmax)
    cbar = fig.colorbar(im, ax=ax)
    cbar.set_label('Count')
    ax.set_xticks([0, 1])
    ax.set_xticklabels(labels)
    ax.set_yticks([0, 1])
    ax.set_yticklabels(labels)
    ax.set_xlabel('Predicted label')
    ax.set_ylabel('True label')
    set_title(ax, title)
    ax.text(0.5, -0.15, subtitle, transform=ax.transAxes, ha='center', va='center', fontsize=9)
    for i in range(2):
        for j in range(2):
            v = cm[i, j]
            color = pick_text_color(float(v), 0, vmax)
            ax.text(j, i, f'{int(v):,}', ha='center', va='center', fontsize=12, fontweight='bold', color=color)
    fig.tight_layout()
    fig.savefig(out_path, bbox_inches='tight')
    plt.close(fig)


def parse_json_for_counts(obj: Any) -> Dict[str, float]:
    counts: Dict[str, float] = {}
    def walk(x: Any):
        if isinstance(x, dict):
            for k, v in x.items():
                key = str(k).lower()
                if any(token in key for token in ['benign', 'malicious', 'attack', 'train', 'test', 'before', 'after', 'positive', 'negative']):
                    if isinstance(v, (int, float)):
                        counts[key] = float(v)
                walk(v)
        elif isinstance(x, list):
            for y in x:
                walk(y)
    walk(obj)
    return counts


class ArtifactLocator:
    def __init__(self, root: Path):
        self.root = root
        self.work_test = root / 'work_test'

    def app_output_dir(self, app: str) -> Path:
        return self.work_test / 'apps' / app.lower() / 'outputs'

    def candidate_csv_json(self, app: str) -> List[Path]:
        return list_recursive(self.app_output_dir(app), ['.csv', '.json'])

    def candidate_png(self, app: str) -> List[Path]:
        return list_recursive(self.app_output_dir(app), ['.png'])


class FigureGenerator:
    def __init__(self, root: Path, output_dir: Path, scan_csv: bool = False):
        self.root = root
        self.output_dir = output_dir
        self.scan_csv = scan_csv
        self.loc = ArtifactLocator(root)
        self.reporter = Reporter()

    def generate_all(self) -> None:
        counts_for_compare = {}
        for app in APP_ORDER:
            app_out = self.loc.app_output_dir(app)
            self.reporter.log(f'INFO: APP={app}, pipeline artifacts={app_out}')
            app_dir = self.output_dir / app
            ensure_dir(app_dir)
            counts_for_compare[app] = self.generate_per_app(app, app_dir)
            self.reporter.save(app_dir / 'figure_generation_report.json')
        self.generate_cross_app_compare(counts_for_compare)
        self.reporter.save(self.output_dir / 'figure_generation_report_all.json')

    def generate_per_app(self, app: str, app_dir: Path) -> Dict[str, float]:
        counts = self.generate_class_balance(app, app_dir)
        self.generate_label_refinement(app, app_dir, counts)
        self.generate_train_test_compare(app, app_dir)
        self.generate_correlation(app, app_dir)
        eval_df = self.collect_evaluation_rows(app)
        if not eval_df.empty:
            self.generate_individual_model_fs_metrics(app, app_dir, eval_df)
            self.generate_f1_summaries(app, app_dir, eval_df)
            self.generate_method_model_heatmaps(app, app_dir, eval_df)
            self.generate_auc_summaries(app, app_dir, eval_df)
            self.generate_confusion_matrices(app, app_dir, eval_df)
        else:
            self.reporter.log(f'WARNING: [{app}] No usable evaluation table rows found.')
        self.generate_roc(app, app_dir, eval_df)
        return counts

    def _extract_label_distribution_from_csv(self, df: pd.DataFrame) -> Optional[Dict[str, float]]:
        cols = {c.lower(): c for c in df.columns}
        # format: label/count
        if 'label' in cols and 'count' in cols:
            out = {'benign': 0.0, 'malicious': 0.0}
            for _, row in df.iterrows():
                label = str(row[cols['label']]).lower()
                count = smart_float(row[cols['count']])
                if 'benign' in label:
                    out['benign'] += count
                if any(t in label for t in ['malicious', 'attack']):
                    out['malicious'] += count
            if out['benign'] + out['malicious'] > 0:
                return out
        # wide format
        possible = {}
        for c in df.columns:
            cl = c.lower()
            if 'benign' in cl:
                possible['benign'] = smart_float(df[c].iloc[0])
            if 'malicious' in cl or 'attack' in cl:
                possible['malicious'] = smart_float(df[c].iloc[0])
        if len(possible) == 2 and sum(v for v in possible.values() if not math.isnan(v)) > 0:
            return possible
        return None

    def generate_class_balance(self, app: str, app_dir: Path) -> Dict[str, float]:
        out_dir = app_dir / '01_class_balance'
        ensure_dir(out_dir)
        candidates = self.loc.candidate_csv_json(app)
        found = None
        found_src: Optional[Path] = None
        # prioritize label distribution and summaries
        priorities = sorted(candidates, key=lambda p: ('label_distribution' not in p.name.lower(), 'summary' not in p.name.lower(), len(str(p))))
        for p in priorities:
            if p.suffix.lower() == '.csv':
                df = safe_read_csv(p)
                if df is None:
                    continue
                got = self._extract_label_distribution_from_csv(df)
                if got:
                    found = got
                    found_src = p
                    break
            elif p.suffix.lower() == '.json':
                try:
                    obj = load_json(p)
                except Exception:
                    continue
                counts = parse_json_for_counts(obj)
                # find direct benign/malicious keys if possible
                benign = None
                malicious = None
                for k, v in counts.items():
                    if 'benign' in k and benign is None:
                        benign = v
                    if ('malicious' in k or 'attack' in k) and malicious is None:
                        malicious = v
                if benign is not None and malicious is not None:
                    found = {'benign': benign, 'malicious': malicious}
                    found_src = p
                    break

        if not found:
            found = {'benign': math.nan, 'malicious': math.nan}
            self.reporter.log(f'WARNING: [{app}] class balance not found.')

        labels = ['Benign', 'Malicious']
        vals = [found.get('benign', math.nan), found.get('malicious', math.nan)]
        fig, ax = plt.subplots(figsize=(7, 5), dpi=200)
        bars = ax.bar(labels, vals, color=['#4C78A8', '#E45756'])
        set_title(ax, f'{app} - Benign vs. Malicious')
        ax.set_ylabel('Count')
        ymax = np.nanmax(vals) if np.isfinite(vals).any() else 1
        ax.set_ylim(0, ymax * 1.15 if ymax > 0 else 1)
        for bar, val in zip(bars, vals):
            if pd.notna(val):
                ax.text(bar.get_x() + bar.get_width()/2, val, f'{int(val):,}', ha='center', va='bottom', fontsize=10, fontweight='bold')
        fig.tight_layout()
        out = out_dir / f'{app}_benign_malicious.png'
        fig.savefig(out, bbox_inches='tight')
        plt.close(fig)
        self.reporter.log(f'INFO: CREATED {out}')
        self.reporter.add('class_balance', 'created', out, [found_src] if found_src else [], note='App-level benign vs malicious distribution')
        return found

    def generate_cross_app_compare(self, counts_for_compare: Dict[str, Dict[str, float]]) -> None:
        out = self.output_dir / 'HTTP_vs_TLS_benign_malicious.png'
        apps = ['HTTP', 'TLS']
        benign = [counts_for_compare.get(a, {}).get('benign', math.nan) for a in apps]
        malicious = [counts_for_compare.get(a, {}).get('malicious', math.nan) for a in apps]
        x = np.arange(len(apps))
        width = 0.34
        fig, ax = plt.subplots(figsize=(8, 5), dpi=200)
        b1 = ax.bar(x - width/2, benign, width, label='Benign', color='#4C78A8')
        b2 = ax.bar(x + width/2, malicious, width, label='Malicious', color='#E45756')
        ax.set_xticks(x)
        ax.set_xticklabels(apps)
        ax.set_ylabel('Count')
        set_title(ax, 'HTTP vs TLS • Benign and Malicious Distribution')
        ax.legend()
        for bars in (b1, b2):
            for bar in bars:
                h = bar.get_height()
                if pd.notna(h):
                    ax.text(bar.get_x() + bar.get_width()/2, h, f'{int(h):,}', ha='center', va='bottom', fontsize=9)
        fig.tight_layout()
        fig.savefig(out, bbox_inches='tight')
        plt.close(fig)
        self.reporter.log(f'INFO: CREATED {out}')
        self.reporter.add('class_balance_compare', 'created', out, [], note='Cross-app distribution comparison')

    def generate_label_refinement(self, app: str, app_dir: Path, fallback_counts: Dict[str, float]) -> None:
        out_dir = app_dir / '03_label_refinement'
        ensure_dir(out_dir)
        before = {'benign': math.nan, 'malicious': math.nan}
        after = {'benign': fallback_counts.get('benign', math.nan), 'malicious': fallback_counts.get('malicious', math.nan)}
        srcs: List[Path] = []
        # search in phase4/ summaries for before/after counts
        for p in self.loc.candidate_csv_json(app):
            name = p.name.lower()
            if not any(k in name for k in ['refine', 'prob', 'summary', 'label']):
                continue
            try:
                if p.suffix.lower() == '.json':
                    obj = load_json(p)
                    txt = json.dumps(obj).lower()
                    if 'before' in txt and 'after' in txt:
                        counts = parse_json_for_counts(obj)
                        b_benign = next((v for k, v in counts.items() if 'before' in k and 'benign' in k), None)
                        b_mal = next((v for k, v in counts.items() if 'before' in k and ('malicious' in k or 'attack' in k)), None)
                        a_benign = next((v for k, v in counts.items() if 'after' in k and 'benign' in k), None)
                        a_mal = next((v for k, v in counts.items() if 'after' in k and ('malicious' in k or 'attack' in k)), None)
                        if any(v is not None for v in [b_benign, b_mal, a_benign, a_mal]):
                            if b_benign is not None: before['benign'] = b_benign
                            if b_mal is not None: before['malicious'] = b_mal
                            if a_benign is not None: after['benign'] = a_benign
                            if a_mal is not None: after['malicious'] = a_mal
                            srcs.append(p)
                            break
                else:
                    df = safe_read_csv(p)
                    if df is None or df.empty:
                        continue
                    cols = [c.lower() for c in df.columns]
                    if 'stage' in cols and 'benign' in cols and ('malicious' in cols or 'attack' in cols):
                        mapc = {c.lower(): c for c in df.columns}
                        for _, row in df.iterrows():
                            stage = str(row[mapc['stage']]).lower()
                            mcol = mapc.get('malicious', mapc.get('attack'))
                            if 'before' in stage:
                                before['benign'] = smart_float(row[mapc['benign']])
                                before['malicious'] = smart_float(row[mcol])
                            elif 'after' in stage:
                                after['benign'] = smart_float(row[mapc['benign']])
                                after['malicious'] = smart_float(row[mcol])
                        srcs.append(p)
                        break
            except Exception:
                continue
        # simple fallback: assume refinement only moves benign to malicious without changing total
        total_after = sum(v for v in after.values() if pd.notna(v))
        total_before = sum(v for v in before.values() if pd.notna(v))
        if (pd.isna(before['benign']) or pd.isna(before['malicious'])) and pd.notna(total_after):
            before = after.copy()
        fig, ax = plt.subplots(figsize=(8, 5), dpi=200)
        x = np.arange(2)
        w = 0.34
        benign_vals = [before['benign'], after['benign']]
        mal_vals = [before['malicious'], after['malicious']]
        b1 = ax.bar(x - w/2, benign_vals, w, label='Benign', color='#4C78A8')
        b2 = ax.bar(x + w/2, mal_vals, w, label='Malicious', color='#E45756')
        ax.set_xticks(x)
        ax.set_xticklabels(['Before', 'After'])
        ax.set_ylabel('Count')
        ax.legend()
        set_title(ax, f'{app} - Before vs After Label Refinement')
        for bars in (b1, b2):
            for bar in bars:
                h = bar.get_height()
                if pd.notna(h):
                    ax.text(bar.get_x()+bar.get_width()/2, h, f'{int(h):,}', ha='center', va='bottom', fontsize=9)
        fig.tight_layout()
        out = out_dir / f'{app}_before_after_label_refinement.png'
        fig.savefig(out, bbox_inches='tight')
        plt.close(fig)
        self.reporter.log(f'INFO: CREATED {out}')
        self.reporter.add('label_refinement', 'created', out, srcs, note='Before/after label refinement comparison')

    def generate_train_test_compare(self, app: str, app_dir: Path) -> None:
        out_dir = app_dir / '04_train_test'
        ensure_dir(out_dir)
        train = {'benign': math.nan, 'malicious': math.nan}
        test = {'benign': math.nan, 'malicious': math.nan}
        srcs: List[Path] = []
        for p in self.loc.candidate_csv_json(app):
            name = p.name.lower()
            if not any(k in name for k in ['split_summary', 'summary', 'label_distribution']):
                continue
            try:
                if p.suffix.lower() == '.json':
                    obj = load_json(p)
                    txt = json.dumps(obj).lower()
                    if 'train' in txt and 'test' in txt:
                        counts = parse_json_for_counts(obj)
                        t_b = next((v for k, v in counts.items() if 'train' in k and 'benign' in k), None)
                        t_m = next((v for k, v in counts.items() if 'train' in k and ('malicious' in k or 'attack' in k)), None)
                        e_b = next((v for k, v in counts.items() if 'test' in k and 'benign' in k), None)
                        e_m = next((v for k, v in counts.items() if 'test' in k and ('malicious' in k or 'attack' in k)), None)
                        if any(v is not None for v in [t_b, t_m, e_b, e_m]):
                            if t_b is not None: train['benign'] = t_b
                            if t_m is not None: train['malicious'] = t_m
                            if e_b is not None: test['benign'] = e_b
                            if e_m is not None: test['malicious'] = e_m
                            srcs.append(p)
                            break
                else:
                    df = safe_read_csv(p)
                    if df is None or df.empty:
                        continue
                    cols = {c.lower(): c for c in df.columns}
                    if {'split', 'benign'}.issubset(cols.keys()) and ('malicious' in cols or 'attack' in cols):
                        mcol = cols.get('malicious', cols.get('attack'))
                        for _, row in df.iterrows():
                            split = str(row[cols['split']]).lower()
                            if 'train' in split:
                                train['benign'] = smart_float(row[cols['benign']])
                                train['malicious'] = smart_float(row[mcol])
                            if 'test' in split:
                                test['benign'] = smart_float(row[cols['benign']])
                                test['malicious'] = smart_float(row[mcol])
                        srcs.append(p)
                        break
            except Exception:
                continue

        fig, ax = plt.subplots(figsize=(8, 5), dpi=200)
        x = np.arange(2)
        w = 0.34
        b1 = ax.bar(x - w/2, [train['benign'], test['benign']], w, label='Benign', color='#4C78A8')
        b2 = ax.bar(x + w/2, [train['malicious'], test['malicious']], w, label='Malicious', color='#E45756')
        ax.set_xticks(x)
        ax.set_xticklabels(['Train', 'Test'])
        ax.set_ylabel('Count')
        ax.legend()
        set_title(ax, f'{app} - Train vs Test Distribution')
        for bars in (b1, b2):
            for bar in bars:
                h = bar.get_height()
                if pd.notna(h):
                    ax.text(bar.get_x()+bar.get_width()/2, h, f'{int(h):,}', ha='center', va='bottom', fontsize=9)
        fig.tight_layout()
        out = out_dir / f'{app}_train_vs_test.png'
        fig.savefig(out, bbox_inches='tight')
        plt.close(fig)
        self.reporter.log(f'INFO: CREATED {out}')
        self.reporter.add('train_test', 'created', out, srcs, note='Train vs test distribution')

    def _is_corr_df(self, df: pd.DataFrame) -> bool:
        cols = [c.lower() for c in df.columns]
        return any('corr' in c for c in cols) or ('feature' in cols and any('label' in c or 'target' in c for c in cols))

    def _extract_corr_df(self, df: pd.DataFrame) -> Optional[pd.DataFrame]:
        cols = {c.lower(): c for c in df.columns}
        feature_col = cols.get('feature') or cols.get('column') or cols.get('name')
        corr_col = None
        for key in ['correlation', 'corr', 'pearson_r', 'r', 'corr_to_target']:
            if key in cols:
                corr_col = cols[key]
                break
        if feature_col and corr_col:
            out = df[[feature_col, corr_col]].copy()
            out.columns = ['feature', 'correlation']
            out['correlation'] = out['correlation'].apply(smart_float)
            out = out.dropna(subset=['correlation'])
            return out
        return None

    def generate_correlation(self, app: str, app_dir: Path) -> None:
        out_dir = app_dir / '02_correlation'
        ensure_dir(out_dir)
        files = self.loc.candidate_csv_json(app)
        before_df = None
        after_df = None
        before_src = None
        after_src = None
        for p in sorted(files, key=lambda x: len(str(x))):
            name = p.name.lower()
            if p.suffix.lower() != '.csv':
                continue
            if not any(k in name for k in ['corr', 'correlation']):
                continue
            df = safe_read_csv(p)
            if df is None or df.empty:
                continue
            corr = self._extract_corr_df(df)
            if corr is None:
                continue
            if any(k in name for k in ['before', 'all', 'leak']):
                if before_df is None:
                    before_df, before_src = corr, p
            if any(k in name for k in ['after', 'no_leak', 'noleak', 'clean']):
                if after_df is None:
                    after_df, after_src = corr, p
        for label, corr_df, src in [('before', before_df, before_src), ('after', after_df, after_src)]:
            if corr_df is None or corr_df.empty:
                self.reporter.log(f'WARNING: [{app}] correlation {label} not found.')
                continue
            corr_df = corr_df.copy().sort_values('correlation', key=lambda s: s.abs(), ascending=False).head(25)
            # Table-like bar chart
            fig, ax = plt.subplots(figsize=(10, 7), dpi=220)
            y = np.arange(len(corr_df))
            vals = corr_df['correlation'].to_numpy()
            colors = ['#E45756' if v < 0 else '#4C78A8' for v in vals]
            ax.barh(y, vals, color=colors)
            ax.set_yticks(y)
            ax.set_yticklabels(corr_df['feature'])
            ax.invert_yaxis()
            ax.axvline(0, color='black', linewidth=1)
            ax.set_xlabel('Correlation with target')
            set_title(ax, f'{app} - Correlation Table ({label.title()})')
            for yy, val in zip(y, vals):
                ha = 'left' if val >= 0 else 'right'
                dx = 0.01 if val >= 0 else -0.01
                ax.text(val + dx, yy, f'{val:.4f}', va='center', ha=ha, fontsize=8)
            fig.tight_layout()
            out = out_dir / f'{app}_correlation_table_{label}.png'
            fig.savefig(out, bbox_inches='tight')
            plt.close(fig)
            self.reporter.log(f'INFO: CREATED {out}')
            self.reporter.add('correlation_table', 'created', out, [src] if src else [], note=f'{label} correlation table')

            vals_abs = corr_df['correlation'].to_numpy().reshape(-1, 1)
            render_heatmap(vals_abs, corr_df['feature'].tolist(), ['r'], f'{app} - Correlation Heatmap ({label.title()})', 'Correlation', out_dir / f'{app}_heatmap_{label}.png', cmap='coolwarm', vmin=-1.0, vmax=1.0)
            self.reporter.log(f'INFO: CREATED {out_dir / f"{app}_heatmap_{label}.png"}')
            self.reporter.add('correlation_heatmap', 'created', out_dir / f'{app}_heatmap_{label}.png', [src] if src else [], note=f'{label} correlation heatmap')

    def collect_evaluation_rows(self, app: str) -> pd.DataFrame:
        rows: List[Dict[str, Any]] = []
        files = self.loc.candidate_csv_json(app)
        priority = []
        for p in files:
            name = p.name.lower()
            score = 100
            if 'phase14' in name and ('holdout_table' in name or 'performance_table' in name):
                score = 0
            elif 'phase13' in name and 'results_comparison' in name:
                score = 10
            elif 'performance' in name or 'comparison' in name:
                score = 20
            priority.append((score, len(str(p)), p))
        for _, _, p in sorted(priority):
            if p.suffix.lower() != '.csv':
                continue
            df = safe_read_csv(p)
            if df is None or df.empty:
                continue
            cols = {c.lower(): c for c in df.columns}
            need_any = any(c in cols for c in ['method', 'model'])
            if not need_any:
                continue
            local_rows = self._rows_from_eval_table(df, p, app)
            if local_rows:
                self.reporter.log(f'INFO: {app.lower()}: {p.relative_to(self.root)} -> {len(local_rows)} usable evaluation rows; columns={list(df.columns)}')
            rows.extend(local_rows)
        if not rows:
            return pd.DataFrame()
        out = pd.DataFrame(rows)
        # de-duplicate: keep first by priority order of sources processed
        out = out.drop_duplicates(subset=['app', 'method', 'model', 'scenario'], keep='first')
        out['method'] = pd.Categorical(out['method'], METHOD_ORDER, ordered=True)
        out['model'] = pd.Categorical(out['model'], MODEL_ORDER, ordered=True)
        out['scenario'] = pd.Categorical(out['scenario'], SCENARIO_ORDER, ordered=True)
        return out.sort_values(['scenario', 'method', 'model']).reset_index(drop=True)

    def _rows_from_eval_table(self, df: pd.DataFrame, src: Path, default_app: str) -> List[Dict[str, Any]]:
        cols = {c.lower(): c for c in df.columns}
        rows: List[Dict[str, Any]] = []
        has_eval = 'evaluation' in cols
        # scenario table rows
        if has_eval and all(k in cols for k in ['method', 'model']):
            for _, row in df.iterrows():
                app = normalize_app(row[cols.get('app', '')]) or default_app
                method = normalize_method(row[cols['method']])
                model = normalize_model(row[cols['model']])
                scenario = normalize_scenario(row[cols['evaluation']])
                if not all([app, method, model, scenario]):
                    continue
                rows.append({
                    'app': app,
                    'method': method,
                    'model': model,
                    'scenario': scenario,
                    'accuracy': smart_float(row[cols.get('accuracy')]) if cols.get('accuracy') else math.nan,
                    'precision': smart_float(row[cols.get('precision_attack', cols.get('precision'))]) if cols.get('precision_attack', cols.get('precision')) else math.nan,
                    'recall': smart_float(row[cols.get('recall_attack', cols.get('recall'))]) if cols.get('recall_attack', cols.get('recall')) else math.nan,
                    'f1': smart_float(row[cols.get('f1_attack', cols.get('f1_score', cols.get('f1')))]) if cols.get('f1_attack', cols.get('f1_score', cols.get('f1'))) else math.nan,
                    'auc': smart_float(row[cols.get('auc')]) if cols.get('auc') else math.nan,
                    'test_rows': smart_float(row[cols.get('test_rows')]) if cols.get('test_rows') else math.nan,
                    'source': str(src),
                })
        # wide performance table with many scenario-specific columns
        elif all(k in cols for k in ['method', 'model']):
            for _, row in df.iterrows():
                app = normalize_app(row[cols.get('app', '')]) or default_app
                method = normalize_method(row[cols['method']])
                model = normalize_model(row[cols['model']])
                if not all([app, method, model]):
                    continue
                # CV row
                rows.append({
                    'app': app, 'method': method, 'model': model, 'scenario': 'cv',
                    'accuracy': smart_float(row[cols.get('accuracy')]) if cols.get('accuracy') else math.nan,
                    'precision': smart_float(row[cols.get('precision_attack', cols.get('precision'))]) if cols.get('precision_attack', cols.get('precision')) else math.nan,
                    'recall': smart_float(row[cols.get('recall_attack', cols.get('recall'))]) if cols.get('recall_attack', cols.get('recall')) else math.nan,
                    'f1': smart_float(row[cols.get('f1_attack', cols.get('f1_score', cols.get('f1')))]) if cols.get('f1_attack', cols.get('f1_score', cols.get('f1'))) else math.nan,
                    'auc': smart_float(row[cols.get('auc')]) if cols.get('auc') else math.nan,
                    'test_rows': smart_float(row[cols.get('test_rows')]) if cols.get('test_rows') else math.nan,
                    'source': str(src),
                })
                mapping = {
                    'natural_holdout': {
                        'accuracy': cols.get('natural_holdout_accuracy'),
                        'precision': cols.get('natural_holdout_precision_attack', cols.get('natural_holdout_precision')),
                        'recall': cols.get('natural_holdout_recall_attack', cols.get('natural_holdout_recall')),
                        'f1': cols.get('natural_holdout_f1_attack', cols.get('natural_holdout_f1')),
                        'auc': cols.get('natural_holdout_auc'),
                        'test_rows': cols.get('natural_test_rows'),
                    },
                    'balanced_holdout': {
                        'accuracy': cols.get('balanced_holdout_accuracy', cols.get('holdout_accuracy') if 'balanced' in str(row.get(cols.get('holdout_kind', ''), '')).lower() else None),
                        'precision': cols.get('balanced_holdout_precision_attack', cols.get('balanced_holdout_precision')),
                        'recall': cols.get('balanced_holdout_recall_attack', cols.get('balanced_holdout_recall')),
                        'f1': cols.get('balanced_holdout_f1_attack', cols.get('balanced_holdout_f1')),
                        'auc': cols.get('balanced_holdout_auc'),
                        'test_rows': cols.get('balanced_test_rows'),
                    },
                    'legacy_holdout': {
                        'accuracy': cols.get('holdout_accuracy') if cols.get('holdout_kind') else None,
                        'precision': cols.get('holdout_precision_attack', cols.get('holdout_precision')) if cols.get('holdout_kind') else None,
                        'recall': cols.get('holdout_recall_attack', cols.get('holdout_recall')) if cols.get('holdout_kind') else None,
                        'f1': cols.get('holdout_f1_attack', cols.get('holdout_f1')) if cols.get('holdout_kind') else None,
                        'auc': cols.get('holdout_auc') if cols.get('holdout_kind') else None,
                        'test_rows': cols.get('test_rows') if cols.get('holdout_kind') else None,
                    },
                }
                kind = str(row[cols['holdout_kind']]).lower() if 'holdout_kind' in cols else ''
                for scenario, mp in mapping.items():
                    if scenario == 'legacy_holdout' and kind and 'legacy' not in kind:
                        continue
                    vals = {k: smart_float(row[v]) if v else math.nan for k, v in mp.items()}
                    if any(pd.notna(v) for k, v in vals.items() if k != 'test_rows'):
                        rows.append({'app': app, 'method': method, 'model': model, 'scenario': scenario, **vals, 'source': str(src)})
        return rows

    def generate_individual_model_fs_metrics(self, app: str, app_dir: Path, eval_df: pd.DataFrame) -> None:
        out_dir = app_dir / '05_model_fs_metrics'
        ensure_dir(out_dir)
        metrics = ['accuracy', 'precision', 'recall', 'f1', 'auc']
        display = {'accuracy': 'Accuracy', 'precision': 'Precision', 'recall': 'Recall', 'f1': 'F1-score', 'auc': 'AUC'}
        palette = {'cv': '#4C78A8', 'natural_holdout': '#59A14F', 'balanced_holdout': '#F28E2B', 'legacy_holdout': '#B07AA1'}

        for model in MODEL_ORDER:
            for method in METHOD_ORDER:
                subset = eval_df[(eval_df['model'] == model) & (eval_df['method'] == method)].copy()
                if subset.empty:
                    continue
                scenarios = [s for s in SCENARIO_ORDER if s in set(subset['scenario'].astype(str))]
                x = np.arange(len(metrics))
                n = max(len(scenarios), 1)
                width = 0.8 / n
                fig, ax = plt.subplots(figsize=(10, 5.5), dpi=220)
                for idx, scenario in enumerate(scenarios):
                    row = subset[subset['scenario'].astype(str) == scenario]
                    if row.empty:
                        continue
                    values = [smart_float(row.iloc[0][m]) for m in metrics]
                    pos = x - 0.4 + width/2 + idx*width
                    bars = ax.bar(pos, values, width, label=scenario.replace('_', ' ').title(), color=palette.get(scenario, None))
                    for bar, val in zip(bars, values):
                        if pd.notna(val):
                            ax.text(bar.get_x()+bar.get_width()/2, val, f'{val:.4f}', ha='center', va='bottom', fontsize=7, rotation=90)
                ax.set_xticks(x)
                ax.set_xticklabels([display[m] for m in metrics])
                ax.set_ylim(0, 1.1)
                ax.set_ylabel('Score')
                ax.legend(fontsize=8)
                set_title(ax, f'{app} - {model} + {method} Metrics')
                fig.tight_layout()
                out = out_dir / f'{app}_{model}_{method}.png'
                fig.savefig(out, bbox_inches='tight')
                plt.close(fig)
                srcs = [Path(s) for s in subset['source'].astype(str).unique().tolist()]
                self.reporter.log(f'INFO: CREATED {out}')
                self.reporter.add('model_fs_metrics', 'created', out, srcs, note='Per-combination metrics across scenarios')

    def generate_f1_summaries(self, app: str, app_dir: Path, eval_df: pd.DataFrame) -> None:
        out_dir = app_dir / '05_model_fs_metrics'
        ensure_dir(out_dir)
        for scenario in [s for s in SCENARIO_ORDER if s != 'cv']:
            sub = eval_df[eval_df['scenario'].astype(str) == scenario].copy()
            if sub.empty:
                continue
            combos = [f'{m}+{f}' for m in MODEL_ORDER for f in METHOD_ORDER]
            val_map = {f"{r['model']}+{r['method']}": smart_float(r['f1']) for _, r in sub.iterrows()}
            vals = [val_map.get(c, math.nan) for c in combos]
            fig, ax = plt.subplots(figsize=(12, 5.8), dpi=220)
            bars = ax.bar(np.arange(len(combos)), vals, color='#59A14F')
            ax.set_xticks(np.arange(len(combos)))
            ax.set_xticklabels(combos, rotation=45, ha='right')
            ax.set_ylim(0, 1.1)
            ax.set_ylabel('F1-score')
            set_title(ax, f'{app} • {scenario.replace("_", " ").title()} F1 comparison')
            for bar, val in zip(bars, vals):
                if pd.notna(val):
                    ax.text(bar.get_x()+bar.get_width()/2, val, f'{val:.4f}', ha='center', va='bottom', fontsize=8, rotation=90)
            fig.tight_layout()
            out = out_dir / f'{app}_F1_comparison_{scenario}.png'
            fig.savefig(out, bbox_inches='tight')
            plt.close(fig)
            srcs = [Path(s) for s in sub['source'].astype(str).unique().tolist()]
            self.reporter.log(f'INFO: CREATED {out}')
            self.reporter.add('f1_comparison', 'created', out, srcs, note=f'F1 comparison for {scenario}')

    def generate_method_model_heatmaps(self, app: str, app_dir: Path, eval_df: pd.DataFrame) -> None:
        out_dir = app_dir / '05_model_fs_metrics'
        ensure_dir(out_dir)
        metric_map = [
            ('f1', 'F1-score'),
            ('accuracy', 'Accuracy'),
            ('precision', 'Precision'),
            ('recall', 'Recall'),
            ('auc', 'AUC'),
        ]
        for scenario in ['natural_holdout', 'balanced_holdout', 'legacy_holdout']:
            sub = eval_df[eval_df['scenario'].astype(str) == scenario].copy()
            if sub.empty:
                continue
            for metric, title_metric in metric_map:
                mat = np.full((len(METHOD_ORDER), len(MODEL_ORDER)), np.nan)
                for i, method in enumerate(METHOD_ORDER):
                    for j, model in enumerate(MODEL_ORDER):
                        row = sub[(sub['method'] == method) & (sub['model'] == model)]
                        if not row.empty:
                            mat[i, j] = smart_float(row.iloc[0][metric])
                out = out_dir / f'{app}_{scenario}_{metric}_heatmap.png'
                render_heatmap(mat, METHOD_ORDER, MODEL_ORDER,
                               f'{app} - Method × Model {title_metric} Heatmap ({scenario.replace("_", " ").title()})',
                               title_metric, out, cmap='YlGnBu', vmin=0.0, vmax=1.0)
                self.reporter.log(f'INFO: CREATED {out}')
                srcs = [Path(s) for s in sub['source'].astype(str).unique().tolist()]
                self.reporter.add('performance_heatmap', 'created', out, srcs, note=f'{metric} heatmap for {scenario}')

    def generate_auc_summaries(self, app: str, app_dir: Path, eval_df: pd.DataFrame) -> None:
        out_dir = app_dir / '06_roc'
        ensure_dir(out_dir)
        for scenario in ['balanced_holdout', 'natural_holdout', 'legacy_holdout']:
            sub = eval_df[eval_df['scenario'].astype(str) == scenario].copy()
            if sub.empty:
                continue
            combos = [f'{m}+{f}' for m in MODEL_ORDER for f in METHOD_ORDER]
            auc_map = {f"{r['model']}+{r['method']}": smart_float(r['auc']) for _, r in sub.iterrows()}
            vals = [auc_map.get(c, math.nan) for c in combos]
            fig, ax = plt.subplots(figsize=(12, 5.8), dpi=220)
            bars = ax.bar(np.arange(len(combos)), vals, color='#4C78A8')
            ax.set_xticks(np.arange(len(combos)))
            ax.set_xticklabels(combos, rotation=45, ha='right')
            ax.set_ylim(0, 1.1)
            ax.set_ylabel('AUC')
            set_title(ax, f'{app} • ROC AUC Summary ({scenario.replace("_", " ").title()})')
            for bar, val in zip(bars, vals):
                if pd.notna(val):
                    ax.text(bar.get_x()+bar.get_width()/2, val, f'{val:.4f}', ha='center', va='bottom', fontsize=8, rotation=90)
            fig.tight_layout()
            out = out_dir / f'{app}_ROC_AUC_summary_{scenario}.png'
            fig.savefig(out, bbox_inches='tight')
            plt.close(fig)
            srcs = [Path(s) for s in sub['source'].astype(str).unique().tolist()]
            self.reporter.log(f'INFO: CREATED {out}')
            self.reporter.add('roc_auc_summary', 'created', out, srcs, note=f'AUC summary for {scenario}')

    def generate_roc(self, app: str, app_dir: Path, eval_df: pd.DataFrame) -> None:
        out_dir = app_dir / '06_roc'
        ensure_dir(out_dir)
        pngs = self.loc.candidate_png(app)
        roc_src = first_existing(sorted([p for p in pngs if 'roc' in p.name.lower() and 'curve' in p.name.lower()], key=lambda x: len(str(x))))
        if roc_src:
            out = out_dir / f'{app}_ROC_pipeline_original{roc_src.suffix.lower()}'
            try:
                shutil.copy2(roc_src, out)
                self.reporter.log(f'INFO: COPIED {out}')
                self.reporter.add('roc_original', 'copied', out, [roc_src], note='Original ROC image generated by pipeline')
            except Exception as e:
                self.reporter.log(f'WARNING: [{app}] failed to copy original ROC image: {e}')
        else:
            self.reporter.log(f'WARNING: [{app}] Original ROC curve image not found.')

    def generate_confusion_matrices(self, app: str, app_dir: Path, eval_df: pd.DataFrame) -> None:
        out_dir = app_dir / '07_confusion_matrix'
        ensure_dir(out_dir)
        # Strategy 1: scan JSON/CSV for TN/FP/FN/TP with app/method/model/scenario markers.
        conf_rows = self.collect_confusion_rows(app)
        for scenario in ['natural_holdout', 'balanced_holdout', 'legacy_holdout']:
            scenario_eval = eval_df[eval_df['scenario'].astype(str) == scenario].copy()
            if scenario_eval.empty:
                continue
            best = scenario_eval.sort_values('f1', ascending=False).head(1)
            if best.empty:
                continue
            br = best.iloc[0]
            method = str(br['method'])
            model = str(br['model'])
            chosen = conf_rows[(conf_rows['scenario'] == scenario) & (conf_rows['method'] == method) & (conf_rows['model'] == model)] if not conf_rows.empty else pd.DataFrame()
            if chosen.empty:
                # fallback to any original image matching scenario/model/method
                copied = self.copy_original_confusion_image(app, out_dir, scenario, method, model)
                if not copied:
                    self.reporter.log(f'WARNING: [{app}] confusion matrix not found for best {scenario} ({model}+{method}).')
                continue
            r = chosen.iloc[0]
            cm = np.array([[int(r['tn']), int(r['fp'])], [int(r['fn']), int(r['tp'])]], dtype=int)
            subtitle = f'Best model: {model}+{method} | Scenario: {scenario.replace("_", " ")}'
            out = out_dir / f'{app}_confusion_matrix_best_{scenario}.png'
            render_confusion_matrix(cm, ['Benign', 'Malicious'], f'{app} - Best Model Confusion Matrix', subtitle, out)
            self.reporter.log(f'INFO: CREATED {out}')
            self.reporter.add('confusion_matrix', 'created', out, [Path(str(r['source']))], note='Best-model confusion matrix')

    def collect_confusion_rows(self, app: str) -> pd.DataFrame:
        files = self.loc.candidate_csv_json(app)
        rows: List[Dict[str, Any]] = []
        for p in files:
            name = p.name.lower()
            if p.suffix.lower() == '.csv':
                df = safe_read_csv(p)
                if df is None or df.empty:
                    continue
                cols = {c.lower(): c for c in df.columns}
                tn_col = cols.get('tn') or cols.get('true_negative')
                fp_col = cols.get('fp') or cols.get('false_positive')
                fn_col = cols.get('fn') or cols.get('false_negative')
                tp_col = cols.get('tp') or cols.get('true_positive')
                if all([tn_col, fp_col, fn_col, tp_col]):
                    for _, row in df.iterrows():
                        rows.append({
                            'app': normalize_app(row[cols.get('app', '')]) or app,
                            'method': normalize_method(row[cols.get('method', '')] if 'method' in cols else None),
                            'model': normalize_model(row[cols.get('model', '')] if 'model' in cols else None),
                            'scenario': normalize_scenario(row[cols.get('evaluation', cols.get('scenario'))] if ('evaluation' in cols or 'scenario' in cols) else self._scenario_from_name(name)),
                            'tn': smart_float(row[tn_col]),
                            'fp': smart_float(row[fp_col]),
                            'fn': smart_float(row[fn_col]),
                            'tp': smart_float(row[tp_col]),
                            'source': str(p),
                        })
            elif p.suffix.lower() == '.json':
                try:
                    obj = load_json(p)
                except Exception:
                    continue
                rows.extend(self._extract_confusion_from_json(obj, p, app))
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(rows)
        for col in ['app', 'method', 'model', 'scenario']:
            if col in df.columns:
                df[col] = df[col].fillna('').astype(str)
        return df.drop_duplicates(subset=['app', 'method', 'model', 'scenario'], keep='first')

    def _scenario_from_name(self, name: str) -> Optional[str]:
        for k in ['natural', 'balanced', 'legacy']:
            if k in name:
                return normalize_scenario(k)
        return None

    def _extract_confusion_from_json(self, obj: Any, src: Path, app: str) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        def walk(x: Any, context: Dict[str, Any]):
            if isinstance(x, dict):
                low_keys = {str(k).lower(): k for k in x.keys()}
                tn_key = low_keys.get('tn') or low_keys.get('true_negative')
                fp_key = low_keys.get('fp') or low_keys.get('false_positive')
                fn_key = low_keys.get('fn') or low_keys.get('false_negative')
                tp_key = low_keys.get('tp') or low_keys.get('true_positive')
                ctx = dict(context)
                for lk, orig in low_keys.items():
                    if lk == 'app':
                        ctx['app'] = normalize_app(x[orig])
                    elif lk == 'method':
                        ctx['method'] = normalize_method(x[orig])
                    elif lk == 'model':
                        ctx['model'] = normalize_model(x[orig])
                    elif lk in {'evaluation', 'scenario'}:
                        ctx['scenario'] = normalize_scenario(x[orig])
                if all([tn_key, fp_key, fn_key, tp_key]):
                    found.append({
                        'app': ctx.get('app') or app,
                        'method': ctx.get('method'),
                        'model': ctx.get('model'),
                        'scenario': ctx.get('scenario') or self._scenario_from_name(src.name.lower()),
                        'tn': smart_float(x[tn_key]),
                        'fp': smart_float(x[fp_key]),
                        'fn': smart_float(x[fn_key]),
                        'tp': smart_float(x[tp_key]),
                        'source': str(src),
                    })
                for v in x.values():
                    walk(v, ctx)
            elif isinstance(x, list):
                for item in x:
                    walk(item, context)
        walk(obj, {})
        return found

    def copy_original_confusion_image(self, app: str, out_dir: Path, scenario: str, method: str, model: str) -> bool:
        pngs = self.loc.candidate_png(app)
        for p in pngs:
            name = p.name.lower()
            tokens = [scenario.split('_')[0], method.lower(), model.lower(), 'conf']
            if all(t in name for t in [tokens[0], 'conf']) and (method.lower() in name or model.lower() in name):
                out = out_dir / f'{app}_confusion_matrix_best_{scenario}{p.suffix.lower()}'
                try:
                    shutil.copy2(p, out)
                    self.reporter.log(f'INFO: COPIED {out}')
                    self.reporter.add('confusion_matrix', 'copied', out, [p], note='Original pipeline confusion matrix image')
                    return True
                except Exception:
                    return False
        return False


def write_requirements(path: Path) -> None:
    path.write_text('pandas\nmatplotlib\nnumpy\n', encoding='utf-8')


def write_readme(path: Path) -> None:
    path.write_text(
"""# HTTP/TLS Research Figure Generator (Rebuilt)

Script ini dibuat ulang dari awal untuk menghasilkan grafik penelitian HTTP dan TLS dari artefak pipeline.

## Fitur utama
- HTTP dan TLS diproses terpisah.
- Membuat grafik distribusi benign vs malicious.
- Membuat correlation table dan correlation heatmap (before/after bila tersedia).
- Membuat perbandingan sebelum vs sesudah label refinement.
- Membuat perbandingan train vs test.
- Membuat 12 gambar kombinasi model × feature selection per APP (`{APP}_{Model}_{FS}.png`).
- Membuat F1 comparison per skenario holdout.
- Membuat performance heatmap per skenario dan per metrik.
- Membuat ringkasan ROC AUC.
- Menyalin gambar ROC asli pipeline bila tersedia.
- Menambahkan confusion matrix best model per skenario bila artefaknya ada.
- Menggunakan warna yang lebih ramah dibaca, dengan warna teks otomatis putih/hitam agar kontras.

## Cara pakai
Jalankan dari root proyek yang memiliki folder `work_test`:

```powershell
pip install -r requirements_figures.txt
python tools/research_figures/generate_research_figures.py --root .
```

Output default akan disimpan ke:

```text
research_figures/
```

## Opsi
- `--root` : root proyek.
- `--output-dir` : folder output.
- `--scan-csv` : placeholder untuk pembacaan train/test besar di versi mendatang.

## Catatan penting
1. Script ini tidak mengarang ROC curve dari angka AUC saja.
2. Jika titik FPR/TPR tidak tersedia, script hanya membuat AUC summary dan/atau menyalin PNG ROC asli pipeline.
3. Confusion matrix diutamakan dari TN/FP/FN/TP bila tersedia. Jika tidak ada, script mencoba menyalin PNG confusion matrix asli pipeline.
4. Semua output dicatat pada `figure_generation_report.json`.
""", encoding='utf-8')


def main() -> None:
    parser = argparse.ArgumentParser(description='Generate research figures for HTTP/TLS pipeline artifacts.')
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[2], help='Project root containing work_test/')
    parser.add_argument('--output-dir', type=Path, default=None, help='Output figure directory (default: <root>/research_figures)')
    parser.add_argument('--scan-csv', action='store_true', help='Reserved for future large-CSV scanning logic')
    args = parser.parse_args()

    root = args.root.resolve()
    output_dir = args.output_dir.resolve() if args.output_dir else (root / 'research_figures').resolve()
    ensure_dir(output_dir)
    gen = FigureGenerator(root=root, output_dir=output_dir, scan_csv=args.scan_csv)
    gen.generate_all()
    count = len([x for x in gen.reporter.items if x.status in {'created', 'copied'}])
    print(f'\nCompleted: {count} image(s) -> {output_dir}')
    print('Check each APP/figure_generation_report.json for missing artifacts and source traceability.')


if __name__ == '__main__':
    main()
