#!/usr/bin/env python3
"""
STEP 4 — Build metadata/feature_schema.json

TEMPATKAN:
    <project-root>/tools/finalization/step-4/script.py

JALANKAN:
    python tools/finalization/step-4/script.py

OUTPUT:
    dataset-release-unhas-2026/metadata/feature_schema.json
    tools/finalization/step-4/schema_build_report.json

Script membaca artifact HTTP/TLS Phase 5–8:
- phase5/base_feature_schema.json
- phase5/feature_manifest.json
- phase6/computed_feature_schema.json
- phase6/computed_feature_rules.json
- phase7/final_schema.json
- phase7/leakage_drop_list.json
- phase7/training_feature_list.json
- phase8/schema.json
- phase8/feature_roles.json

Phase 8 dipakai sebagai source of truth untuk kolom yang benar-benar diekspor.
Jika struktur schema.json tidak dapat dibaca, script hanya membaca HEADER
train.csv / train.csv.gz sebagai fallback. Dataset besar tidak dibaca penuh.

Metadata yang tidak tersedia tidak dikarang; dibiarkan null/empty dan dicatat
di schema_build_report.json.
"""

from __future__ import annotations

import csv
import gzip
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

SCRIPT_VERSION = "1.0.0"
APPS = ("http", "tls")
RELEASE_DIRNAME = "dataset-release-unhas-2026"

REQUIRED_ARTIFACTS = {
    "phase5": ("base_feature_schema.json", "feature_manifest.json"),
    "phase6": ("computed_feature_schema.json", "computed_feature_rules.json"),
    "phase7": (
        "final_schema.json",
        "leakage_drop_list.json",
        "training_feature_list.json",
    ),
    "phase8": ("schema.json", "feature_roles.json"),
}

NAME_KEYS = (
    "name", "feature", "feature_name", "column", "column_name", "field", "field_name"
)
DTYPE_KEYS = ("dtype", "data_type", "type", "pandas_dtype")
DESCRIPTION_KEYS = ("description", "desc", "meaning", "definition")
FORMULA_KEYS = ("formula", "expression", "rule", "calculation", "equation")
GROUP_KEYS = ("group", "feature_group", "category", "family")
ROLE_KEYS = ("role", "feature_role", "usage")
ORIGIN_KEYS = ("origin", "source", "provenance", "stage", "created_by")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def project_root_from_script() -> Path:
    # <root>/tools/finalization/step-4/script.py
    return Path(__file__).resolve().parents[3]


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".part")
    temp.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    os.replace(temp, path)


