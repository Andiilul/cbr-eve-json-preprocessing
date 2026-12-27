from __future__ import annotations

"""
Phase 13 - Model Training and Holdout Evaluation

Purpose:
- Do NOT read raw eve_<app>.jsonl.
- Do NOT load the full train/test files into RAM.
- Do NOT create another modeling dataset.
- Read bounded train/test samples from Phase 8 outputs.
- Use Phase 12 selected_features.json.
- Train/evaluate:
    DT, RFC, LSVC, XGB when available
  using feature sets:
    MI, RFE, PCA

Input:
    phase8/train.csv or train.csv.gz/jsonl/jsonl.gz
    phase8/test.csv or test.csv.gz/jsonl/jsonl.gz
    phase11/modeling_manifest.json
    phase12/selected_features.json

Output:
    phase13_<app>_results_comparison.csv
    phase13_<app>_summary.json
    phase13_<app>_<model>_summary.json

Generic aliases:
    results_comparison.csv
    summary.json
"""


import csv
import gzip
import hashlib
import json
import math
import os
import sys
import threading
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence

import numpy as np
import pandas as pd

from sklearn.base import clone
from sklearn.decomposition import PCA
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, precision_score, recall_score, roc_auc_score, roc_curve
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import LinearSVC
from sklearn.tree import DecisionTreeClassifier

try:
    from xgboost import XGBClassifier  # type: ignore
except Exception:
    XGBClassifier = None

try:
    import joblib  # type: ignore
except Exception:
    joblib = None

try:
    from threadpoolctl import threadpool_limits  # type: ignore
except Exception:
    threadpool_limits = None

from ..feature_policy import (
    MODEL_FORBIDDEN_EXACT,
    MODEL_FORBIDDEN_PREFIXES,
    MODEL_FORBIDDEN_SUFFIXES,
    assert_no_forbidden_model_features,
    forbidden_model_features,
    is_forbidden_model_feature,
)
from ..io_utils import file_size_bytes, file_size_gib, now_iso, read_json, write_json


VALID_APPS = {"http", "tls", "dns", "ssh"}

_LOGICAL_CPU = max(1, os.cpu_count() or 8)
_RESERVED_THREADS = 2 if _LOGICAL_CPU >= 8 else 1
_WORKER_THREADS = max(1, _LOGICAL_CPU - _RESERVED_THREADS)
_INNER_THREADS = 1

os.environ.setdefault("OMP_NUM_THREADS", str(_INNER_THREADS))
os.environ.setdefault("OPENBLAS_NUM_THREADS", str(_INNER_THREADS))
os.environ.setdefault("MKL_NUM_THREADS", str(_INNER_THREADS))
os.environ.setdefault("VECLIB_MAXIMUM_THREADS", str(_INNER_THREADS))
os.environ.setdefault("NUMEXPR_NUM_THREADS", str(_INNER_THREADS))


# ============================================================
# Console heartbeat
# ============================================================

_CONSOLE_WRITE_LOCK = threading.Lock()


def _format_elapsed(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _short_error(exc: BaseException, max_chars: int = 160) -> str:
    message = str(exc).strip() or exc.__class__.__name__
    message = " ".join(message.split())
    return message if len(message) <= max_chars else message[: max_chars - 3] + "..."


class _StageHeartbeat:
    """Render one replaceable console line, then preserve its final status."""

    def __init__(
        self,
        render: Callable[[float], str],
        *,
        interval_seconds: float = 10.0,
    ) -> None:
        self.render = render
        self.interval_seconds = max(1.0, float(interval_seconds))
        self.started_at = 0.0
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._active = False

    @property
    def elapsed_seconds(self) -> float:
        if self.started_at <= 0:
            return 0.0
        return time.perf_counter() - self.started_at

    def _emit(self, *, suffix: Optional[str] = None, newline: bool = False) -> None:
        message = self.render(self.elapsed_seconds)
        if suffix:
            message = f"{message} | {suffix}"
        with _CONSOLE_WRITE_LOCK:
            sys.stdout.write("\r\033[2K" + message + ("\n" if newline else ""))
            sys.stdout.flush()

    def _loop(self) -> None:
        while not self._stop_event.wait(self.interval_seconds):
            if self._active:
                self._emit()

    def start(self) -> "_StageHeartbeat":
        if self._active:
            return self
        self.started_at = time.perf_counter()
        self._stop_event.clear()
        self._active = True
        self._emit()
        self._thread = threading.Thread(
            target=self._loop,
            name="phase13-heartbeat",
            daemon=True,
        )
        self._thread.start()
        return self

    def refresh(self) -> None:
        if self._active:
            self._emit()

    def finish(self, suffix: str = "Complete") -> None:
        if not self._active:
            return
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=max(1.0, self.interval_seconds + 1.0))
        self._emit(suffix=suffix, newline=True)
        self._active = False

    def complete(self) -> None:
        self.finish("Complete")

    def fail(self, exc: BaseException) -> None:
        self.finish(f"Failed: {_short_error(exc)}")


# ============================================================
# Final leakage guard
# ============================================================

FORBIDDEN_EXACT = set(MODEL_FORBIDDEN_EXACT)
FORBIDDEN_PREFIXES = MODEL_FORBIDDEN_PREFIXES
FORBIDDEN_SUFFIXES = MODEL_FORBIDDEN_SUFFIXES



# ============================================================
# Helpers
# ============================================================

def _normalize_app(app: str) -> str:
    app = str(app).strip().lower()
    if app not in VALID_APPS:
        raise ValueError(f"Invalid app={app!r}. Expected one of {sorted(VALID_APPS)}")
    return app


def _phase_dir(phase_dir: Path, sibling: str) -> Path:
    return Path(phase_dir).parent / sibling


def _read_optional_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = read_json(path, default={}, required=False)
    return data if isinstance(data, dict) else {}


def _write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _copy_file(src: Path, dst: Path) -> None:
    if not src.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes())


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except Exception:
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        out = float(value)
        return out if math.isfinite(out) else default
    except Exception:
        return default


def _count_text_lines(path: Path) -> Optional[int]:
    try:
        if not path.exists() or not path.is_file():
            return None
        opener = gzip.open if "".join(path.suffixes).lower().endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8", errors="ignore", newline="") as f:
            return sum(1 for _ in f)
    except Exception:
        return None


def _small_file_entry(path: Path, *, data_rows: Optional[int] = None) -> dict[str, Any]:
    return {
        "path": str(path),
        "physical_lines": _count_text_lines(path),
        "data_rows": None if data_rows is None else int(data_rows),
        "size_bytes": int(file_size_bytes(path)),
        "line_count_method": "small_file_line_count",
    }



_PHASE13_CHECKPOINT_VERSION = 1


def _json_safe(value: Any) -> Any:
    """Convert NumPy/Pandas/Path values into JSON-serializable primitives."""
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return value


