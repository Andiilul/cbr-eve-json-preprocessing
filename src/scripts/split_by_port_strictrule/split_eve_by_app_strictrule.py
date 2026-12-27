"""Reclassify existing HTTP/TLS files in one pass per source. Python 3.10+.

Place in eve-progress/src/scripts/split_by_port_strictrule and run in VS Code.
The legacy classifier mirrors detect_selected_app_matches in split_by_port.
"""

from collections import Counter
from contextlib import ExitStack
import csv
from datetime import datetime
from functools import lru_cache
import json
from pathlib import Path
import re
from shutil import get_terminal_size
import time


INPUT_MODE = "split"  # Use "raw" to compare both rules on the original EVE file.
RAW_EVE = Path("E:/eve.json")
WRITE_JSONL = False  # True also exports strict HTTP/TLS and port-associated files.
WORKSPACE = Path(__file__).resolve().parents[3]
OUTPUT_DIR = WORKSPACE / "data" / "eve_json_strictrule"
DEFAULT_PORTS = {"http": {80, 8000, 8008, 8080, 8888}, "tls": {443, 8443}}
HISTORICAL_COUNTS = {"http": 62_797_725, "tls": 167_638_332}
UNKNOWN = {"", "unknown", "failed"}
APPLICATION_EVENTS = {"http", "http2", "http3", "tls", "quic", "dns", "ssh",
                      "smtp", "ftp", "ftp_data", "smb", "rdp", "mqtt", "dhcp",
                      "ike", "ntp", "snmp", "bittorrent_dht", "sip", "dcerpc"}
GROUPS = ("HTTP", "TLS", "HTTP_ASSOCIATED", "TLS_ASSOCIATED", "QUIC", "OTHER",
          "CONFLICT", "UNKNOWN")


@lru_cache(maxsize=4096)
def normalize_string(value):
    value = value.strip().lower().replace("-", "_").replace(".", "_").replace("/", "_")
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]+", "_", value)).strip("_")


def normalize(value):
    return "" if value is None else normalize_string(str(value))


def port_number(value):
    # Match the old splitter's int conversion for the historical comparison.
    try:
        return int(value)
    except (ValueError, TypeError, OverflowError):
        return None


def legacy_reason(app, event, src, dst, target, ports):
    if app == target:
        return "app_proto"
    if event == target:
        return "event_type"
    return "port_fallback" if src in ports or dst in ports else "unmatched"


def protocol_family(name):
    return "http" if name in {"http", "http2", "http3"} else name


def classify_strict(record, app, event, src, dst, ports):
    evidence = set()
    if app not in UNKNOWN:
        evidence.add(protocol_family(app))
    if event in APPLICATION_EVENTS:
        evidence.add(protocol_family(event))
    for protocol in ("http", "tls", "quic"):
        # Top-level metadata only. Do not inspect embedded alert payloads.
        metadata = record.get(protocol)
        if isinstance(metadata, dict) and metadata:
            evidence.add(protocol)
    if len(evidence) > 1:
        return "CONFLICT"
    if evidence:
        protocol = next(iter(evidence))
        return {"http": "HTTP", "tls": "TLS", "quic": "QUIC"}.get(protocol, "OTHER")

    if str(record.get("proto", "")).upper() != "TCP":
        return "UNKNOWN"
    direction = normalize(record.get("direction"))
    server_port = dst if direction == "to_server" else src if direction == "to_client" else None
    http = server_port in ports["http"]
    tls = server_port in ports["tls"]
    if http and tls:
        return "CONFLICT"
    if http:
        return "HTTP_ASSOCIATED"
    if tls:
        return "TLS_ASSOCIATED"
    return "UNKNOWN"


def load_ports(path):
    if not path.is_file():
        return DEFAULT_PORTS
    ports = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        name, values = (item.strip() for item in line.split("=", 1))
        if name in DEFAULT_PORTS:
            ports[name] = {int(v.strip()) for v in values.split(",") if v.strip()}
    if set(ports) != set(DEFAULT_PORTS) or any(not group or min(group) < 0 or max(group) > 65535 for group in ports.values()):
        raise ValueError(f"Daftar port HTTP/TLS tidak lengkap atau tidak valid di {path}")
    return ports


