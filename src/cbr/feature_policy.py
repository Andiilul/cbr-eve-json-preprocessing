from __future__ import annotations

"""Shared modeling feature safety policy.

This module is the single source of truth for hard leakage guards used by
Phase 7, Phase 10, Phase 11, Phase 12, and Phase 13.

Behavior-only aggregates such as ``event_count_window`` and
``unique_dest_ip_window`` are intentionally not forbidden here. They do not
contain alert values directly. Features that encode alert presence/absence or
were used as direct refinement evidence are forbidden.
"""

from typing import Any, Iterable


MODEL_FORBIDDEN_EXACT: frozenset[str] = frozenset({
    # Targets / labels.
    "Target",
    "Target_alert",
    "Target_refined",
    "Target_prelim",
    "is_malicious",

    # Identifiers / split / audit keys.
    "timestamp",
    "window_start",
    "src_ip",
    "dest_ip",
    "flow_id",
    "community_id",
    "first_seen",
    "last_seen",

    # High-risk categorical proxy.
    "event_type",
    "event_type_h",
    "event_type_raw",

    # Direct alert evidence.
    "has_alert",
    "alert_category",
    "alert_category_h",
    "alert_severity",
    "alert_signature",
    "alert_signature_h",
    "alert_signature_id",
    "alert_gid",
    "alert_rev",
    "alert_action",
    "alert_metadata",

    # Alert-window aggregates and their complements.
    "alert_count_window",
    "valid_alert_count_window",
    "event_type_alert_count_window",
    "base_alert_positive_count_window",
    "no_alert_count_window",

    # Label explanation / audit.
    "label_source",
    "label_source_h",
    "label_reason",
    "label_reason_h",
    "label_status",
    "label_status_h",
    "label_status_final",
    "label_status_final_h",
    "label_confidence",
    "refinement_reason",
    "suspicious_by_probe",

    # Direct refinement scores / evidence.
    "probe_score_no_alert",
    "probe_score_with_alert",
    "probe_level",
    "probe_reason",
    "probe_reason_h",
    "is_suspicious_window",
    "fanout_high",
    "same_alert_window",
    "near_alert_window",
    "matched_alert_window",
    "minutes_to_alert_window",
})

MODEL_FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "alert_",
    "label_",
    "evidence_",
)

MODEL_FORBIDDEN_SUFFIXES: tuple[str, ...] = (
    "_raw",
)

# Review-only behavior aggregates. These are not automatically dropped because
# they are derived from traffic behavior rather than alert values.
REVIEW_ONLY_BEHAVIORAL_FEATURES: frozenset[str] = frozenset({
    "event_count_window",
    "unique_dest_ip_window",
    "unique_dest_port_window",
    "total_bytes_window",
    "total_pkts_window",
})

_EXACT_LOWER = frozenset(x.lower() for x in MODEL_FORBIDDEN_EXACT)


def is_forbidden_model_feature(name: Any, target_col: str | None = None) -> bool:
    """Return True when a column is unsafe for feature selection/training."""
    value = str(name or "").strip()
    if not value:
        return True

    low = value.lower()
    if target_col and low == str(target_col).strip().lower():
        return True
    if low in _EXACT_LOWER:
        return True
    if any(low.startswith(prefix) for prefix in MODEL_FORBIDDEN_PREFIXES):
        return True
    if any(low.endswith(suffix) for suffix in MODEL_FORBIDDEN_SUFFIXES):
        return True
    return False


def forbidden_model_features(
    features: Iterable[Any],
    *,
    target_col: str | None = None,
) -> list[str]:
    """Return unique forbidden feature names while preserving input order."""
    out: list[str] = []
    seen: set[str] = set()
    for feature in features:
        name = str(feature or "").strip()
        if not name or name in seen:
            continue
        if is_forbidden_model_feature(name, target_col):
            out.append(name)
            seen.add(name)
    return out


def assert_no_forbidden_model_features(
    features: Iterable[Any],
    *,
    stage: str,
    target_col: str | None = None,
) -> None:
    """Fail loudly instead of allowing leakage to pass to a later phase."""
    found = forbidden_model_features(features, target_col=target_col)
    if found:
        raise RuntimeError(
            f"{stage}: forbidden/leakage features reached the modeling contract: "
            + ", ".join(found)
        )