def unique_keep_order(values: Iterable[Any]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


def first_nonempty(mapping: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key not in mapping:
            continue
        value = mapping[key]
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def json_safe(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        return [json_safe(v) for v in value]
    if isinstance(value, tuple):
        return [json_safe(v) for v in value]
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    return str(value)


def candidate_app_output_dirs(root: Path, app: str) -> list[Path]:
    return [
        root / "work_large" / "apps" / app / "outputs",
        root / "work_test" / "apps" / app / "outputs",
        root / "outputs_test" / app / "outputs",
        root / "outputs_test" / app,
        root / app / "outputs",
    ]


def has_required_artifacts(output_dir: Path) -> bool:
    for phase, filenames in REQUIRED_ARTIFACTS.items():
        for filename in filenames:
            if not (output_dir / phase / filename).is_file():
                return False
    return True


def locate_app_output_dir(root: Path, app: str) -> Path:
    candidates = candidate_app_output_dirs(root, app)
    valid = [p for p in candidates if has_required_artifacts(p)]

    if valid:
        if len(valid) > 1:
            print(f"[WARN] Multiple valid output roots for {app.upper()}:")
            for p in valid:
                print(f"       - {p}")
            print(f"[WARN] Using first priority: {valid[0]}")
        return valid[0]

    checked = []
    for p in candidates:
        count = 0
        for phase, filenames in REQUIRED_ARTIFACTS.items():
            for filename in filenames:
                if (p / phase / filename).is_file():
                    count += 1
        checked.append(f"  - {p} (exists={p.is_dir()}, artifact_found={count})")

    raise FileNotFoundError(
        f"Tidak menemukan output Phase 5–8 lengkap untuk {app.upper()}.\n"
        + "\n".join(checked)
    )


def looks_like_feature_name(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text or len(text) > 160 or "\n" in text or "\r" in text or " " in text:
        return False
    allowed = set(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-."
    )
    return all(ch in allowed for ch in text)


def extract_explicit_name(mapping: dict[str, Any]) -> Optional[str]:
    for key in NAME_KEYS:
        value = mapping.get(key)
        if looks_like_feature_name(value):
            return str(value).strip()
    return None


def collect_feature_records(
    obj: Any,
    *,
    artifact_label: str,
    parent_key: Optional[str] = None,
    records: Optional[dict[str, list[dict[str, Any]]]] = None,
) -> dict[str, list[dict[str, Any]]]:
    if records is None:
        records = defaultdict(list)

    metadata_keys_all = (
        set(DTYPE_KEYS)
        | set(DESCRIPTION_KEYS)
        | set(FORMULA_KEYS)
        | set(GROUP_KEYS)
        | set(ROLE_KEYS)
        | set(ORIGIN_KEYS)
        | set(NAME_KEYS)
    )

    if isinstance(obj, dict):
        explicit_name = extract_explicit_name(obj)
        if explicit_name:
            records[explicit_name].append({
                "artifact": artifact_label,
                "data": json_safe(obj),
            })

        for key, value in obj.items():
            key_is_feature = looks_like_feature_name(str(key))

            if key_is_feature and isinstance(value, dict):
                if set(value.keys()).intersection(metadata_keys_all):
                    records[str(key)].append({
                        "artifact": artifact_label,
                        "data": json_safe(value),
                    })

            if key_is_feature and isinstance(value, (str, int, float, bool)):
                low_parent = str(parent_key or "").lower()
                low_key = str(key).lower()

                if (
                    low_key not in {
                        "phase", "app", "version", "status",
                        "created_at", "updated_at", "schema_version", "seed",
                    }
                    and low_parent in {
                        "dtypes", "types", "columns", "features", "schema",
                        "feature_schema", "feature_roles", "roles",
                        "rules", "formulas", "computed_features",
                    }
                ):
                    records[str(key)].append({
                        "artifact": artifact_label,
                        "data": {"value": json_safe(value)},
                    })

            collect_feature_records(
                value,
                artifact_label=artifact_label,
                parent_key=str(key),
                records=records,
            )

    elif isinstance(obj, list):
        for item in obj:
            collect_feature_records(
                item,
                artifact_label=artifact_label,
                parent_key=parent_key,
                records=records,
            )

    return records


def extract_string_lists_for_known_keys(obj: Any) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)

    interesting = {
        "columns", "column_names", "features", "feature_names", "feature_columns",
        "training_features", "training_feature_list", "modeling_features",
        "leakage_drop_list", "drop_features", "dropped_features",
        "target_columns", "identifier_columns", "audit_columns",
    }

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                low = str(key).lower()
                if low in interesting and isinstance(child, list):
                    vals = [
                        str(x).strip()
                        for x in child
                        if isinstance(x, (str, int, float))
                        and looks_like_feature_name(str(x))
                    ]
                    if vals:
                        out[low].extend(vals)
                walk(child)

        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(obj)
    return {k: unique_keep_order(v) for k, v in out.items()}


def extract_phase8_columns(schema_obj: Any) -> list[str]:
    lists = extract_string_lists_for_known_keys(schema_obj)

    for key in (
        "columns", "column_names", "feature_columns", "features", "feature_names"
    ):
        if lists.get(key):
            return lists[key]

    if isinstance(schema_obj, dict):
        for key in ("dtypes", "types", "schema"):
            candidate = schema_obj.get(key)
            if isinstance(candidate, dict):
                names = [
                    str(name)
                    for name in candidate.keys()
                    if looks_like_feature_name(str(name))
                ]
                if names:
                    return unique_keep_order(names)

        candidate = schema_obj.get("columns")
        if isinstance(candidate, dict):
            names = [
                str(name)
                for name in candidate.keys()
                if looks_like_feature_name(str(name))
            ]
            if names:
                return unique_keep_order(names)

    records = collect_feature_records(
        schema_obj,
        artifact_label="phase8/schema.json",
    )
    return list(records.keys())


def read_csv_header_columns(phase8_dir: Path) -> tuple[list[str], Optional[str]]:
    candidates = (
        phase8_dir / "train.csv",
        phase8_dir / "train.csv.gz",
        phase8_dir / "test.csv",
        phase8_dir / "test.csv.gz",
    )

    for path in candidates:
        if not path.is_file():
            continue

        opener = gzip.open if path.name.lower().endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8-sig", newline="") as f:
            header = next(csv.reader(f), [])

        return unique_keep_order(header), str(path)

    return [], None


def list_from_any_artifact(obj: Any) -> list[str]:
    out: list[str] = []

    if isinstance(obj, list):
        for item in obj:
            if isinstance(item, str) and looks_like_feature_name(item):
                out.append(item)
            elif isinstance(item, dict):
                name = extract_explicit_name(item)
                if name:
                    out.append(name)

    elif isinstance(obj, dict):
        lists = extract_string_lists_for_known_keys(obj)
        for values in lists.values():
            out.extend(values)

        for key, value in obj.items():
            if (
                looks_like_feature_name(str(key))
                and str(key).lower() not in {
                    "phase", "app", "status", "version",
                    "created_at", "updated_at",
                }
                and isinstance(value, (dict, str, int, float, bool, type(None)))
            ):
                out.append(str(key))

    return unique_keep_order(out)


def roles_from_artifact(obj: Any) -> dict[str, Any]:
    roles: dict[str, Any] = {}

    records = collect_feature_records(
        obj,
        artifact_label="phase8/feature_roles.json",
    )

    for feature, fragments in records.items():
        for fragment in fragments:
            data = fragment.get("data")
            if not isinstance(data, dict):
                continue

            candidate = first_nonempty(data, ROLE_KEYS)
            if candidate is None and "value" in data:
                candidate = data["value"]

            if candidate is not None:
                roles[feature] = json_safe(candidate)
                break

    if isinstance(obj, dict):
        for key, value in obj.items():
            if (
                looks_like_feature_name(str(key))
                and str(key).lower() not in {
                    "phase", "app", "status", "version",
                }
                and isinstance(value, (str, bool, int))
            ):
                roles.setdefault(str(key), json_safe(value))

    return roles


def candidate_values(
    fragments: list[dict[str, Any]],
    keys: Iterable[str],
) -> list[Any]:
    values: list[Any] = []

    for fragment in fragments:
        data = fragment.get("data")
        if not isinstance(data, dict):
            continue

        value = first_nonempty(data, keys)
        if value is not None:
            values.append(json_safe(value))

        if "value" in data and set(data.keys()) == {"value"}:
            values.append(json_safe(data["value"]))

    out = []
    seen = set()

    for value in values:
        marker = json.dumps(value, sort_keys=True, ensure_ascii=False)
        if marker not in seen:
            seen.add(marker)
            out.append(value)

    return out


def choose_first(values: list[Any]) -> Any:
    return values[0] if values else None


def build_feature_entry(
    *,
    feature: str,
    fragments: list[dict[str, Any]],
    phase8_role: Any,
    in_training: bool,
    leakage_dropped: bool,
    final_schema_present: bool,
    app: str,
) -> dict[str, Any]:
    dtype_values = candidate_values(fragments, DTYPE_KEYS)
    desc_values = candidate_values(fragments, DESCRIPTION_KEYS)
    formula_values = candidate_values(fragments, FORMULA_KEYS)
    group_values = candidate_values(fragments, GROUP_KEYS)
    origin_values = candidate_values(fragments, ORIGIN_KEYS)

    source_artifacts = unique_keep_order(
        f.get("artifact") for f in fragments if f.get("artifact")
    )

    origin = choose_first(origin_values)
    if origin is None:
        artifact_text = " ".join(source_artifacts).lower()
        if "computed_feature" in artifact_text or "computed_feature_rules" in artifact_text:
            origin = "computed"
        elif "base_feature" in artifact_text or "feature_manifest" in artifact_text:
            origin = "base_or_extracted"

    return {
        "name": feature,
        "data_type": choose_first(dtype_values),
        "role": phase8_role,
        "origin": origin,
        "feature_group": choose_first(group_values),
        "description": choose_first(desc_values),
        "formula_or_rule": choose_first(formula_values),
        "applications": [app.upper()],
        "pipeline_status": {
            "present_in_phase7_final_schema": bool(final_schema_present),
            "present_in_phase8_export_schema": True,
            "included_in_training_feature_list": bool(in_training),
            "listed_in_leakage_drop_list": bool(leakage_dropped),
        },
        "source_artifacts": source_artifacts,
    }


def process_app(root: Path, app: str) -> tuple[dict[str, Any], dict[str, Any]]:
    output_dir = locate_app_output_dir(root, app)

    paths: dict[str, Path] = {}
    artifacts: dict[str, Any] = {}

    for phase, filenames in REQUIRED_ARTIFACTS.items():
        for filename in filenames:
            label = f"{phase}/{filename}"
            path = output_dir / phase / filename
            paths[label] = path
            artifacts[label] = read_json(path)

    phase8_schema = artifacts["phase8/schema.json"]
    columns = extract_phase8_columns(phase8_schema)
    column_source = "phase8/schema.json"
    fallback_path = None

    if not columns:
        columns, fallback_path = read_csv_header_columns(output_dir / "phase8")
        column_source = "phase8 dataset header fallback"

    if not columns:
        raise RuntimeError(
            f"Gagal menentukan daftar kolom final untuk {app.upper()}."
        )

    combined_records: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for label, obj in artifacts.items():
        records = collect_feature_records(obj, artifact_label=label)
        for feature, fragments in records.items():
            combined_records[feature].extend(fragments)

    training_features = set(
        list_from_any_artifact(
            artifacts["phase7/training_feature_list.json"]
        )
    )

    leakage_drop = set(
        list_from_any_artifact(
            artifacts["phase7/leakage_drop_list.json"]
        )
    )

    final_schema_records = collect_feature_records(
        artifacts["phase7/final_schema.json"],
        artifact_label="phase7/final_schema.json",
    )
    final_schema_features = set(final_schema_records.keys())

    final_lists = extract_string_lists_for_known_keys(
        artifacts["phase7/final_schema.json"]
    )
    for vals in final_lists.values():
        final_schema_features.update(vals)

    feature_roles = roles_from_artifact(
        artifacts["phase8/feature_roles.json"]
    )

    entries = []
    missing_definition = []
    missing_role = []
    conflicts = []

    for feature in columns:
        fragments = combined_records.get(feature, [])

        entry = build_feature_entry(
            feature=feature,
            fragments=fragments,
            phase8_role=feature_roles.get(feature),
            in_training=feature in training_features,
            leakage_dropped=feature in leakage_drop,
            final_schema_present=feature in final_schema_features,
            app=app,
        )

        if not fragments:
            missing_definition.append(feature)

        if entry["role"] is None:
            missing_role.append(feature)

        for normalized_name, keys in (
            ("data_type", DTYPE_KEYS),
            ("description", DESCRIPTION_KEYS),
            ("formula_or_rule", FORMULA_KEYS),
            ("feature_group", GROUP_KEYS),
        ):
            vals = candidate_values(fragments, keys)
            if len(vals) > 1:
                conflicts.append({
                    "feature": feature,
                    "field": normalized_name,
                    "values": vals,
                })

        entries.append(entry)

    report = {
        "application": app.upper(),
        "output_root": str(output_dir),
        "column_source": column_source,
        "fallback_header_file": fallback_path,
        "phase8_column_count": len(columns),
        "documented_column_count": len(columns) - len(missing_definition),
        "missing_definition_count": len(missing_definition),
        "missing_role_count": len(missing_role),
        "metadata_conflict_count": len(conflicts),
        "training_feature_count_detected": len(training_features),
        "leakage_drop_count_detected": len(leakage_drop),
        "missing_definitions": missing_definition,
        "missing_roles": missing_role,
        "metadata_conflicts": conflicts,
        "artifact_paths": {
            label: str(path) for label, path in paths.items()
        },
    }

    return {
        "application": app.upper(),
        "column_count": len(columns),
        "columns": entries,
    }, report


def merge_application_schemas(app_schemas: list[dict[str, Any]]) -> dict[str, Any]:
    by_name: dict[str, dict[str, Any]] = {}
    app_column_order: dict[str, list[str]] = {}

    for app_schema in app_schemas:
        app = app_schema["application"]
        app_column_order[app] = []

        for entry in app_schema["columns"]:
            name = entry["name"]
            app_column_order[app].append(name)

            if name not in by_name:
                by_name[name] = json.loads(json.dumps(entry))
                by_name[name]["pipeline_status_by_application"] = {
                    app: entry["pipeline_status"]
                }
                by_name[name].pop("pipeline_status", None)
                continue

            target = by_name[name]
            target["applications"] = unique_keep_order(
                target.get("applications", []) + entry.get("applications", [])
            )

            for key in (
                "data_type", "role", "origin", "feature_group",
                "description", "formula_or_rule",
            ):
                old = target.get(key)
                new = entry.get(key)

                if old is None and new is not None:
                    target[key] = new
                elif old is not None and new is not None and old != new:
                    target.setdefault("application_specific", {})
                    target["application_specific"].setdefault(app, {})[key] = new

            target.setdefault("pipeline_status_by_application", {})[app] = entry[
                "pipeline_status"
            ]

            target["source_artifacts"] = unique_keep_order(
                target.get("source_artifacts", [])
                + entry.get("source_artifacts", [])
            )

    return {
        "schema_version": 1,
        "generated_at_utc": now_iso(),
        "generated_by": {
            "script": "tools/finalization/step-4/script.py",
            "version": SCRIPT_VERSION,
        },
        "scope": ["HTTP", "TLS"],
        "source_of_truth": {
            "exported_columns": (
                "Phase 8 schema.json; dataset header only as fallback."
            ),
            "metadata_enrichment": [
                "Phase 5 base_feature_schema.json",
                "Phase 5 feature_manifest.json",
                "Phase 6 computed_feature_schema.json",
                "Phase 6 computed_feature_rules.json",
                "Phase 7 final_schema.json",
                "Phase 7 leakage_drop_list.json",
                "Phase 7 training_feature_list.json",
                "Phase 8 feature_roles.json",
            ],
        },
        "notes": [
            "Documents columns exported by final Phase 8 artifacts.",
            "Missing metadata is left null instead of invented.",
            "MI/RFE/PCA artifacts are documented separately under experiments/.",
        ],
        "application_column_order": app_column_order,
        "feature_count_union": len(by_name),
        "features": list(by_name.values()),
    }


def main() -> int:
    root = project_root_from_script()

    feature_schema_path = (
        root
        / RELEASE_DIRNAME
        / "metadata"
        / "feature_schema.json"
    )

    step_dir = Path(__file__).resolve().parent
    report_path = step_dir / "schema_build_report.json"

    print("=" * 80)
    print("STEP 4 — BUILD FEATURE SCHEMA")
    print("=" * 80)
    print(f"Project root : {root}")
    print(f"Output       : {feature_schema_path}")
    print(f"Report       : {report_path}")
    print("=" * 80)

    app_schemas = []
    app_reports = []
    failed_apps = []

    for app in APPS:
        print(f"\n[{app.upper()}] Reading Phase 5–8 artifacts...")

        try:
            schema, report = process_app(root, app)
            app_schemas.append(schema)
            app_reports.append(report)

            print(
                f"[{app.upper()}] Columns={report['phase8_column_count']}, "
                f"documented={report['documented_column_count']}, "
                f"missing_definition={report['missing_definition_count']}, "
                f"missing_role={report['missing_role_count']}, "
                f"conflicts={report['metadata_conflict_count']}"
            )

        except Exception as exc:
            failed_apps.append({
                "application": app.upper(),
                "error": str(exc),
            })
            print(f"[{app.upper()}] ERROR: {exc}", file=sys.stderr)

    status = "PASS"

    if failed_apps:
        status = "FAIL"
    elif any(
        r["missing_definition_count"] > 0
        or r["missing_role_count"] > 0
        or r["metadata_conflict_count"] > 0
        for r in app_reports
    ):
        status = "WARNING"

    report = {
        "report_type": "feature_schema_build",
        "script_version": SCRIPT_VERSION,
        "generated_at_utc": now_iso(),
        "status": status,
        "project_root": str(root),
        "feature_schema_output": str(feature_schema_path),
        "applications": app_reports,
        "failed_applications": failed_apps,
    }

    write_json_atomic(report_path, report)

    if status == "FAIL":
        print("\nSTEP 4 FAILED")
        print(f"See: {report_path}")
        return 1

    merged = merge_application_schemas(app_schemas)
    write_json_atomic(feature_schema_path, merged)

    print()
    print("=" * 80)
    print(f"STEP 4 {status}")
    print("=" * 80)
    print(f"Feature schema : {feature_schema_path}")
    print(f"Build report   : {report_path}")
    print(f"Union features : {merged['feature_count_union']}")

    if status == "WARNING":
        print(
            "WARNING: schema berhasil dibuat, tetapi cek "
            "schema_build_report.json sebelum dianggap final."
        )
    else:
        print("No schema metadata warning detected.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