def reject_constant(value):
    raise ValueError(f"Invalid JSON constant {value}")


def scan(source, ports, writers=None, show_progress=False):
    before = source.stat()
    totals = Counter()
    transitions = Counter()
    routes = {"http": Counter(), "tls": Counter()}
    started = last_update = time.monotonic()
    width = max(1, get_terminal_size((100, 24)).columns - 2)
    try:
        with source.open("rb", buffering=8 * 1024 * 1024) as stream:
            for line_no, raw in enumerate(stream, 1):
                totals["lines"] += 1
                if show_progress and line_no % 10000 == 0:
                    now = time.monotonic()
                    if now - last_update >= 0.5:
                        pos = stream.tell()
                        fraction = min(1, pos / max(1, before.st_size))
                        filled = int(16 * fraction)
                        status = (f"Split [{'#' * filled}{'-' * (16 - filled)}] {fraction:6.2%} | "
                                  f"{line_no:,} baris | {line_no / (now - started):,.0f}/s")
                        print("\r" + status[:width].ljust(width), end="", flush=True)
                        last_update = now
                if not raw.strip():
                    totals["blank"] += 1
                    continue
                try:
                    record = json.loads(raw, parse_constant=reject_constant)
                except (ValueError, RecursionError):
                    totals["malformed"] += 1
                    continue
                if not isinstance(record, dict):
                    totals["non_object"] += 1
                    continue
                totals["valid_objects"] += 1
                app, event = normalize(record.get("app_proto")), normalize(record.get("event_type"))
                src, dst = port_number(record.get("src_port")), port_number(record.get("dest_port"))
                http = legacy_reason(app, event, src, dst, "http", ports["http"])
                tls = legacy_reason(app, event, src, dst, "tls", ports["tls"])
                routes["http"][http] += 1
                routes["tls"][tls] += 1
                old = ("HTTP+TLS" if http != "unmatched" and tls != "unmatched" else
                       "HTTP" if http != "unmatched" else "TLS" if tls != "unmatched" else "NEITHER")
                group = classify_strict(record, app, event, src, dst, ports)
                transitions[old, group] += 1
                if writers and group in writers:
                    clean = raw.removeprefix(b"\xef\xbb\xbf") if line_no == 1 else raw
                    writers[group].write(clean if clean.endswith(b"\n") else clean + b"\n")
    finally:
        if show_progress:
            print("\r" + " " * width + "\r", end="", flush=True)
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise RuntimeError(f"File input berubah saat dibaca: {source}")
    assert sum(transitions.values()) == totals["valid_objects"]
    assert sum(totals[k] for k in ("blank", "malformed", "non_object", "valid_objects")) == totals["lines"]
    return totals, transitions, routes, time.monotonic() - started


def historical_counts():
    for path in (WORKSPACE / "data/eve_json/split_summary.json", WORKSPACE / "data/split_summary.json"):
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            return {app: int(data["apps"][app]["written_rows"]) for app in DEFAULT_PORTS}, str(path)
    return HISTORICAL_COUNTS, "Snapshot split_summary.json HTTP/TLS yang disalin ke laptop"


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(columns)
        writer.writerows(rows)


def process_source(source, output, ports):
    output.mkdir(exist_ok=True)
    with ExitStack() as stack:
        writers = {group: stack.enter_context((output / f"{group.lower()}.jsonl.partial").open("wb"))
                   for group in GROUPS[:4]} if WRITE_JSONL else None
        totals, transitions, routes, seconds = scan(source, ports, writers, show_progress=True)
    strict = {group: sum(n for (_, label), n in transitions.items() if label == group) for group in GROUPS}
    report = {"source": str(source.resolve()), "seconds": seconds, "input": dict(totals),
              "legacy_routes": routes,
              "legacy_both_on_same_input": sum(n for (old, _), n in transitions.items() if old == "HTTP+TLS"),
              "strict_groups": strict}
    if WRITE_JSONL:
        for group in GROUPS[:4]:
            partial = output / f"{group.lower()}.jsonl.partial"
            partial.rename(partial.with_suffix(""))
    return report, transitions