def _append_jsonl_fsync(path: Path, payload: dict[str, Any]) -> None:
    """
    Append one complete JSON event and force it to disk.

    JSONL is used instead of a JSON array because appending one independent
    line is crash-safe and does not require rewriting the entire checkpoint.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(
        _json_safe(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(line)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write a normal JSON progress file atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    write_json(_json_safe(payload), tmp)
    os.replace(tmp, path)


def _phase13_combo_key(method: Any, model_name: Any) -> str:
    return f"{str(method).upper()}::{str(model_name).upper()}"


def _phase13_file_identity(path: Optional[Path]) -> dict[str, Any]:
    if path is None:
        return {"path": None, "exists": False, "size_bytes": 0, "mtime_ns": 0}
    p = Path(path)
    try:
        stat = p.stat()
        return {
            "path": str(p.resolve(strict=False)),
            "exists": True,
            "size_bytes": int(stat.st_size),
            "mtime_ns": int(stat.st_mtime_ns),
        }
    except OSError:
        return {
            "path": str(p.resolve(strict=False)),
            "exists": False,
            "size_bytes": 0,
            "mtime_ns": 0,
        }


def _phase13_checkpoint_signature(payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        _json_safe(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _load_phase13_checkpoint(
    path: Path,
    *,
    signature: str,
) -> tuple[
    dict[str, dict[int, dict[str, float]]],
    dict[str, dict[str, Any]],
    list[str],
]:
    """
    Load valid events for the current run signature.

    Latest duplicate events win. Corrupt/truncated final lines are ignored with
    a warning, allowing recovery after abrupt shutdown.
    """
    fold_metrics: dict[str, dict[int, dict[str, float]]] = {}
    completed_combos: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []

    if not path.exists():
        return fold_metrics, completed_combos, warnings

    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        warnings.append(f"Checkpoint could not be read: {exc!r}")
        return fold_metrics, completed_combos, warnings

    for line_number, raw in enumerate(lines, start=1):
        raw = raw.strip()
        if not raw:
            continue
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            warnings.append(
                f"Checkpoint line {line_number} is incomplete/corrupt and was ignored."
            )
            continue

        if not isinstance(event, dict):
            continue
        if event.get("signature") != signature:
            continue
        if int(event.get("checkpoint_version", 0) or 0) != _PHASE13_CHECKPOINT_VERSION:
            continue

        event_type = str(event.get("event") or "")
        combo_key = str(event.get("combo_key") or "")
        if not combo_key:
            continue

        if event_type == "cv_fold_complete":
            fold_index = _safe_int(event.get("fold"), 0)
            metrics = event.get("metrics")
            if fold_index > 0 and isinstance(metrics, dict):
                fold_metrics.setdefault(combo_key, {})[fold_index] = {
                    str(k): float(v)
                    for k, v in metrics.items()
                    if isinstance(v, (int, float)) and math.isfinite(float(v))
                }

        elif event_type == "combo_complete":
            row = event.get("row")
            if isinstance(row, dict):
                completed_combos[combo_key] = event

    return fold_metrics, completed_combos, warnings


def _write_phase13_partial_state(
    *,
    app: str,
    signature: str,
    expected_combos: int,
    rows: list[dict[str, Any]],
    prediction_summaries: list[dict[str, Any]],
    progress_path: Path,
    partial_results_path: Path,
    checkpoint_path: Path,
    status: str,
) -> None:
    """
    Materialize current checkpoint state after every completed combination.

    The JSONL file remains the append-only source of truth. This progress JSON
    and partial CSV are convenience artifacts for inspection.
    """
    payload = {
        "phase": 13,
        "app": app,
        "updated_at": now_iso(),
        "status": status,
        "signature": signature,
        "checkpoint_version": _PHASE13_CHECKPOINT_VERSION,
        "checkpoint_path": str(checkpoint_path),
        "completed_combinations": int(len(rows)),
        "expected_combinations": int(expected_combos),
        "prediction_summary_rows": int(len(prediction_summaries)),
        "results": rows,
    }
    _atomic_write_json(progress_path, payload)

    if rows:
        fieldnames: list[str] = []
        for row in rows:
            for key in row:
                if key not in fieldnames:
                    fieldnames.append(key)
        _write_csv(partial_results_path, rows, fieldnames)
    else:
        _write_csv(partial_results_path, [], ["App", "Method", "Model"])



def _sort_rows_by_metric(rows: list[dict[str, Any]], metric: str, *, top_n: int = 10) -> list[dict[str, Any]]:
    def key(row: dict[str, Any]) -> tuple[float, float, float]:
        return (
            _safe_float(row.get(metric), -1.0),
            _safe_float(row.get(metric.replace("f1_attack", "auc")), -1.0),
            _safe_float(row.get("f1_attack"), -1.0),
        )

    return sorted(rows, key=key, reverse=True)[: int(top_n)]


def _best_by_metric(rows: list[dict[str, Any]], metric: str) -> Optional[dict[str, Any]]:
    top = _sort_rows_by_metric(rows, metric, top_n=1)
    return top[0] if top else None


def _compact_result_row(row: dict[str, Any]) -> dict[str, Any]:
    keep = [
        "App", "Method", "Model", "cv_folds", "train_rows", "train_features",
        "input_features", "model_features",
        "pca_components_requested", "pca_components_used",
        "accuracy", "precision_attack", "recall_attack", "f1_attack", "auc",
        "holdout_kind", "holdout_accuracy", "holdout_precision_attack",
        "holdout_recall_attack", "holdout_f1_attack", "holdout_auc",
        "natural_holdout_accuracy", "natural_holdout_precision_attack",
        "natural_holdout_recall_attack", "natural_holdout_f1_attack", "natural_holdout_auc",
        "balanced_holdout_accuracy", "balanced_holdout_precision_attack",
        "balanced_holdout_recall_attack", "balanced_holdout_f1_attack", "balanced_holdout_auc",
        "natural_test_rows", "balanced_test_rows", "elapsed_seconds",
    ]
    return {k: row.get(k) for k in keep if k in row}


def _write_phase13_manifest(
    *,
    app: str,
    phase_dir: Path,
    status: str,
    summary_path: Path,
    results_path: Path,
    prediction_summary_path: Path,
    manifest_path: Path,
    rows: int,
    warnings: list[str],
) -> None:
    write_json({
        "phase": 13,
        "app": app,
        "created_at": now_iso(),
        "status": status,
        "files": {
            "results_comparison": str(results_path),
            "results_comparison_alias": str(phase_dir / "results_comparison.csv"),
            "holdout_prediction_summary": str(prediction_summary_path),
            "holdout_prediction_summary_alias": str(phase_dir / "holdout_prediction_summary.json"),
            "summary": str(summary_path),
            "summary_alias": str(phase_dir / "summary.json"),
            "manifest": str(manifest_path),
        },
        "summary": {
            "results_rows": int(rows),
            "warnings_count": int(len(warnings)),
        },
    }, manifest_path)


def _limit_threads(limit: Optional[int]):
    if threadpool_limits is None or limit is None:
        return nullcontext()
    try:
        lim = int(limit)
    except Exception:
        return nullcontext()
    if lim <= 0:
        return nullcontext()
    return threadpool_limits(limits=lim)


def _is_forbidden_feature(name: Any, target_col: str) -> bool:
    return is_forbidden_model_feature(name, target_col)


def _unique_keep_order(values: Iterable[Any]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for v in values:
        s = str(v).strip()
        if not s or s in seen:
            continue
        out.append(s)
        seen.add(s)
    return out


def _normalize_model_name(name: Any) -> str:
    """
    Accept both old config names and compact model names.

    Old config:
        decision_tree, random_forest, linear_svc, xgboost

    Phase 13 internal names:
        DT, RFC, LSVC, XGB
    """
    raw = str(name or "").strip()
    key = raw.lower().replace("-", "_").replace(" ", "_")

    mapping = {
        "dt": "DT",
        "decision_tree": "DT",
        "decisiontree": "DT",
        "tree": "DT",

        "rfc": "RFC",
        "rf": "RFC",
        "random_forest": "RFC",
        "randomforest": "RFC",

        "lsvc": "LSVC",
        "linear_svc": "LSVC",
        "linearsvc": "LSVC",
        "linear_svm": "LSVC",

        "xgb": "XGB",
        "xgboost": "XGB",
        "xgbclassifier": "XGB",
    }

    return mapping.get(key, raw.upper())


def _normalize_model_list(values: Iterable[Any]) -> list[str]:
    return _unique_keep_order(_normalize_model_name(v) for v in values)


def _compression_for_path(path: Path) -> Optional[str]:
    suffixes = "".join(path.suffixes).lower()
    return "gzip" if suffixes.endswith(".gz") else None


def _is_jsonl(path: Path) -> bool:
    suffixes = "".join(path.suffixes).lower()
    return ".jsonl" in suffixes or suffixes.endswith(".ndjson") or suffixes.endswith(".ndjson.gz")


def _stable_hash(value: Any, mod: int = 1_000_000) -> int:
    h = hashlib.blake2b(str(value).encode("utf-8", errors="ignore"), digest_size=8).digest()
    return int.from_bytes(h, "big") % int(mod)


def _target_series(df: pd.DataFrame, target_col: str) -> pd.Series:
    if target_col not in df.columns:
        raise RuntimeError(f"Target column missing: {target_col}")
    y = pd.to_numeric(df[target_col], errors="coerce").fillna(0).astype(int)
    return (y == 1).astype(np.int8)


def _series_to_numeric(s: pd.Series) -> pd.Series:
    if pd.api.types.is_bool_dtype(s):
        return s.astype(np.int8)

    if pd.api.types.is_numeric_dtype(s):
        return pd.to_numeric(s, errors="coerce").replace([np.inf, -np.inf], np.nan).fillna(0)

    low = s.astype("string").str.strip().str.lower()
    bool_map = {"true": 1, "false": 0, "yes": 1, "no": 0, "y": 1, "n": 0}
    mapped = low.map(bool_map)
    coerced = pd.to_numeric(low, errors="coerce")
    mask = coerced.isna() & mapped.notna()
    if mask.any():
        coerced.loc[mask] = mapped.loc[mask]
    return coerced.replace([np.inf, -np.inf], np.nan).fillna(0)


def _numeric_X_y(
    df: pd.DataFrame,
    *,
    target_col: str,
    features: list[str],
) -> tuple[pd.DataFrame, pd.Series, dict[str, Any]]:
    if df.empty:
        raise RuntimeError("Input sample is empty.")
    y = _target_series(df, target_col)
    if y.nunique(dropna=True) < 2:
        raise RuntimeError(f"Target has one class: {y.value_counts().to_dict()}")

    used: list[str] = []
    non_numeric: list[str] = []
    constant: list[str] = []
    forbidden: list[str] = []

    X = pd.DataFrame(index=df.index)

    for feature in features:
        if feature not in df.columns:
            continue

        if _is_forbidden_feature(feature, target_col):
            forbidden.append(feature)
            continue

        s = _series_to_numeric(df[feature])
        if s.notna().mean() <= 0:
            non_numeric.append(feature)
            continue

        s = s.replace([np.inf, -np.inf], np.nan).fillna(0)
        if s.nunique(dropna=True) <= 1:
            constant.append(feature)
            continue

        X[feature] = s.astype(np.float32)
        used.append(feature)

    if X.empty:
        raise RuntimeError("No usable numeric no-leak features remain for training.")

    info = {
        "requested_feature_count": int(len(features)),
        "used_feature_count": int(len(used)),
        "used_features": used,
        "forbidden_removed": forbidden,
        "non_numeric_dropped": non_numeric,
        "constant_dropped": constant,
        "target_counts": {str(k): int(v) for k, v in y.value_counts(dropna=False).sort_index().to_dict().items()},
    }
    return X, y, info


def _align_X_to_train(df: pd.DataFrame, *, target_col: str, train_features: list[str]) -> tuple[pd.DataFrame, pd.Series]:
    y = _target_series(df, target_col)
    X = pd.DataFrame(index=df.index)

    for feature in train_features:
        if feature in df.columns:
            X[feature] = _series_to_numeric(df[feature]).replace([np.inf, -np.inf], np.nan).fillna(0).astype(np.float32)
        else:
            X[feature] = np.float32(0)

    return X, y


def _read_selected_features(path: Path) -> dict[str, Any]:
    data = _read_optional_json(path)
    if not data:
        return {}
    if "feature_sets" in data and isinstance(data.get("feature_sets"), dict):
        return data["feature_sets"]
    return data


def _feature_sets_from_phase12(phase12_dir: Path) -> tuple[dict[str, Any], Optional[Path]]:
    """
    Load the canonical Phase 12 feature-set contract.

    `feature_sets.json` must be preferred over `selected_features.json`.
    The latter contains PCA feature columns but may not contain
    `PCA.n_components`, which previously caused Phase 13 to fall back to
    the legacy local default of 10 components.
    """
    preferred = [
        phase12_dir / "feature_sets.json",
        *sorted(phase12_dir.glob("phase12_*_feature_sets.json")),
        *sorted(phase12_dir.glob("*feature_sets*.json")),
    ]
    compatibility_fallbacks = [
        phase12_dir / "selected_features.json",
        *sorted(phase12_dir.glob("phase12_*_selected_features.json")),
        *sorted(phase12_dir.glob("*selected_features*.json")),
    ]

    seen: set[Path] = set()
    for path in [*preferred, *compatibility_fallbacks]:
        resolved = path.resolve(strict=False)
        if resolved in seen:
            continue
        seen.add(resolved)

        if not path.exists():
            continue

        data = _read_selected_features(path)
        if data:
            return data, path

    return {}, None




def _phase12_diagnostics(phase12_dir: Path, feature_sets_path: Optional[Path]) -> dict[str, Any]:
    """Read lightweight Phase 12 status so Phase 13 skip reasons are explainable."""
    summary_candidates = [
        phase12_dir / "summary.json",
        *sorted(phase12_dir.glob("*summary*.json")),
    ]
    selected_candidates = [
        phase12_dir / "selected_features.json",
        phase12_dir / "feature_sets.json",
        *sorted(phase12_dir.glob("*selected_features*.json")),
        *sorted(phase12_dir.glob("*feature_sets*.json")),
    ]

    summary: dict[str, Any] = {}
    summary_path: Optional[Path] = None
    for path in summary_candidates:
        if path.exists():
            data = _read_optional_json(path)
            if data:
                summary = data
                summary_path = path
                break

    selected: dict[str, Any] = {}
    selected_path: Optional[Path] = feature_sets_path
    if selected_path is not None and selected_path.exists():
        selected = _read_optional_json(selected_path)
    else:
        for path in selected_candidates:
            if path.exists():
                data = _read_optional_json(path)
                if data:
                    selected = data
                    selected_path = path
                    break

    # Keep this compact; the full Phase 12 files remain on disk.
    return {
        "summary_path": str(summary_path) if summary_path else None,
        "selected_features_path": str(selected_path) if selected_path else None,
        "status": summary.get("status") or selected.get("status"),
        "skip_reason": summary.get("skip_reason") or selected.get("skip_reason"),
        "warnings": summary.get("warnings") or selected.get("warnings") or [],
        "target_column": summary.get("target_column") or selected.get("target_column"),
        "sample_info": summary.get("sample_info"),
        "prep_info": summary.get("prep_info"),
        "phase8_label_diagnostics": summary.get("phase8_label_diagnostics"),
        "selected_counts": {
            "MI": len(selected.get("MI", [])) if isinstance(selected.get("MI"), list) else 0,
            "RFE": len(selected.get("RFE", [])) if isinstance(selected.get("RFE"), list) else 0,
            "PCA_feature_columns": (
                len(selected.get("PCA_feature_columns", []))
                if isinstance(selected.get("PCA_feature_columns"), list)
                else 0
            ),
        },
    }


def _phase8_label_diagnostics(phase8_dir: Path) -> dict[str, Any]:
    """Read Phase 8 label/split diagnostics without touching train/test data."""
    export_summary_path = phase8_dir / "export_summary.json"
    split_summary_path = phase8_dir / "split_summary.json"
    export_summary = _read_optional_json(export_summary_path)
    split_summary = _read_optional_json(split_summary_path)

    return {
        "export_summary_path": str(export_summary_path) if export_summary_path.exists() else None,
        "split_summary_path": str(split_summary_path) if split_summary_path.exists() else None,
        "target_counts": export_summary.get("target_counts"),
        "target_alert_counts": export_summary.get("target_alert_counts"),
        "train_target_counts": export_summary.get("train_target_counts") or split_summary.get("train_target_counts"),
        "test_target_counts": export_summary.get("test_target_counts") or split_summary.get("test_target_counts"),
        "target_counts_by_split": export_summary.get("target_counts_by_split") or split_summary.get("target_counts_by_split"),
        "target_alert_counts_by_split": export_summary.get("target_alert_counts_by_split") or split_summary.get("target_alert_counts_by_split"),
        "label_source_counts": export_summary.get("label_source_counts"),
        "label_source_counts_by_split": export_summary.get("label_source_counts_by_split") or split_summary.get("label_source_counts_by_split"),
        "alert_policy_counts": export_summary.get("alert_policy_counts") or split_summary.get("alert_policy_counts"),
        "split_warnings": export_summary.get("split_warnings") or split_summary.get("split_warnings") or [],
    }

def _target_col_from_manifest(manifest: dict[str, Any]) -> str:
    return str(manifest.get("target_column") or "Target_refined")


def _split_paths_from_manifest(phase8_dir: Path, phase11_manifest: dict[str, Any]) -> tuple[Optional[Path], Optional[Path]]:
    ds = phase11_manifest.get("dataset_files")
    if isinstance(ds, dict):
        train = ds.get("train")
        test = ds.get("test")
        train_path = Path(train["path"]) if isinstance(train, dict) and train.get("path") else None
        test_path = Path(test["path"]) if isinstance(test, dict) and test.get("path") else None
        if train_path or test_path:
            return train_path, test_path

    export_summary = _read_optional_json(phase8_dir / "export_summary.json")
    train = export_summary.get("train_path")
    test = export_summary.get("test_path")
    if train or test:
        return Path(train) if train else None, Path(test) if test else None

    split_summary = _read_optional_json(phase8_dir / "split_summary.json")
    train = split_summary.get("train_path")
    test = split_summary.get("test_path")
    if train or test:
        return Path(train) if train else None, Path(test) if test else None

    train_path = None
    test_path = None
    for name in ("train.csv", "train.csv.gz", "train.jsonl", "train.jsonl.gz"):
        p = phase8_dir / name
        if p.exists():
            train_path = p
            break

    for name in ("test.csv", "test.csv.gz", "test.jsonl", "test.jsonl.gz"):
        p = phase8_dir / name
        if p.exists():
            test_path = p
            break

    return train_path, test_path


def _method_features(feature_sets: dict[str, Any], method: str) -> list[str]:
    method = method.upper()
    if method in {"MI", "RFE"}:
        value = feature_sets.get(method, [])
        if isinstance(value, list):
            return _unique_keep_order(value)
        return []

    if method == "PCA":
        pca_cfg = feature_sets.get("PCA")
        if isinstance(pca_cfg, dict):
            value = pca_cfg.get("feature_columns") or feature_sets.get("PCA_feature_columns")
            if isinstance(value, list):
                return _unique_keep_order(value)
        value = feature_sets.get("PCA_feature_columns")
        if isinstance(value, list):
            return _unique_keep_order(value)
        return []

    return []


def _phase12_pca_components(
    feature_sets: dict[str, Any],
    *,
    phase12_dir: Path,
    feature_sets_path: Optional[Path],
    fallback: int,
) -> tuple[int, str, bool]:
    """
    Resolve the PCA component count produced by Phase 12.

    Resolution order:
    1. `PCA.n_components` from the loaded feature-set contract.
    2. `n_components` from Phase 12 `pca_meta.json`.
    3. Local configuration fallback, accompanied by an explicit warning flag.

    Returns:
        (component_count, source_description, fallback_used)
    """
    fallback = max(1, int(fallback))

    pca_cfg = feature_sets.get("PCA")
    if isinstance(pca_cfg, dict):
        try:
            value = int(pca_cfg.get("n_components"))
            if value > 0:
                source = str(feature_sets_path) if feature_sets_path else "Phase 12 feature_sets"
                return value, source, False
        except (TypeError, ValueError):
            pass

    pca_meta_candidates = [
        phase12_dir / "pca_meta.json",
        *sorted(phase12_dir.glob("phase12_*_pca_meta.json")),
        *sorted(phase12_dir.glob("*pca_meta*.json")),
    ]

    seen: set[Path] = set()
    for path in pca_meta_candidates:
        resolved = path.resolve(strict=False)
        if resolved in seen:
            continue
        seen.add(resolved)

        if not path.exists():
            continue

        meta = _read_optional_json(path)
        try:
            value = int(meta.get("n_components"))
        except (TypeError, ValueError):
            value = 0

        if value > 0:
            return value, str(path), False

    return fallback, "config.modeling.pca_default_n_components", True


def _all_needed_features(feature_sets: dict[str, Any], methods: list[str], target_col: str) -> list[str]:
    out: list[str] = []
    for method in methods:
        out.extend(_method_features(feature_sets, method))
    return [x for x in _unique_keep_order(out) if not _is_forbidden_feature(x, target_col)]


# ============================================================
# Chunked sample loading
# ============================================================

def _iter_chunks(path: Path, *, wanted_cols: list[str], chunksize: int) -> Iterable[pd.DataFrame]:
    wanted = set(str(x) for x in wanted_cols if str(x).strip())
    chunksize = max(1_000, int(chunksize))

    if _is_jsonl(path):
        compression = _compression_for_path(path)
        try:
            reader = pd.read_json(path, lines=True, chunksize=chunksize, compression=compression)
            for chunk in reader:
                cols = [c for c in chunk.columns if str(c) in wanted]
                if cols:
                    yield chunk[cols].copy()
        except Exception:
            return
        return

    compression = _compression_for_path(path)
    try:
        reader = pd.read_csv(
            path,
            chunksize=chunksize,
            compression=compression,
            usecols=lambda c: str(c) in wanted,
        )
        for chunk in reader:
            if not chunk.empty:
                yield chunk
    except Exception:
        try:
            reader = pd.read_csv(path, chunksize=chunksize, compression=compression)
            for chunk in reader:
                cols = [c for c in chunk.columns if str(c) in wanted]
                if cols:
                    yield chunk[cols].copy()
        except Exception:
            return


def _class_counts_from_df(df: pd.DataFrame, target_col: str) -> dict[str, int]:
    if df.empty or target_col not in df.columns:
        return {}
    y = pd.to_numeric(df[target_col], errors="coerce").fillna(0).astype(int)
    y = (y == 1).astype(int)
    return {str(k): int(v) for k, v in y.value_counts(dropna=False).sort_index().to_dict().items()}


_SAMPLE_PRIORITY_COL = "__phase13_sample_priority__"


def _bottom_k_by_priority(
    current: pd.DataFrame,
    incoming: pd.DataFrame,
    *,
    limit: int,
    rng: np.random.Generator,
) -> pd.DataFrame:
    """Maintain an exact uniform bottom-k sample with one priority per row."""
    if limit <= 0 or incoming.empty:
        return current

    candidate = incoming.copy().reset_index(drop=True)
    candidate[_SAMPLE_PRIORITY_COL] = rng.random(len(candidate))

    if not current.empty and len(current) >= limit:
        threshold = float(current[_SAMPLE_PRIORITY_COL].max())
        candidate = candidate.loc[candidate[_SAMPLE_PRIORITY_COL] < threshold]
        if candidate.empty:
            return current

    combined = (
        pd.concat([current, candidate], ignore_index=True)
        if not current.empty
        else candidate
    )
    if len(combined) > limit:
        combined = combined.nsmallest(limit, _SAMPLE_PRIORITY_COL)
    return combined.reset_index(drop=True)


def _drop_sample_priority(df: pd.DataFrame) -> pd.DataFrame:
    return df.drop(columns=[_SAMPLE_PRIORITY_COL], errors="ignore")


def _strict_balance_guard(
    df: pd.DataFrame,
    *,
    target_col: str,
    requested_per_class: int,
    seen_by_class: Optional[dict[Any, Any]],
    seed: int,
    context: str,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """
    Enforce a strict 1:1 sample after the full source file has been scanned.

    Policy:
    - If malicious rows are below the requested quota, their available count
      becomes the cap for benign rows.
    - If benign rows are fewer than malicious rows, flag an anomaly warning
      and use the benign count as the cap so the sample remains 1:1.
    - Natural holdout samples never pass through this guard.
    """
    requested = max(0, int(requested_per_class or 0))
    pre_counts = _class_counts_from_df(df, target_col)

    seen_raw = seen_by_class or {}
    seen_benign = int(seen_raw.get(0, seen_raw.get("0", pre_counts.get("0", 0))) or 0)
    seen_malicious = int(seen_raw.get(1, seen_raw.get("1", pre_counts.get("1", 0))) or 0)

    kept_benign_before = int(pre_counts.get("0", 0) or 0)
    kept_malicious_before = int(pre_counts.get("1", 0) or 0)

    notes: list[str] = []
    guard_warnings: list[str] = []
    anomaly_benign_less_than_malicious = seen_benign < seen_malicious

    if anomaly_benign_less_than_malicious:
        guard_warnings.append(
            f"{context}: benign availability ({seen_benign:,}) is lower than "
            f"malicious availability ({seen_malicious:,}). This is unusual for "
            "the expected traffic distribution; verify labels and split artifacts."
        )

    if requested <= 0:
        effective_per_class = min(seen_benign, seen_malicious)
        cap_reason = "requested_quota_not_set"
    else:
        effective_per_class = min(requested, seen_benign, seen_malicious)
        if seen_benign == seen_malicious and seen_benign < requested:
            cap_reason = "both_classes_below_requested"
        elif seen_benign < min(requested, seen_malicious):
            cap_reason = "benign_shortfall_anomaly"
        elif seen_malicious < min(requested, seen_benign):
            cap_reason = "malicious_shortfall"
        else:
            cap_reason = "requested_quota"

    if seen_malicious < requested:
        notes.append(
            f"{context}: malicious availability ({seen_malicious:,}) is below "
            f"the requested per-class quota ({requested:,}); benign is capped "
            f"to {effective_per_class:,} rows."
        )

    if effective_per_class <= 0:
        guard_warnings.append(
            f"{context}: strict balancing cannot be completed because at least "
            "one class has zero available rows."
        )
        empty = df.iloc[0:0].copy()
        info = {
            "enabled": True,
            "context": context,
            "requested_per_class_rows": int(requested),
            "seen_by_class": {
                "0": int(seen_benign),
                "1": int(seen_malicious),
            },
            "kept_before_guard": {
                "0": int(kept_benign_before),
                "1": int(kept_malicious_before),
            },
            "effective_per_class_rows": 0,
            "kept_after_guard": {"0": 0, "1": 0},
            "strict_balance_satisfied": False,
            "cap_reason": cap_reason,
            "malicious_shortfall": bool(seen_malicious < requested),
            "benign_less_than_malicious_anomaly": bool(
                anomaly_benign_less_than_malicious
            ),
            "notes": notes,
            "warnings": guard_warnings,
        }
        return empty, info

    y = pd.to_numeric(df[target_col], errors="coerce").fillna(0).astype(int)
    y = (y == 1).astype(int)

    balanced_parts: list[pd.DataFrame] = []
    for cls in (0, 1):
        part = df.loc[y == cls]
        if len(part) < effective_per_class:
            guard_warnings.append(
                f"{context}: class {cls} retained only {len(part):,} rows before "
                f"the guard, below the effective cap {effective_per_class:,}."
            )
            effective_per_class = min(effective_per_class, int(len(part)))

    if effective_per_class <= 0:
        empty = df.iloc[0:0].copy()
        info = {
            "enabled": True,
            "context": context,
            "requested_per_class_rows": int(requested),
            "seen_by_class": {
                "0": int(seen_benign),
                "1": int(seen_malicious),
            },
            "kept_before_guard": {
                "0": int(kept_benign_before),
                "1": int(kept_malicious_before),
            },
            "effective_per_class_rows": 0,
            "kept_after_guard": {"0": 0, "1": 0},
            "strict_balance_satisfied": False,
            "cap_reason": "insufficient_retained_rows",
            "malicious_shortfall": bool(seen_malicious < requested),
            "benign_less_than_malicious_anomaly": bool(
                anomaly_benign_less_than_malicious
            ),
            "notes": notes,
            "warnings": guard_warnings,
        }
        return empty, info

    for cls in (0, 1):
        part = df.loc[y == cls]
        if len(part) > effective_per_class:
            part = part.sample(
                n=effective_per_class,
                random_state=int(seed) + cls,
                replace=False,
            )
        balanced_parts.append(part.copy())

    out = pd.concat(balanced_parts, ignore_index=True)
    out = out.sample(frac=1.0, random_state=int(seed) + 99).reset_index(drop=True)
    post_counts = _class_counts_from_df(out, target_col)

    strict_balance_satisfied = (
        int(post_counts.get("0", 0)) == int(effective_per_class)
        and int(post_counts.get("1", 0)) == int(effective_per_class)
    )
    if not strict_balance_satisfied:
        guard_warnings.append(
            f"{context}: strict balance guard ended with unequal classes: "
            f"{post_counts}."
        )

    info = {
        "enabled": True,
        "context": context,
        "requested_per_class_rows": int(requested),
        "seen_by_class": {
            "0": int(seen_benign),
            "1": int(seen_malicious),
        },
        "kept_before_guard": {
            "0": int(kept_benign_before),
            "1": int(kept_malicious_before),
        },
        "effective_per_class_rows": int(effective_per_class),
        "kept_after_guard": {
            "0": int(post_counts.get("0", 0)),
            "1": int(post_counts.get("1", 0)),
        },
        "strict_balance_satisfied": bool(strict_balance_satisfied),
        "cap_reason": cap_reason,
        "malicious_shortfall": bool(seen_malicious < requested),
        "benign_less_than_malicious_anomaly": bool(
            anomaly_benign_less_than_malicious
        ),
        "notes": notes,
        "warnings": guard_warnings,
    }
    return out, info


class _BalancedReservoir:
    """Uniform bottom-k sampling independently for each target class."""

    def __init__(self, *, per_class: int, seed: int) -> None:
        self.per_class = max(0, int(per_class))
        self.seed = int(seed)
        self.rng = np.random.default_rng(self.seed)
        self.parts: dict[int, pd.DataFrame] = {0: pd.DataFrame(), 1: pd.DataFrame()}
        self.seen: dict[int, int] = {0: 0, 1: 0}

    def add(self, df: pd.DataFrame, target_col: str) -> None:
        if df.empty or self.per_class <= 0 or target_col not in df.columns:
            return

        y = pd.to_numeric(df[target_col], errors="coerce").fillna(0).astype(int)
        y = (y == 1).astype(int)

        for cls in (0, 1):
            sub = df.loc[y == cls]
            if sub.empty:
                continue
            self.seen[cls] += int(len(sub))
            self.parts[cls] = _bottom_k_by_priority(
                self.parts[cls],
                sub,
                limit=self.per_class,
                rng=self.rng,
            )

    def dataframe(self, *, seed: Optional[int] = None) -> pd.DataFrame:
        parts = [
            _drop_sample_priority(part.copy())
            for part in self.parts.values()
            if part is not None and not part.empty
        ]
        if not parts:
            return pd.DataFrame()
        out = pd.concat(parts, ignore_index=True)
        return out.sample(
            frac=1.0,
            random_state=self.seed if seed is None else int(seed),
        ).reset_index(drop=True)

    def kept_counts(self, target_col: str) -> dict[str, int]:
        return _class_counts_from_df(self.dataframe(seed=self.seed), target_col)


class _NaturalReservoir:
    """Uniform global bottom-k sample preserving source class proportions."""

    def __init__(self, *, k: int, seed: int) -> None:
        self.k = max(0, int(k))
        self.seed = int(seed)
        self.rng = np.random.default_rng(self.seed)
        self.part = pd.DataFrame()
        self.seen_rows = 0
        self.seen: dict[int, int] = {0: 0, 1: 0}

    def add(self, df: pd.DataFrame, target_col: str) -> None:
        if df.empty or self.k <= 0:
            return

        if target_col in df.columns:
            y = pd.to_numeric(df[target_col], errors="coerce").fillna(0).astype(int)
            y = (y == 1).astype(int)
            counts = y.value_counts(dropna=False).to_dict()
            for cls in (0, 1):
                self.seen[cls] += int(counts.get(cls, 0))

        self.seen_rows += int(len(df))
        self.part = _bottom_k_by_priority(
            self.part,
            df,
            limit=self.k,
            rng=self.rng,
        )

    def dataframe(self, *, seed: Optional[int] = None) -> pd.DataFrame:
        if self.part.empty:
            return pd.DataFrame()
        out = _drop_sample_priority(self.part.copy())
        return out.sample(
            frac=1.0,
            random_state=self.seed if seed is None else int(seed),
        ).reset_index(drop=True)


def _collect_sample(
    *,
    path: Path,
    target_col: str,
    features: list[str],
    sample_rows: int,
    chunksize: int,
    seed: int,
    strategy: str = "balanced",
    per_class_rows: Optional[int] = None,
    progress_state: Optional[dict[str, Any]] = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    wanted = _unique_keep_order([target_col, *features])
    strategy = str(strategy or "balanced").strip().lower()
    requested_rows = max(0, int(sample_rows or 0))

    if strategy in {"natural", "random", "source", "original"}:
        sampler: Any = _NaturalReservoir(k=requested_rows, seed=seed)
        per_class_requested = None
        effective_strategy = "natural"
    else:
        per_class_requested = int(per_class_rows) if per_class_rows is not None else max(1, requested_rows // 2)
        sampler = _BalancedReservoir(per_class=per_class_requested, seed=seed)
        effective_strategy = "balanced"

    rows_scanned = 0
    chunks_read = 0

    if progress_state is not None:
        progress_state.update({
            "rows_scanned": 0,
            "chunks_read": 0,
            "collected_rows": 0,
            "kept_by_class": {"0": 0, "1": 0},
        })

    for chunk in _iter_chunks(path, wanted_cols=wanted, chunksize=chunksize):
        if chunk.empty or target_col not in chunk.columns:
            continue

        chunks_read += 1
        rows_scanned += int(len(chunk))
        sampler.add(chunk, target_col)

        if progress_state is not None:
            if isinstance(sampler, _BalancedReservoir):
                kept_0 = int(len(sampler.parts.get(0, pd.DataFrame())))
                kept_1 = int(len(sampler.parts.get(1, pd.DataFrame())))
            else:
                kept_counts = _class_counts_from_df(sampler.part, target_col)
                kept_0 = int(kept_counts.get("0", 0))
                kept_1 = int(kept_counts.get("1", 0))
            progress_state.update({
                "rows_scanned": int(rows_scanned),
                "chunks_read": int(chunks_read),
                "collected_rows": int(kept_0 + kept_1),
                "kept_by_class": {"0": kept_0, "1": kept_1},
            })

    out = sampler.dataframe(seed=seed)
    balance_guard: Optional[dict[str, Any]] = None
    if effective_strategy == "balanced":
        out, balance_guard = _strict_balance_guard(
            out,
            target_col=target_col,
            requested_per_class=int(per_class_requested or 0),
            seen_by_class=getattr(sampler, "seen", {}),
            seed=seed,
            context="Training sample",
        )

    if progress_state is not None:
        final_counts = _class_counts_from_df(out, target_col)
        progress_state.update({
            "rows_scanned": int(rows_scanned),
            "chunks_read": int(chunks_read),
            "collected_rows": int(len(out)),
            "kept_by_class": {
                "0": int(final_counts.get("0", 0)),
                "1": int(final_counts.get("1", 0)),
            },
        })
    info = {
        "path": str(path),
        "sampling_strategy": effective_strategy,
        "sampling_algorithm": "uniform_random_priority_bottom_k",
        "requested_rows": int(requested_rows),
        "requested_per_class_rows": int(per_class_requested) if per_class_requested is not None else None,
        "rows_scanned_streaming": int(rows_scanned),
        "chunks_read": int(chunks_read),
        "sample_rows": int(len(out)),
        "sample_seen_by_class": {str(k): int(v) for k, v in getattr(sampler, "seen", {}).items()},
        "sample_kept_by_class": _class_counts_from_df(out, target_col),
        "balance_guard": balance_guard,
    }
    return out, info


def _collect_dual_holdout_samples(
    *,
    path: Path,
    target_col: str,
    features: list[str],
    natural_rows: int,
    balanced_rows: int,
    balanced_per_class_rows: int,
    chunksize: int,
    seed: int,
    progress_state: Optional[dict[str, Any]] = None,
) -> tuple[pd.DataFrame, dict[str, Any], pd.DataFrame, dict[str, Any]]:
    """Collect natural and balanced holdout samples in a single streaming pass."""
    wanted = _unique_keep_order([target_col, *features])
    natural_rows = max(0, int(natural_rows or 0))
    balanced_rows = max(0, int(balanced_rows or 0))
    balanced_per_class_rows = int(balanced_per_class_rows or max(1, balanced_rows // 2))

    natural_sampler = _NaturalReservoir(k=natural_rows, seed=seed) if natural_rows > 0 else None
    balanced_sampler = (
        _BalancedReservoir(per_class=balanced_per_class_rows, seed=seed + 1000)
        if balanced_rows > 0 and balanced_per_class_rows > 0
        else None
    )

    rows_scanned = 0
    chunks_read = 0

    if progress_state is not None:
        progress_state.update({
            "rows_scanned": 0,
            "chunks_read": 0,
            "natural_collected": 0,
            "balanced_collected": 0,
            "balanced_kept_by_class": {"0": 0, "1": 0},
        })

    for chunk in _iter_chunks(path, wanted_cols=wanted, chunksize=chunksize):
        if chunk.empty or target_col not in chunk.columns:
            continue
        chunks_read += 1
        rows_scanned += int(len(chunk))
        if natural_sampler is not None:
            natural_sampler.add(chunk, target_col)
        if balanced_sampler is not None:
            balanced_sampler.add(chunk, target_col)

        if progress_state is not None:
            natural_collected = int(len(natural_sampler.part)) if natural_sampler is not None else 0
            if balanced_sampler is not None:
                kept_0 = int(len(balanced_sampler.parts.get(0, pd.DataFrame())))
                kept_1 = int(len(balanced_sampler.parts.get(1, pd.DataFrame())))
            else:
                kept_0 = 0
                kept_1 = 0
            progress_state.update({
                "rows_scanned": int(rows_scanned),
                "chunks_read": int(chunks_read),
                "natural_collected": natural_collected,
                "balanced_collected": int(kept_0 + kept_1),
                "balanced_kept_by_class": {"0": kept_0, "1": kept_1},
            })

    df_natural = natural_sampler.dataframe(seed=seed) if natural_sampler is not None else pd.DataFrame()
    df_balanced = balanced_sampler.dataframe(seed=seed + 1000) if balanced_sampler is not None else pd.DataFrame()

    balanced_guard: Optional[dict[str, Any]] = None
    if balanced_sampler is not None:
        df_balanced, balanced_guard = _strict_balance_guard(
            df_balanced,
            target_col=target_col,
            requested_per_class=int(balanced_per_class_rows),
            seen_by_class=getattr(balanced_sampler, "seen", {}),
            seed=seed + 1000,
            context="Balanced holdout",
        )

    if progress_state is not None:
        balanced_counts = _class_counts_from_df(df_balanced, target_col)
        progress_state.update({
            "rows_scanned": int(rows_scanned),
            "chunks_read": int(chunks_read),
            "natural_collected": int(len(df_natural)),
            "balanced_collected": int(len(df_balanced)),
            "balanced_kept_by_class": {
                "0": int(balanced_counts.get("0", 0)),
                "1": int(balanced_counts.get("1", 0)),
            },
        })

    common = {
        "path": str(path),
        "rows_scanned_streaming": int(rows_scanned),
        "chunks_read": int(chunks_read),
        "single_pass_dual_holdout_collection": True,
    }

    natural_info = {
        **common,
        "sampling_strategy": "natural",
        "sampling_algorithm": "uniform_random_priority_bottom_k",
        "requested_rows": int(natural_rows),
        "requested_per_class_rows": None,
        "sample_rows": int(len(df_natural)),
        "sample_seen_by_class": {str(k): int(v) for k, v in (getattr(natural_sampler, "seen", {}) if natural_sampler is not None else {}).items()},
        "sample_kept_by_class": _class_counts_from_df(df_natural, target_col),
    }

    balanced_info = {
        **common,
        "sampling_strategy": "balanced",
        "sampling_algorithm": "uniform_random_priority_bottom_k",
        "requested_rows": int(balanced_rows),
        "requested_per_class_rows": int(balanced_per_class_rows),
        "sample_rows": int(len(df_balanced)),
        "sample_seen_by_class": {str(k): int(v) for k, v in (getattr(balanced_sampler, "seen", {}) if balanced_sampler is not None else {}).items()},
        "sample_kept_by_class": _class_counts_from_df(df_balanced, target_col),
        "balance_guard": balanced_guard,
    }

    return df_natural, natural_info, df_balanced, balanced_info


# ============================================================
# Models and metrics
# ============================================================

def _build_models(seed: int, modeling_cfg: Any) -> dict[str, Any]:
    rfc_estimators = int(getattr(modeling_cfg, "rfc_estimators", 100) or 100)
    rfc_n_jobs = int(getattr(modeling_cfg, "rfc_n_jobs", _WORKER_THREADS) or _WORKER_THREADS)
    rfc_max_depth = getattr(modeling_cfg, "rfc_max_depth", 16)
    rfc_min_samples_leaf = int(getattr(modeling_cfg, "rfc_min_samples_leaf", 2) or 2)

    lsvc_c = float(getattr(modeling_cfg, "lsvc_c", 1.0) or 1.0)
    lsvc_max_iter = int(getattr(modeling_cfg, "lsvc_max_iter", 5000) or 5000)

    models: dict[str, Any] = {
        "DT": DecisionTreeClassifier(random_state=seed, class_weight="balanced"),
        "RFC": RandomForestClassifier(
            n_estimators=rfc_estimators,
            max_depth=rfc_max_depth,
            min_samples_leaf=rfc_min_samples_leaf,
            random_state=seed,
            n_jobs=rfc_n_jobs,
            class_weight="balanced_subsample",
        ),
        "LSVC": LinearSVC(
            C=lsvc_c,
            max_iter=lsvc_max_iter,
            random_state=seed,
            class_weight="balanced",
        ),
    }

    if XGBClassifier is not None:
        models["XGB"] = XGBClassifier(
            n_estimators=int(getattr(modeling_cfg, "xgb_n_estimators", 300) or 300),
            max_depth=int(getattr(modeling_cfg, "xgb_max_depth", 8) or 8),
            learning_rate=float(getattr(modeling_cfg, "xgb_learning_rate", 0.1) or 0.1),
            subsample=float(getattr(modeling_cfg, "xgb_subsample", 0.8) or 0.8),
            colsample_bytree=float(getattr(modeling_cfg, "xgb_colsample_bytree", 0.8) or 0.8),
            reg_lambda=float(getattr(modeling_cfg, "xgb_reg_lambda", 1.0) or 1.0),
            n_jobs=int(getattr(modeling_cfg, "xgb_n_jobs", _WORKER_THREADS) or _WORKER_THREADS),
            tree_method=str(getattr(modeling_cfg, "xgb_tree_method", "hist") or "hist"),
            device=str(getattr(modeling_cfg, "xgb_device", "cpu") or "cpu"),
            random_state=seed,
            eval_metric=str(getattr(modeling_cfg, "xgb_eval_metric", "logloss") or "logloss"),
        )

    return models


def _make_estimator(method: str, model_name: str, base_models: dict[str, Any], n_components: int, seed: int):
    model = clone(base_models[model_name])
    method = method.upper()

    if method in {"MI", "RFE"}:
        if model_name == "LSVC":
            return Pipeline([("scaler", StandardScaler()), ("model", model)])
        return model

    return Pipeline([
        ("scaler", StandardScaler()),
        ("pca", PCA(n_components=int(n_components), random_state=seed)),
        ("model", model),
    ])


def _score_vector(estimator: Any, X: pd.DataFrame) -> np.ndarray:
    if hasattr(estimator, "predict_proba"):
        proba = estimator.predict_proba(X)
        if isinstance(proba, np.ndarray) and proba.ndim == 2 and proba.shape[1] >= 2:
            return proba[:, 1]
        return np.asarray(proba).ravel()

    if hasattr(estimator, "decision_function"):
        return np.asarray(estimator.decision_function(X)).ravel()

    return np.asarray(estimator.predict(X)).astype(float)


def _prediction_summary(
    *,
    method: str,
    model_name: str,
    y_true: pd.Series,
    y_pred: np.ndarray,
    y_score: np.ndarray,
    holdout_kind: str = "holdout",
) -> dict[str, Any]:
    cm = confusion_matrix(y_true, y_pred, labels=[0, 1])
    try:
        fpr, tpr, _thresholds = roc_curve(y_true, y_score)
        # Store bounded ROC points to keep artifact small.
        if len(fpr) > 500:
            idx = np.linspace(0, len(fpr) - 1, 500).astype(int)
            fpr = fpr[idx]
            tpr = tpr[idx]
        roc_points = {
            "fpr": [float(x) for x in fpr],
            "tpr": [float(x) for x in tpr],
        }
    except Exception:
        roc_points = {"fpr": [0.0, 1.0], "tpr": [0.0, 1.0]}

    return {
        "Method": method,
        "Model": model_name,
        "holdout_kind": holdout_kind,
        "confusion_matrix": cm.astype(int).tolist(),
        "tn": int(cm[0, 0]),
        "fp": int(cm[0, 1]),
        "fn": int(cm[1, 0]),
        "tp": int(cm[1, 1]),
        "roc_points": roc_points,
    }


def _metrics_from_predictions(y_true: pd.Series, y_pred: np.ndarray, y_score: np.ndarray) -> dict[str, float]:
    acc = accuracy_score(y_true, y_pred)
    prec = precision_score(y_true, y_pred, pos_label=1, zero_division=0)
    rec = recall_score(y_true, y_pred, pos_label=1, zero_division=0)
    f1 = f1_score(y_true, y_pred, pos_label=1, zero_division=0)

    try:
        auc = roc_auc_score(y_true, y_score)
    except Exception:
        auc = 0.5

    return {
        "accuracy": float(acc),
        "precision_attack": float(prec),
        "recall_attack": float(rec),
        "f1_attack": float(f1),
        "auc": float(auc),
    }


def _eval_fitted(estimator: Any, X_test: pd.DataFrame, y_test: pd.Series, *, thread_limit: int) -> tuple[dict[str, float], np.ndarray, np.ndarray]:
    with _limit_threads(thread_limit):
        pred = np.asarray(estimator.predict(X_test))
        try:
            scores = _score_vector(estimator, X_test)
        except Exception:
            scores = np.asarray(pred).astype(float)
    return _metrics_from_predictions(y_test, pred, scores), pred, scores


def _eval_once(estimator: Any, X_train: pd.DataFrame, y_train: pd.Series, X_test: pd.DataFrame, y_test: pd.Series, *, thread_limit: int) -> dict[str, float]:
    with _limit_threads(thread_limit):
        estimator.fit(X_train, y_train)
    metrics, _pred, _scores = _eval_fitted(estimator, X_test, y_test, thread_limit=thread_limit)
    return metrics


def _mean_std(values: list[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    return float(np.mean(values)), float(np.std(values))


def _choose_best(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None

    def key(row: dict[str, Any]):
        return (
            _safe_float(row.get("holdout_f1_attack"), -1),
            _safe_float(row.get("holdout_auc"), -1),
            _safe_float(row.get("f1_attack"), -1),
            _safe_float(row.get("auc"), -1),
        )

    return sorted(rows, key=key, reverse=True)[0]


def _quality_warnings(rows: list[dict[str, Any]], forbidden_used: list[str]) -> list[str]:
    warnings: list[str] = []
    if forbidden_used:
        warnings.append("Forbidden leakage features were present after preparation: " + ", ".join(forbidden_used[:20]))

    suspicious = []
    for row in rows:
        for metric in (
            "f1_attack",
            "auc",
            "holdout_f1_attack",
            "holdout_auc",
            "natural_holdout_f1_attack",
            "natural_holdout_auc",
            "balanced_holdout_f1_attack",
            "balanced_holdout_auc",
        ):
            value = _safe_float(row.get(metric), 0.0)
            if value >= 0.999:
                suspicious.append(f"{row.get('Method')}/{row.get('Model')} {metric}={value:.4f}")
                break

    if suspicious:
        warnings.append(
            "Near-perfect metrics detected; treat as possible overfitting/shortcut until validated: "
            + "; ".join(suspicious[:10])
        )

    return warnings


# ============================================================
# Runner
# ============================================================

def run_phase13(
    *,
    cfg: Any,
    app: str,
    phase_dir: Path,
    **_: Any,
) -> dict[str, Any]:
    app = _normalize_app(app)
    phase_dir = Path(phase_dir)
    phase_dir.mkdir(parents=True, exist_ok=True)

    phase8_dir = _phase_dir(phase_dir, "phase8")
    phase11_dir = _phase_dir(phase_dir, "phase11")
    phase12_dir = _phase_dir(phase_dir, "phase12")

    phase11_manifest_path = phase11_dir / "modeling_manifest.json"
    phase11_manifest = _read_optional_json(phase11_manifest_path)

    target_col = _target_col_from_manifest(phase11_manifest)
    train_path, test_path = _split_paths_from_manifest(phase8_dir, phase11_manifest)

    feature_sets, feature_sets_path = _feature_sets_from_phase12(phase12_dir)

    modeling_cfg = getattr(cfg, "modeling", None)
    seed = int(getattr(modeling_cfg, "seed", getattr(cfg, "seed", 42)) or 42)
    train_rows = int(getattr(modeling_cfg, "modeling_train_rows", getattr(modeling_cfg, "train_rows", 800_000)) or 800_000)
    train_per_class_rows = int(
        getattr(modeling_cfg, "modeling_train_per_class_rows", max(1, train_rows // 2))
        or max(1, train_rows // 2)
    )
    train_sampling_strategy = str(getattr(modeling_cfg, "modeling_train_sampling_strategy", "balanced") or "balanced")

    # New serious-run policy:
    # - primary holdout: natural distribution, 2M-5M rows from test.csv
    # - secondary holdout: balanced 1M benign + 1M attack
    legacy_test_rows = int(getattr(modeling_cfg, "modeling_test_rows", getattr(modeling_cfg, "test_rows", 200_000)) or 200_000)
    natural_test_min_rows = int(getattr(modeling_cfg, "modeling_natural_test_min_rows", 0) or 0)
    natural_test_max_rows = int(getattr(modeling_cfg, "modeling_natural_test_max_rows", legacy_test_rows) or legacy_test_rows)
    balanced_test_rows = int(getattr(modeling_cfg, "modeling_balanced_test_rows", legacy_test_rows) or legacy_test_rows)
    balanced_test_per_class_rows = int(
        getattr(modeling_cfg, "modeling_balanced_test_per_class_rows", max(1, balanced_test_rows // 2))
        or max(1, balanced_test_rows // 2)
    )
    chunksize = int(getattr(modeling_cfg, "read_chunksize", 100_000) or 100_000)
    cv_folds_default = int(getattr(modeling_cfg, "cv_folds", 2) or 2)
    thread_limit = int(getattr(modeling_cfg, "blas_thread_limit", _INNER_THREADS) or _INNER_THREADS)
    save_models = bool(getattr(modeling_cfg, "save_fitted_models", False))
    pca_default_n = int(getattr(modeling_cfg, "pca_default_n_components", 20) or 20)
    (
        pca_phase12_n,
        pca_components_source,
        pca_fallback_used,
    ) = _phase12_pca_components(
        feature_sets,
        phase12_dir=phase12_dir,
        feature_sets_path=feature_sets_path,
        fallback=pca_default_n,
    )
    heartbeat_seconds = max(
        1.0,
        float(getattr(modeling_cfg, "phase13_heartbeat_seconds", 10.0) or 10.0),
    )

    checkpoint_enabled = bool(
        getattr(modeling_cfg, "phase13_checkpoint_enabled", True)
    )
    checkpoint_resume_enabled = bool(
        getattr(modeling_cfg, "phase13_checkpoint_resume", True)
    )

    methods = [str(x).upper() for x in getattr(modeling_cfg, "methods", ("MI", "RFE", "PCA"))]
    models_requested = _normalize_model_list(getattr(modeling_cfg, "models", ("DT", "RFC", "LSVC", "XGB")))

    declared_features: list[str] = []
    for method in methods:
        declared_features.extend(_method_features(feature_sets, method))
    declared_features = _unique_keep_order(declared_features)
    assert_no_forbidden_model_features(
        declared_features,
        stage="Phase 13 input feature sets",
        target_col=target_col,
    )

    all_needed_features = _all_needed_features(feature_sets, methods, target_col)
    assert_no_forbidden_model_features(
        all_needed_features,
        stage="Phase 13 collected feature pool",
        target_col=target_col,
    )

    prefix = f"phase13_{app}"

    results_path = phase_dir / f"{prefix}_results_comparison.csv"
    summary_path = phase_dir / f"{prefix}_summary.json"
    manifest_path = phase_dir / "manifest.json"

    results_alias = phase_dir / "results_comparison.csv"
    summary_alias = phase_dir / "summary.json"

    checkpoint_path = phase_dir / f"{prefix}_checkpoint.jsonl"
    checkpoint_progress_path = phase_dir / f"{prefix}_checkpoint_progress.json"
    partial_results_path = phase_dir / f"{prefix}_results_partial.csv"

    print("\n" + "=" * 72)
    print("Phase 13 - Model Training")
    print("=" * 72)
    print(f"Current Run : {app.upper()}")
    print(f"Train       : {train_path}")
    print(f"Test        : {test_path}")
    print("Mode        : balanced train + natural/balanced holdout samples")
    pca_source_label = (
        f"fallback={pca_default_n}"
        if pca_fallback_used
        else f"Phase 12: {Path(pca_components_source).name}"
    )
    print(f"PCA Config  : {pca_phase12_n} components ({pca_source_label})")
    print("=" * 72)

    warnings: list[str] = []
    if pca_fallback_used and "PCA" in methods:
        warnings.append(
            "Phase 12 PCA component count was not found; "
            f"using config fallback={pca_default_n}. Verify Phase 12 feature_sets.json/pca_meta.json."
        )
        print(
            "WARNING | Phase 13 | PCA configuration was not found in Phase 12; "
            f"fallback={pca_default_n} is being used."
        )

    phase12_diagnostics = _phase12_diagnostics(phase12_dir, feature_sets_path)
    phase8_label_diagnostics = _phase8_label_diagnostics(phase8_dir)

    def _finish_without_training(
        *,
        status: str,
        skip_reason: str,
        extra: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Write consistent empty artifacts when Phase 13 cannot train."""
        empty_fields = ["App", "Method", "Model", "status", "skip_reason"]
        _write_csv(results_path, [], empty_fields)
        _write_csv(results_alias, [], empty_fields)

        prediction_summary_path = phase_dir / f"{prefix}_holdout_prediction_summary.json"
        prediction_summary_alias = phase_dir / "holdout_prediction_summary.json"
        prediction_summary_payload = {
            "phase": 13,
            "app": app,
            "created_at": now_iso(),
            "target_column": target_col,
            "status": "not_available",
            "reason": skip_reason,
            "items": [],
        }
        write_json(prediction_summary_payload, prediction_summary_path)
        write_json(prediction_summary_payload, prediction_summary_alias)

        summary = {
            "phase": 13,
            "title": "Model Training",
            "status": status,
            "app": app,
            "current_run": app.upper(),
            "generated_at": now_iso(),
            "skip_reason": skip_reason,
            "warnings": warnings,
            "input": {
                "train_path": str(train_path) if train_path else None,
                "test_path": str(test_path) if test_path else None,
                "train_exists": bool(train_path is not None and train_path.exists()),
                "test_exists": bool(test_path is not None and test_path.exists()),
                "phase11_modeling_manifest": str(phase11_manifest_path),
                "phase12_feature_sets": str(feature_sets_path) if feature_sets_path else None,
            },
            "read_policy": {
                "raw_jsonl_reread": False,
                "full_train_loaded": False,
                "full_test_loaded": False,
                "selected_dataset_written": False,
                "source": "Phase 8 train/test bounded samples + Phase 12 selected features",
            },
            "target_column": target_col,
            "methods": methods,
            "models_requested": models_requested,
            "feature_sets_available": bool(feature_sets),
            "all_needed_feature_count": int(len(all_needed_features)),
            "phase12_diagnostics": phase12_diagnostics,
            "phase8_label_diagnostics": phase8_label_diagnostics,
            "results_rows": 0,
            "prediction_summary_rows": 0,
            "output": {
                "results_comparison": str(results_path),
                "holdout_prediction_summary": str(prediction_summary_path),
                "summary": str(summary_path),
                "manifest": str(manifest_path),
            },
            "generated_file_line_counts": {
                "results_comparison": _small_file_entry(results_path, data_rows=0),
                "holdout_prediction_summary": _small_file_entry(prediction_summary_path),
                "summary": _small_file_entry(summary_path),
            },
            "note": (
                "Phase 13 was skipped before model fitting. This usually means Phase 12 did not produce "
                "usable selected features, or the sampled training target did not contain both classes."
            ),
        }
        if extra:
            summary.update(extra)

        write_json(summary, summary_path)
        write_json(summary, summary_alias)
        _write_phase13_manifest(
            app=app,
            phase_dir=phase_dir,
            status=status,
            summary_path=summary_path,
            results_path=results_path,
            prediction_summary_path=prediction_summary_path,
            manifest_path=manifest_path,
            rows=0,
            warnings=warnings,
        )
        return summary

    if train_path is None or not train_path.exists():
        warnings.append("Phase 8 train file not found.")
        return _finish_without_training(
            status="skipped_missing_train_file",
            skip_reason="Phase 8 train file was not found, so bounded training sample cannot be collected.",
        )

    if not feature_sets or not all_needed_features:
        phase12_status = str(phase12_diagnostics.get("status") or "").strip()
        phase12_reason = str(phase12_diagnostics.get("skip_reason") or "").strip()
        if not phase12_reason:
            phase12_reason = (
                "Phase 12 selected feature sets are missing or empty. "
                "Common cause: Phase 12 skipped because train split contained one class."
            )
        warnings.append("No usable Phase 12 selected feature sets found.")
        status = "skipped_no_selected_features"
        if "one_class" in phase12_status.lower() or "one class" in phase12_reason.lower():
            status = "skipped_upstream_one_class_target"
        return _finish_without_training(
            status=status,
            skip_reason=phase12_reason,
        )

    train_progress: dict[str, Any] = {
        "rows_scanned": 0,
        "collected_rows": 0,
        "kept_by_class": {"0": 0, "1": 0},
    }

    def _render_train_read(elapsed: float) -> str:
        kept = train_progress.get("kept_by_class", {})
        scanned = int(train_progress.get("rows_scanned", 0) or 0)
        collected = int(train_progress.get("collected_rows", 0) or 0)
        rate = int(scanned / elapsed) if elapsed > 0 else 0
        return (
            f"Phase 13 | Reading | App: {app.upper()} | Target: {train_path.name} "
            f"| Scanned: {scanned:,} | Collected: {collected:,}/{train_rows:,} "
            f"| B: {int(kept.get('0', 0) or 0):,} | A: {int(kept.get('1', 0) or 0):,} "
            f"| Rate: {rate:,} rows/s | Elapsed: {_format_elapsed(elapsed)}"
        )

    train_read_heartbeat = _StageHeartbeat(
        _render_train_read,
        interval_seconds=heartbeat_seconds,
    ).start()
    try:
        df_train, train_sample_info = _collect_sample(
            path=train_path,
            target_col=target_col,
            features=all_needed_features,
            sample_rows=train_rows,
            chunksize=chunksize,
            seed=seed,
            strategy=train_sampling_strategy,
            per_class_rows=train_per_class_rows,
            progress_state=train_progress,
        )
    except Exception as exc:
        train_read_heartbeat.fail(exc)
        raise
    train_read_heartbeat.complete()

    if df_train.empty:
        warnings.append("Training sample is empty.")
        return _finish_without_training(
            status="skipped_empty_train_sample",
            skip_reason="No rows were collected from Phase 8 train file for the requested target/features.",
            extra={"train_sample_info": train_sample_info},
        )

    train_balance_guard = train_sample_info.get("balance_guard") or {}
    for note in train_balance_guard.get("notes", []) or []:
        print(f"Phase 13 | Balance Guard | App: {app.upper()} | {note}")
    for warning in train_balance_guard.get("warnings", []) or []:
        warnings.append(str(warning))
        print(f"WARNING | Phase 13 | Balance Guard | App: {app.upper()} | {warning}")

    df_test_natural = pd.DataFrame()
    natural_test_sample_info: dict[str, Any] = {}
    df_test_balanced = pd.DataFrame()
    balanced_test_sample_info: dict[str, Any] = {}

    if test_path is not None and test_path.exists():
        holdout_progress: dict[str, Any] = {
            "rows_scanned": 0,
            "natural_collected": 0,
            "balanced_collected": 0,
            "balanced_kept_by_class": {"0": 0, "1": 0},
        }

        def _render_holdout_read(elapsed: float) -> str:
            kept = holdout_progress.get("balanced_kept_by_class", {})
            scanned = int(holdout_progress.get("rows_scanned", 0) or 0)
            natural_collected = int(holdout_progress.get("natural_collected", 0) or 0)
            balanced_collected = int(holdout_progress.get("balanced_collected", 0) or 0)
            rate = int(scanned / elapsed) if elapsed > 0 else 0
            return (
                f"Phase 13 | Reading | App: {app.upper()} | Target: {test_path.name} "
                f"| Scanned: {scanned:,} "
                f"| Natural: {natural_collected:,}/{natural_test_max_rows:,} "
                f"| Balanced: {balanced_collected:,}/{balanced_test_rows:,} "
                f"(B: {int(kept.get('0', 0) or 0):,}, A: {int(kept.get('1', 0) or 0):,}) "
                f"| Rate: {rate:,} rows/s | Elapsed: {_format_elapsed(elapsed)}"
            )

        holdout_read_heartbeat = _StageHeartbeat(
            _render_holdout_read,
            interval_seconds=heartbeat_seconds,
        ).start()
        try:
            df_test_natural, natural_test_sample_info, df_test_balanced, balanced_test_sample_info = _collect_dual_holdout_samples(
                path=test_path,
                target_col=target_col,
                features=all_needed_features,
                natural_rows=natural_test_max_rows,
                balanced_rows=balanced_test_rows,
                balanced_per_class_rows=balanced_test_per_class_rows,
                chunksize=chunksize,
                seed=seed + 777,
                progress_state=holdout_progress,
            )
        except Exception as exc:
            holdout_read_heartbeat.fail(exc)
            raise
        holdout_read_heartbeat.complete()

        if 0 < natural_test_min_rows > len(df_test_natural):
            warnings.append(
                f"Natural holdout kept {len(df_test_natural):,} rows, below requested minimum {natural_test_min_rows:,}."
            )

        balanced_guard = balanced_test_sample_info.get("balance_guard") or {}
        for note in balanced_guard.get("notes", []) or []:
            print(f"Phase 13 | Balance Guard | App: {app.upper()} | {note}")
        for warning in balanced_guard.get("warnings", []) or []:
            warnings.append(str(warning))
            print(f"WARNING | Phase 13 | Balance Guard | App: {app.upper()} | {warning}")
    else:
        print(
            f"Phase 13 | Reading | App: {app.upper()} | Target: test file "
            "| Skipped: file not found"
        )

    # Prepare a full no-leak numeric pool for PCA and method availability.
    preparation_state: dict[str, Any] = {
        "task": "Numeric training matrix",
        "rows": int(len(df_train)),
        "features": int(len(all_needed_features)),
    }

    def _render_preparation(elapsed: float) -> str:
        return (
            f"Phase 13 | Preparing | App: {app.upper()} "
            f"| Task: {preparation_state.get('task')} "
            f"| Rows: {int(preparation_state.get('rows', 0) or 0):,} "
            f"| Features: {int(preparation_state.get('features', 0) or 0):,} "
            f"| Elapsed: {_format_elapsed(elapsed)}"
        )

    preparation_heartbeat = _StageHeartbeat(
        _render_preparation,
        interval_seconds=heartbeat_seconds,
    ).start()

    try:
        X_all, y_train, prep_all = _numeric_X_y(
            df_train,
            target_col=target_col,
            features=all_needed_features,
        )
        preparation_state.update({
            "task": "Natural holdout matrix",
            "rows": int(len(df_test_natural)),
            "features": int(X_all.shape[1]),
        })
        preparation_heartbeat.refresh()
    except Exception as exc:
        preparation_heartbeat.fail(exc)
        msg = str(exc)
        warnings.append(f"Training sample preparation failed: {exc!r}")
        status = "skipped_sample_preparation_failed"
        if "one class" in msg.lower():
            status = "skipped_one_class_target"
        elif "no usable numeric" in msg.lower():
            status = "skipped_no_usable_numeric_features"
        return _finish_without_training(
            status=status,
            skip_reason=msg,
            extra={
                "train_sample_info": train_sample_info,
                "natural_test_sample_info": natural_test_sample_info,
                "balanced_test_sample_info": balanced_test_sample_info,
            },
        )

    def _prepare_holdout(df: pd.DataFrame, kind: str) -> dict[str, Any]:
        preparation_state.update({
            "task": f"{kind.title()} holdout matrix",
            "rows": int(len(df)),
            "features": int(X_all.shape[1]),
        })
        preparation_heartbeat.refresh()

        payload: dict[str, Any] = {
            "kind": kind,
            "available": False,
            "X": None,
            "y": None,
            "rows": int(len(df)),
            "target_counts": _class_counts_from_df(df, target_col),
            "reason": None,
        }
        if df.empty:
            payload["reason"] = "empty_sample"
            return payload
        try:
            X_h, y_h = _align_X_to_train(df, target_col=target_col, train_features=list(X_all.columns))
            if y_h.nunique(dropna=True) < 2:
                payload["reason"] = f"one_class_target: {y_h.value_counts().to_dict()}"
                return payload
            payload.update({"available": True, "X": X_h, "y": y_h, "rows": int(len(X_h))})
        except Exception as exc:
            payload["reason"] = repr(exc)
            warnings.append(f"{kind.title()} holdout disabled: {exc!r}")
        return payload

    try:
        natural_holdout = _prepare_holdout(df_test_natural, "natural")
        balanced_holdout = _prepare_holdout(df_test_balanced, "balanced")
    except Exception as exc:
        preparation_heartbeat.fail(exc)
        raise

    preparation_state.update({
        "task": "Matrices ready",
        "rows": int(len(X_all)),
        "features": int(X_all.shape[1]),
    })
    preparation_heartbeat.complete()

    holdout_available = bool(natural_holdout.get("available") or balanced_holdout.get("available"))

    if not natural_holdout.get("available"):
        warnings.append(f"Natural holdout unavailable: {natural_holdout.get('reason')}")
    if not balanced_holdout.get("available"):
        warnings.append(f"Balanced holdout unavailable: {balanced_holdout.get('reason')}")

    # Backward-compatible aliases: old report code expects test_sample_info/y_test.
    df_test = df_test_natural if not df_test_natural.empty else df_test_balanced
    test_sample_info = natural_test_sample_info if natural_test_sample_info else balanced_test_sample_info
    y_test = natural_holdout.get("y") if natural_holdout.get("available") else balanced_holdout.get("y")

    min_class = int(y_train.value_counts().min())
    n_splits = min(cv_folds_default, min_class)
    if n_splits < 2:
        warnings.append(f"Not enough samples per class for CV. min_class={min_class}.")
        return _finish_without_training(
            status="skipped_insufficient_class_samples",
            skip_reason=f"Not enough samples per class for StratifiedKFold. min_class={min_class}, requested_cv_folds={cv_folds_default}.",
            extra={
                "train_sample_info": train_sample_info,
                "test_sample_info": test_sample_info,
                "prep_info": prep_all,
                "train_target_counts_loaded": prep_all.get("target_counts", {}),
            },
        )

    base_models = _build_models(seed, modeling_cfg)
    models = [m for m in models_requested if m in base_models]
    if "XGB" in models_requested and XGBClassifier is None:
        warnings.append("XGB requested but xgboost is not installed; skipped.")

    cv = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=seed)

    checkpoint_signature_payload = {
        "phase": 13,
        "app": app,
        "target_column": target_col,
        "seed": int(seed),
        "cv_folds": int(n_splits),
        "train_file": _phase13_file_identity(train_path),
        "test_file": _phase13_file_identity(test_path),
        "methods": methods,
        "models": models,
        "feature_sets": {
            method: _method_features(feature_sets, method)
            for method in methods
        },
        "pca_components": int(pca_phase12_n),
        "train_sampling": {
            "strategy": train_sampling_strategy,
            "requested_rows": int(train_rows),
            "requested_per_class": int(train_per_class_rows),
            "actual_rows": int(len(df_train)),
            "actual_target_counts": prep_all.get("target_counts", {}),
        },
        "natural_holdout": {
            "requested_max_rows": int(natural_test_max_rows),
            "actual_rows": int(len(df_test_natural)),
            "actual_target_counts": natural_holdout.get("target_counts", {}),
        },
        "balanced_holdout": {
            "requested_rows": int(balanced_test_rows),
            "requested_per_class": int(balanced_test_per_class_rows),
            "actual_rows": int(len(df_test_balanced)),
            "actual_target_counts": balanced_holdout.get("target_counts", {}),
        },
    }
    checkpoint_signature = _phase13_checkpoint_signature(
        checkpoint_signature_payload
    )

    checkpoint_fold_metrics: dict[str, dict[int, dict[str, float]]] = {}
    checkpoint_completed_combos: dict[str, dict[str, Any]] = {}
    checkpoint_load_warnings: list[str] = []

    if checkpoint_enabled and checkpoint_resume_enabled:
        (
            checkpoint_fold_metrics,
            checkpoint_completed_combos,
            checkpoint_load_warnings,
        ) = _load_phase13_checkpoint(
            checkpoint_path,
            signature=checkpoint_signature,
        )
        warnings.extend(checkpoint_load_warnings)

    rows: list[dict[str, Any]] = []
    prediction_summaries: list[dict[str, Any]] = []

    # Restore completed combinations in configured order.
    for method in methods:
        for model_name in models:
            combo_key = _phase13_combo_key(method, model_name)
            event = checkpoint_completed_combos.get(combo_key)
            if not event:
                continue
            row = event.get("row")
            if isinstance(row, dict):
                rows.append(row)
            preds = event.get("prediction_summaries")
            if isinstance(preds, list):
                prediction_summaries.extend(
                    item for item in preds if isinstance(item, dict)
                )

    resumed_fold_count = sum(
        len(items) for items in checkpoint_fold_metrics.values()
    )
    resumed_combo_count = int(len(checkpoint_completed_combos))

    if checkpoint_enabled:
        print(
            f"Phase 13 | Resume | App: {app.upper()} "
            f"| Completed combos: {resumed_combo_count}/{len(methods) * len(models)} "
            f"| Saved CV folds: {resumed_fold_count} "
            f"| Checkpoint: {checkpoint_path.name}"
        )
        _write_phase13_partial_state(
            app=app,
            signature=checkpoint_signature,
            expected_combos=len(methods) * len(models),
            rows=rows,
            prediction_summaries=prediction_summaries,
            progress_path=checkpoint_progress_path,
            partial_results_path=partial_results_path,
            checkpoint_path=checkpoint_path,
            status="resumed" if resumed_combo_count or resumed_fold_count else "started",
        )

    t0_all = time.perf_counter()

    def _subset_holdouts(selected_features: list[str]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for kind, payload in (("natural", natural_holdout), ("balanced", balanced_holdout)):
            if not payload.get("available"):
                continue
            X_payload = payload.get("X")
            y_payload = payload.get("y")
            if X_payload is None or y_payload is None:
                continue
            cols = [f for f in selected_features if f in X_payload.columns]
            if not cols:
                continue
            out[kind] = {
                "X": X_payload[cols].copy(),
                "y": y_payload,
                "rows": int(len(X_payload)),
                "target_counts": payload.get("target_counts", {}),
            }
        return out

    combo_total = int(len(methods) * len(models))
    combo_index = 0

    for method in methods:
        preparation_method_state: dict[str, Any] = {
            "method": method,
            "rows": int(len(X_all)),
            "features": 0,
        }

        def _render_method_preparation(elapsed: float, state: dict[str, Any] = preparation_method_state) -> str:
            return (
                f"Phase 13 | Preparing | App: {app.upper()} | FS: {state.get('method')} "
                f"| Rows: {int(state.get('rows', 0) or 0):,} "
                f"| Features: {int(state.get('features', 0) or 0):,} "
                f"| Elapsed: {_format_elapsed(elapsed)}"
            )

        method_preparation_heartbeat = _StageHeartbeat(
            _render_method_preparation,
            interval_seconds=heartbeat_seconds,
        ).start()

        selected = _method_features(feature_sets, method)
        selected = [f for f in selected if f in X_all.columns and not _is_forbidden_feature(f, target_col)]
        skip_reason: Optional[str] = None

        if method in {"MI", "RFE"}:
            if not selected:
                skip_reason = "no selected feature exists in train columns"
            else:
                X_method = X_all[selected].copy()
                method_holdouts = _subset_holdouts(selected)
                n_comp = pca_phase12_n

        elif method == "PCA":
            selected = selected or list(X_all.columns)
            selected = [f for f in selected if f in X_all.columns]
            if len(selected) < 2:
                skip_reason = f"usable feature count < 2 ({len(selected)})"
            else:
                max_components = min(pca_phase12_n, len(selected), max(1, len(X_all) - 1))
                if max_components < 2:
                    skip_reason = f"n_components < 2 ({max_components})"
                else:
                    X_method = X_all[selected].copy()
                    method_holdouts = _subset_holdouts(selected)
                    n_comp = int(max_components)
        else:
            skip_reason = "unknown method"

        if skip_reason is not None:
            warnings.append(f"{method} skipped because {skip_reason}.")
            method_preparation_heartbeat.finish(f"Skipped: {skip_reason}")
            for model_name in models:
                combo_index += 1
                print(
                    f"Phase 13 | Training | App: {app.upper()} "
                    f"| Combo: {combo_index}/{combo_total} | CV: - "
                    f"| FS: {method} | Model: {model_name} | Skipped: {skip_reason}"
                )
            continue

        preparation_method_state["features"] = int(X_method.shape[1])
        method_preparation_heartbeat.complete()

        for model_name in models:
            combo_index += 1
            combo_key = _phase13_combo_key(method, model_name)

            if combo_key in checkpoint_completed_combos:
                print(
                    f"Phase 13 | Resume | App: {app.upper()} "
                    f"| Combo: {combo_index}/{combo_total} "
                    f"| FS: {method} | Model: {model_name} "
                    "| Skipped: completed checkpoint"
                )
                continue

            t_job = time.perf_counter()
            metrics_by_fold: list[dict[str, float]] = []
            training_state: dict[str, Any] = {
                "fold": 1,
                "step": "CV fit",
            }

            def _render_training(elapsed: float, state: dict[str, Any] = training_state) -> str:
                if method == "PCA":
                    feature_status = (
                        f"Input Features: {X_method.shape[1]:,} "
                        f"| PCA Components: {int(n_comp):,}"
                    )
                else:
                    feature_status = f"Features: {X_method.shape[1]:,}"

                return (
                    f"Phase 13 | Training | App: {app.upper()} "
                    f"| Combo: {combo_index}/{combo_total} "
                    f"| CV: {state.get('fold')}/{n_splits} "
                    f"| Step: {state.get('step')} "
                    f"| FS: {method} | Model: {model_name} "
                    f"| Rows: {len(X_method):,} | {feature_status} "
                    f"| Elapsed: {_format_elapsed(elapsed)}"
                )

            training_heartbeat = _StageHeartbeat(
                _render_training,
                interval_seconds=heartbeat_seconds,
            ).start()

            final_estimator: Any = None
            try:
                saved_folds_for_combo = checkpoint_fold_metrics.get(combo_key, {})

                for fold_idx, (train_idx, valid_idx) in enumerate(cv.split(X_method, y_train), start=1):
                    training_state.update({"fold": fold_idx, "step": "CV fit"})
                    training_heartbeat.refresh()

                    saved_fold_metrics = saved_folds_for_combo.get(fold_idx)
                    if saved_fold_metrics is not None:
                        metrics_by_fold.append(saved_fold_metrics)
                        print(
                            f"Phase 13 | Resume | App: {app.upper()} "
                            f"| Combo: {combo_index}/{combo_total} "
                            f"| CV: {fold_idx}/{n_splits} "
                            f"| FS: {method} | Model: {model_name} "
                            "| Loaded from checkpoint"
                        )
                        continue

                    estimator = _make_estimator(method, model_name, base_models, n_comp, seed)
                    with _limit_threads(thread_limit):
                        estimator.fit(
                            X_method.iloc[train_idx],
                            y_train.iloc[train_idx],
                        )

                    training_state["step"] = "CV validation"
                    training_heartbeat.refresh()
                    fold_metrics, _fold_pred, _fold_scores = _eval_fitted(
                        estimator,
                        X_method.iloc[valid_idx],
                        y_train.iloc[valid_idx],
                        thread_limit=thread_limit,
                    )
                    metrics_by_fold.append(fold_metrics)

                    if checkpoint_enabled:
                        _append_jsonl_fsync(
                            checkpoint_path,
                            {
                                "checkpoint_version": _PHASE13_CHECKPOINT_VERSION,
                                "event": "cv_fold_complete",
                                "created_at": now_iso(),
                                "signature": checkpoint_signature,
                                "app": app,
                                "combo_key": combo_key,
                                "method": method,
                                "model": model_name,
                                "fold": int(fold_idx),
                                "cv_folds": int(n_splits),
                                "metrics": fold_metrics,
                            },
                        )
                        checkpoint_fold_metrics.setdefault(combo_key, {})[
                            int(fold_idx)
                        ] = dict(fold_metrics)

                if holdout_available and method_holdouts:
                    training_state.update({"fold": n_splits, "step": "Final refit"})
                    training_heartbeat.refresh()
                    final_estimator = _make_estimator(method, model_name, base_models, n_comp, seed)
                    with _limit_threads(thread_limit):
                        final_estimator.fit(X_method, y_train)

                training_state.update({"fold": n_splits, "step": "Done"})
                training_heartbeat.complete()
            except Exception as exc:
                training_heartbeat.fail(exc)
                raise

            input_feature_count = int(X_method.shape[1])
            model_feature_count = int(n_comp) if method == "PCA" else input_feature_count

            row: dict[str, Any] = {
                "App": app,
                "Method": method,
                "Model": model_name,
                "cv_folds": int(n_splits),
                "train_rows": int(len(X_method)),
                "train_features": int(model_feature_count),
                "input_features": int(input_feature_count),
                "model_features": int(model_feature_count),
                "pca_components_requested": (
                    int(pca_phase12_n) if method == "PCA" else None
                ),
                "pca_components_used": (
                    int(n_comp) if method == "PCA" else None
                ),
                "elapsed_seconds": float(time.perf_counter() - t_job),
            }

            for metric in ("accuracy", "precision_attack", "recall_attack", "f1_attack", "auc"):
                values = [float(m[metric]) for m in metrics_by_fold]
                mean, std = _mean_std(values)
                row[metric] = mean
                row[f"{metric}_std"] = std

            model_path = None
            primary_metrics: Optional[dict[str, float]] = None
            combo_prediction_summaries: list[dict[str, Any]] = []

            if final_estimator is not None and method_holdouts:
                evaluation_state: dict[str, Any] = {"holdout": "natural"}

                def _render_evaluation(elapsed: float, state: dict[str, Any] = evaluation_state) -> str:
                    return (
                        f"Phase 13 | Evaluating | App: {app.upper()} "
                        f"| Combo: {combo_index}/{combo_total} "
                        f"| Holdout: {str(state.get('holdout')).title()} "
                        f"| FS: {method} | Model: {model_name} "
                        f"| Elapsed: {_format_elapsed(elapsed)}"
                    )

                evaluation_heartbeat = _StageHeartbeat(
                    _render_evaluation,
                    interval_seconds=heartbeat_seconds,
                ).start()
                evaluated_count = 0

                try:
                    for holdout_kind in ("natural", "balanced"):
                        payload = method_holdouts.get(holdout_kind)
                        if not payload:
                            continue
                        evaluation_state["holdout"] = holdout_kind
                        evaluation_heartbeat.refresh()

                        X_h = payload["X"]
                        y_h = payload["y"]

                        try:
                            holdout_metrics, y_pred_holdout, y_score_holdout = _eval_fitted(
                                final_estimator,
                                X_h,
                                y_h,
                                thread_limit=thread_limit,
                            )
                        except Exception as exc:
                            warnings.append(
                                f"{holdout_kind.title()} holdout evaluation failed "
                                f"for {method}/{model_name}: {exc!r}"
                            )
                            continue

                        evaluated_count += 1
                        prefix_metric = f"{holdout_kind}_holdout"
                        row.update({
                            f"{prefix_metric}_accuracy": float(holdout_metrics["accuracy"]),
                            f"{prefix_metric}_precision_attack": float(holdout_metrics["precision_attack"]),
                            f"{prefix_metric}_recall_attack": float(holdout_metrics["recall_attack"]),
                            f"{prefix_metric}_f1_attack": float(holdout_metrics["f1_attack"]),
                            f"{prefix_metric}_auc": float(holdout_metrics["auc"]),
                            f"{holdout_kind}_test_rows": int(len(X_h)),
                        })

                        if primary_metrics is None:
                            primary_metrics = holdout_metrics
                            row.update({
                                "holdout_kind": holdout_kind,
                                "holdout_accuracy": float(holdout_metrics["accuracy"]),
                                "holdout_precision_attack": float(holdout_metrics["precision_attack"]),
                                "holdout_recall_attack": float(holdout_metrics["recall_attack"]),
                                "holdout_f1_attack": float(holdout_metrics["f1_attack"]),
                                "holdout_auc": float(holdout_metrics["auc"]),
                                "test_rows": int(len(X_h)),
                            })

                        try:
                            pred_summary = _prediction_summary(
                                method=method,
                                model_name=model_name,
                                y_true=y_h,
                                y_pred=y_pred_holdout,
                                y_score=y_score_holdout,
                                holdout_kind=holdout_kind,
                            )
                            pred_summary.update({
                                "holdout_accuracy": float(holdout_metrics["accuracy"]),
                                "holdout_precision_attack": float(holdout_metrics["precision_attack"]),
                                "holdout_recall_attack": float(holdout_metrics["recall_attack"]),
                                "holdout_f1_attack": float(holdout_metrics["f1_attack"]),
                                "holdout_auc": float(holdout_metrics["auc"]),
                                "test_rows": int(len(X_h)),
                            })
                            combo_prediction_summaries.append(pred_summary)
                        except Exception as exc:
                            warnings.append(
                                f"Prediction summary failed for "
                                f"{method}/{model_name}/{holdout_kind}: {exc!r}"
                            )

                    if evaluated_count > 0:
                        evaluation_heartbeat.complete()
                    else:
                        evaluation_heartbeat.finish("Skipped: no usable holdout")
                except Exception as exc:
                    evaluation_heartbeat.fail(exc)
                    raise
            else:
                print(
                    f"Phase 13 | Evaluating | App: {app.upper()} "
                    f"| Combo: {combo_index}/{combo_total} "
                    f"| FS: {method} | Model: {model_name} "
                    "| Skipped: holdout unavailable"
                )

            saving_state: dict[str, Any] = {"task": "Result artifacts"}

            def _render_saving(elapsed: float, state: dict[str, Any] = saving_state) -> str:
                return (
                    f"Phase 13 | Saving | App: {app.upper()} "
                    f"| Combo: {combo_index}/{combo_total} "
                    f"| FS: {method} | Model: {model_name} "
                    f"| Target: {state.get('task')} "
                    f"| Elapsed: {_format_elapsed(elapsed)}"
                )

            saving_heartbeat = _StageHeartbeat(
                _render_saving,
                interval_seconds=heartbeat_seconds,
            ).start()
            try:
                if save_models and joblib is not None and primary_metrics is not None and final_estimator is not None:
                    saving_state["task"] = "Model checkpoint"
                    saving_heartbeat.refresh()
                    model_dir = phase_dir / "models"
                    model_dir.mkdir(parents=True, exist_ok=True)
                    model_path = model_dir / f"{app}_{method}_{model_name}.joblib"
                    try:
                        joblib.dump(final_estimator, model_path)
                    except Exception as exc:
                        warnings.append(f"Failed to save model {method}/{model_name}: {exc!r}")
                        model_path = None

                if model_path is not None:
                    row["model_checkpoint"] = str(model_path)

                saving_state["task"] = "Durable JSON checkpoint"
                saving_heartbeat.refresh()

                combo_event = {
                    "checkpoint_version": _PHASE13_CHECKPOINT_VERSION,
                    "event": "combo_complete",
                    "created_at": now_iso(),
                    "signature": checkpoint_signature,
                    "app": app,
                    "combo_key": combo_key,
                    "combo_index": int(combo_index),
                    "combo_total": int(combo_total),
                    "method": method,
                    "model": model_name,
                    "row": row,
                    "prediction_summaries": combo_prediction_summaries,
                }

                if checkpoint_enabled:
                    _append_jsonl_fsync(checkpoint_path, combo_event)

                # Only mark the combination complete in memory after the
                # durable append succeeds.
                checkpoint_completed_combos[combo_key] = combo_event
                rows.append(row)
                prediction_summaries.extend(combo_prediction_summaries)

                if checkpoint_enabled:
                    _write_phase13_partial_state(
                        app=app,
                        signature=checkpoint_signature,
                        expected_combos=combo_total,
                        rows=rows,
                        prediction_summaries=prediction_summaries,
                        progress_path=checkpoint_progress_path,
                        partial_results_path=partial_results_path,
                        checkpoint_path=checkpoint_path,
                        status="in_progress",
                    )

                saving_state["task"] = "Checkpoint committed"
                saving_heartbeat.complete()
            except Exception as exc:
                saving_heartbeat.fail(exc)
                raise

    if rows:
        fieldnames: list[str] = []
        for row in rows:
            for k in row:
                if k not in fieldnames:
                    fieldnames.append(k)

        _write_csv(results_path, rows, fieldnames)
        _write_csv(results_alias, rows, fieldnames)

        # Per-model summary aliases for report generator compatibility.
        for model_name in models:
            model_rows = [r for r in rows if r.get("Model") == model_name]
            if not model_rows:
                continue
            model_payload = {
                "phase": 13,
                "app": app,
                "model": model_name,
                "generated_at": now_iso(),
                "results_rows": len(model_rows),
                "results": model_rows,
            }
            write_json(model_payload, phase_dir / f"{prefix}_{model_name}_summary.json")
    else:
        _write_csv(results_path, [], ["App", "Method", "Model"])
        _write_csv(results_alias, [], ["App", "Method", "Model"])

    best = _choose_best(rows)
    warnings.extend(_quality_warnings(rows, prep_all.get("forbidden_removed", [])))

    prediction_summary_path = phase_dir / f"{prefix}_holdout_prediction_summary.json"
    prediction_summary_alias = phase_dir / "holdout_prediction_summary.json"

    prediction_summary_payload = {
        "phase": 13,
        "app": app,
        "created_at": now_iso(),
        "target_column": target_col,
        "status": "completed" if prediction_summaries else "not_available",
        "reason": None if prediction_summaries else "Holdout was unavailable or prediction summary generation failed.",
        "items": prediction_summaries,
    }
    write_json(prediction_summary_payload, prediction_summary_path)
    write_json(prediction_summary_payload, prediction_summary_alias)

    top_natural_holdout = [_compact_result_row(r) for r in _sort_rows_by_metric(rows, "natural_holdout_f1_attack", top_n=12)]
    top_balanced_holdout = [_compact_result_row(r) for r in _sort_rows_by_metric(rows, "balanced_holdout_f1_attack", top_n=12)]
    top_primary_holdout = [_compact_result_row(r) for r in _sort_rows_by_metric(rows, "holdout_f1_attack", top_n=12)]
    top_cv = [_compact_result_row(r) for r in _sort_rows_by_metric(rows, "f1_attack", top_n=12)]
    best_natural = _best_by_metric(rows, "natural_holdout_f1_attack")
    best_balanced = _best_by_metric(rows, "balanced_holdout_f1_attack")

    summary = {
        "phase": 13,
        "title": "Model Training",
        "status": "completed" if rows else "completed_with_warning",
        "current_run": app.upper(),
        "app": app,
        "generated_at": now_iso(),
        "mode": "balanced_train_dual_holdout_samples",

        "input": {
            "train_path": str(train_path),
            "test_path": str(test_path) if test_path else None,
            "train_size_bytes": int(file_size_bytes(train_path)) if train_path else 0,
            "test_size_bytes": int(file_size_bytes(test_path)) if test_path and test_path.exists() else 0,
            "phase11_modeling_manifest": str(phase11_manifest_path),
            "phase12_feature_sets": str(feature_sets_path) if feature_sets_path else None,
        },

        "read_policy": {
            "raw_jsonl_reread": False,
            "full_train_loaded": False,
            "full_test_loaded": False,
            "selected_dataset_written": False,
            "source": "Phase 8 train/test bounded samples + Phase 12 selected features",
        },

        "target_column": target_col,
        "feature_representation_policy": {
            "pca_components_source": str(pca_components_source),
            "pca_components_requested": int(pca_phase12_n),
            "pca_default_fallback": int(pca_default_n),
            "pca_fallback_used": bool(pca_fallback_used),
        },
        "sampling_policy": {
            "train_strategy": train_sampling_strategy,
            "sampling_algorithm": "uniform_random_priority_bottom_k",
            "train_rows_requested": int(train_rows),
            "train_per_class_rows_requested": int(train_per_class_rows),
            "primary_holdout": "natural",
            "natural_test_min_rows_requested": int(natural_test_min_rows),
            "natural_test_max_rows_requested": int(natural_test_max_rows),
            "secondary_holdout": "balanced",
            "balanced_test_rows_requested": int(balanced_test_rows),
            "balanced_test_per_class_rows_requested": int(balanced_test_per_class_rows),
        },
        "phase12_diagnostics": phase12_diagnostics,
        "phase8_label_diagnostics": phase8_label_diagnostics,
        "train_sample_info": train_sample_info,
        "test_sample_info": test_sample_info,
        "natural_test_sample_info": natural_test_sample_info,
        "balanced_test_sample_info": balanced_test_sample_info,
        "prep_info": prep_all,
        "train_rows_loaded": int(len(df_train)),
        "test_rows_loaded": int(len(df_test)),
        "natural_test_rows_loaded": int(len(df_test_natural)),
        "balanced_test_rows_loaded": int(len(df_test_balanced)),
        "train_target_counts_loaded": prep_all.get("target_counts", {}),
        "test_target_counts_loaded": (
            {str(k): int(v) for k, v in y_test.value_counts(dropna=False).sort_index().to_dict().items()}
            if y_test is not None else {}
        ),
        "natural_test_target_counts_loaded": natural_holdout.get("target_counts", {}),
        "balanced_test_target_counts_loaded": balanced_holdout.get("target_counts", {}),

        "methods": methods,
        "models": models,
        "cv_folds": int(n_splits),
        "holdout_available": bool(holdout_available),
        "natural_holdout_available": bool(natural_holdout.get("available")),
        "balanced_holdout_available": bool(balanced_holdout.get("available")),
        "primary_holdout_kind": "natural" if natural_holdout.get("available") else ("balanced" if balanced_holdout.get("available") else None),
        "results_rows": int(len(rows)),
        "prediction_summary_rows": int(len(prediction_summaries)),
        "results_table": rows,
        "best_by_preferred_metric": best,
        "best_by_natural_holdout_f1": _compact_result_row(best_natural) if best_natural else None,
        "best_by_balanced_holdout_f1": _compact_result_row(best_balanced) if best_balanced else None,
        "top_primary_holdout": top_primary_holdout,
        "top_natural_holdout": top_natural_holdout,
        "top_balanced_holdout": top_balanced_holdout,
        "top_cv": top_cv,
        "metric_columns": {
            "cv": ["accuracy", "precision_attack", "recall_attack", "f1_attack", "auc"],
            "primary_holdout": ["holdout_accuracy", "holdout_precision_attack", "holdout_recall_attack", "holdout_f1_attack", "holdout_auc"],
            "natural_holdout": ["natural_holdout_accuracy", "natural_holdout_precision_attack", "natural_holdout_recall_attack", "natural_holdout_f1_attack", "natural_holdout_auc"],
            "balanced_holdout": ["balanced_holdout_accuracy", "balanced_holdout_precision_attack", "balanced_holdout_recall_attack", "balanced_holdout_f1_attack", "balanced_holdout_auc"],
        },

        "training_quality_warnings": warnings,
        "strict_leakage_guard": True,
        "forbidden_features_found": forbidden_model_features(declared_features, target_col=target_col),
        "xgb_available": bool(XGBClassifier is not None),
        "logical_cpu": int(_LOGICAL_CPU),
        "worker_threads": int(_WORKER_THREADS),
        "inner_threads": int(_INNER_THREADS),
        "console_heartbeat_seconds": float(heartbeat_seconds),
        "console_heartbeat_replace_line": True,
        "checkpoint": {
            "enabled": bool(checkpoint_enabled),
            "resume_enabled": bool(checkpoint_resume_enabled),
            "checkpoint_version": int(_PHASE13_CHECKPOINT_VERSION),
            "path": str(checkpoint_path),
            "progress_path": str(checkpoint_progress_path),
            "partial_results_path": str(partial_results_path),
            "signature": checkpoint_signature,
            "resumed_cv_folds": int(resumed_fold_count),
            "resumed_combinations": int(resumed_combo_count),
            "completed_combinations": int(len(rows)),
            "expected_combinations": int(combo_total),
            "append_fsync": True,
        },

        "output": {
            "results_comparison": str(results_path),
            "holdout_prediction_summary": str(prediction_summary_path),
            "summary": str(summary_path),
            "manifest": str(manifest_path),
            "checkpoint_jsonl": str(checkpoint_path),
            "checkpoint_progress": str(checkpoint_progress_path),
            "partial_results": str(partial_results_path),
        },

        "generated_file_line_counts": {
            "results_comparison": _small_file_entry(results_path, data_rows=int(len(rows))),
            "holdout_prediction_summary": _small_file_entry(prediction_summary_path),
            "summary": _small_file_entry(summary_path),
        },

        "seconds": float(time.perf_counter() - t0_all),
        "note": (
            "Phase 13 trains models using a large balanced training sample, then evaluates on "
            "natural-distribution holdout as the primary test and balanced holdout as a secondary "
            "class-separability test. The full train/test files remain generated in Phase 8."
        ),
    }

    write_json(summary, summary_path)
    write_json(summary, summary_alias)
    _write_phase13_manifest(
        app=app,
        phase_dir=phase_dir,
        status=str(summary.get("status", "completed")),
        summary_path=summary_path,
        results_path=results_path,
        prediction_summary_path=prediction_summary_path,
        manifest_path=manifest_path,
        rows=len(rows),
        warnings=warnings,
    )

    if checkpoint_enabled:
        _append_jsonl_fsync(
            checkpoint_path,
            {
                "checkpoint_version": _PHASE13_CHECKPOINT_VERSION,
                "event": "run_complete",
                "created_at": now_iso(),
                "signature": checkpoint_signature,
                "app": app,
                "combo_key": "__RUN__",
                "completed_combinations": int(len(rows)),
                "expected_combinations": int(combo_total),
                "summary_path": str(summary_path),
            },
        )
        _write_phase13_partial_state(
            app=app,
            signature=checkpoint_signature,
            expected_combos=combo_total,
            rows=rows,
            prediction_summaries=prediction_summaries,
            progress_path=checkpoint_progress_path,
            partial_results_path=partial_results_path,
            checkpoint_path=checkpoint_path,
            status="completed",
        )

    print("\n" + "=" * 72)
    print("Phase 13 - Model Training")
    print("=" * 72)
    print(f"Current Run : {app.upper()}")
    print(f"Train Sample       : {len(df_train):,}")
    print(f"Natural Test Sample: {len(df_test_natural):,}")
    print(f"Balanced Test Samp.: {len(df_test_balanced):,}")
    print(f"Results Rows: {len(rows):,}")
    print(f"Best        : {best}")
    print(f"Output      : {summary_path}")
    if warnings:
        print(f"Warnings    : {len(warnings)}")
    print("=" * 72 + "\n")

    return summary


# Backward-compatible aliases for pipeline fallback registry.
phase13_run = run_phase13
phase13_train = run_phase13
phase13_train_and_evaluate = run_phase13
