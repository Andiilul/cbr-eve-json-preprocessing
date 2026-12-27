"""Shared label-source and optional probing-feature contract (no data I/O)."""
from typing import Any

PROBING_FEATURES = frozenset({
    "event_count_window", "unique_dest_ip_window", "unique_dest_port_window",
    "total_bytes_window", "total_pkts_window", "bytes_per_event_window", "pkts_per_event_window",
    "alert_count_window", "event_type_alert_count_window", "valid_alert_count_window",
    "base_alert_positive_count_window", "no_alert_count_window", "probe_score_no_alert",
    "probe_score_with_alert", "fanout_high", "is_suspicious_window",
})


def mode(cfg: Any) -> str:
    value = getattr(getattr(cfg, "labeling", None), "mode", "alert_refinement")
    if value not in {"alert_refinement", "existing_labels"}:
        raise ValueError(f"Unknown labeling.mode: {value!r}")
    return value


def phase_enabled(cfg: Any, number: int) -> bool:
    toggles = getattr(cfg, "phases", None)
    return bool(getattr(toggles, f"phase{number}", True))


def probing_features_enabled(cfg: Any) -> bool:
    return phase_enabled(cfg, 3) and bool(getattr(getattr(cfg, "labeling", None), "include_probing_features", True))


def read_existing_label(event: dict, cfg: Any, *, line_number: int) -> int:
    labeling = cfg.labeling
    field = labeling.input_field.strip()
    if not field:
        raise ValueError("Set labeling.input_field before using existing_labels")
    value = event
    if field in event:  # Literal dotted keys take priority over nested lookup.
        value = event[field]
    else:
        for part in field.split("."):
            if not isinstance(value, dict) or part not in value:
                raise ValueError(f"Missing label field {field!r} at JSONL line {line_number}")
            value = value[part]
    if value is None or isinstance(value, (dict, list)):
        raise ValueError(f"Invalid label type in {field!r} at JSONL line {line_number}")
    key = str(value).strip().casefold()
    mapping = {str(k).strip().casefold(): v for k, v in labeling.value_map.items()}
    if key not in mapping:
        raise ValueError(f"Unmapped label in {field!r} at JSONL line {line_number}; configure labeling.value_map")
    result = mapping[key]
    if type(result) is not int or result not in (0, 1):
        raise ValueError("Existing label mapping must produce integer 0 or 1")
    return result