def main():
    if INPUT_MODE == "split":
        source_dir = WORKSPACE / "data" / "eve_json"
        sources = {f"from_{app}": source_dir / f"eve_{app}.jsonl" for app in DEFAULT_PORTS}
    elif INPUT_MODE == "raw":
        sources = {"raw": RAW_EVE}
    else:
        raise ValueError('INPUT_MODE harus "split" atau "raw".')
    missing = [str(source) for source in sources.values() if not source.is_file()]
    if missing:
        raise FileNotFoundError("Input belum ditemukan:\n" + "\n".join(missing))
    if INPUT_MODE == "split" and sources["from_http"].samefile(sources["from_tls"]):
        raise ValueError("Input HTTP dan TLS harus berupa dua file berbeda.")
    ports = load_ports(WORKSPACE / "config/ports.txt")
    run = OUTPUT_DIR / datetime.now().strftime("strict-split-%Y%m%d-%H%M%S-%f")
    run.mkdir(parents=True)
    print(f"Hasil {run}", flush=True)
    status = run / "status.txt"
    status.write_text("RUNNING\n", encoding="utf-8")
    try:
        results = {}
        transition_rows = []
        for name, source in sources.items():
            print(f"Baca {source}", flush=True)
            output = run / name if INPUT_MODE == "split" else run
            result, transitions = process_source(source, output, ports)
            results[name] = result
            transition_rows.extend((name, old, group, n) for (old, group), n in sorted(transitions.items()))
        report = {"input_mode": INPUT_MODE, "ports": {a: sorted(p) for a, p in ports.items()},
                  "jsonl_written": WRITE_JSONL, "deduplicated": False,
                  "strict_scope": "One group per record using evidence on that record. No cross-record flow propagation. Port association requires TCP and explicit direction."}
        if INPUT_MODE == "split":
            report["sources"] = results
            report["comparison_scope"] = "Counts per existing source file. Legacy rule matches are not verified cross-file duplicates."
            write_csv(run / "comparison.csv", ("source", "input_lines", "valid_objects", *GROUPS),
                      [(name, result["input"].get("lines", 0), result["input"].get("valid_objects", 0),
                        *(result["strict_groups"][group] for group in GROUPS)) for name, result in results.items()])
            write_csv(run / "transitions.csv", ("source", "legacy_membership", "strict_group", "lines"), transition_rows)
        else:
            result = results["raw"]
            historical, historical_source = historical_counts()
            comparison = []
            for app in DEFAULT_PORTS:
                explicit = result["strict_groups"][app.upper()]
                associated = result["strict_groups"][f"{app.upper()}_ASSOCIATED"]
                legacy = result["input"].get("valid_objects", 0) - result["legacy_routes"][app]["unmatched"]
                comparison.append({"group": app.upper(), "historical_lines": historical[app],
                                   "legacy_same_input": legacy, "legacy_minus_historical": legacy - historical[app],
                                   "strict_explicit": explicit, "strict_port_associated": associated,
                                   "strict_explicit_minus_legacy": explicit - legacy})
            report.update(result, historical_source=historical_source, comparison=comparison,
                          comparison_scope="Legacy membership replayed on objects accepted by this raw scan.")
            write_csv(run / "comparison.csv", comparison[0].keys(), [row.values() for row in comparison])
            write_csv(run / "transitions.csv", ("legacy_membership", "strict_group", "lines"),
                      [row[1:] for row in transition_rows])
        (run / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        status.write_text("COMPLETED\n", encoding="utf-8")
    except BaseException:
        status.write_text("INCOMPLETE\n", encoding="utf-8")
        raise
    for name, result in results.items():
        print(f"{name}: " + " | ".join(f"{group} {count:,}" for group, count in result["strict_groups"].items()))
    print(f"Buka {run / 'comparison.csv'}")


if __name__ == "__main__":
    main()
