"""Read-only EVE audit. Python 3.10+, standard library only; run all checks.

HTTP then TLS are scanned once each, with all checks in the same pass. SQLite retains hash/count indexes
and flow-counter evidence on disk; results are finalized after both scans.
No model training, source mutation, or attack ground-truth validation.
"""
from __future__ import annotations

from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import sqlite3
import shutil
import sys
import threading
import time
import traceback

PORTS = {"http": {80, 8000, 8008, 8080, 8888}, "tls": {443, 8443}}
IGNORED = {"generic protocol decode", "generic protocol command decode"}
FIELDS = ("pkts_toserver", "pkts_toclient", "bytes_toserver", "bytes_toclient")
UNKNOWN = {"", "unknown", "failed"}
GENERIC_EVENTS = {"", "flow", "alert", "anomaly", "stats", "unknown"}
PRINT_INTERVAL = 20  # progress.json checkpoint interval, not terminal output
BATCH_RECORDS = 30000
SQLITE_CACHE_MIB = 128


class Progress:
    """One terminal line for scan progress and indeterminate SQL phases."""
    def __init__(self):
        self.label = "Preparing"
        self.done = self.total = self.rows = None
        self.started = time.monotonic()
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._render, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def phase(self, label):
        with self.lock:
            self.label, self.done, self.total, self.rows = label, None, None, None
            self.started = time.monotonic()

    def scan(self, label, done, total, rows):
        with self.lock:
            if label != self.label:
                self.started = time.monotonic()
            self.label, self.done, self.total, self.rows = label, done, total, rows

    def _render(self):
        tick = 0
        while not self.stop.wait(0.25):
            with self.lock:
                label, done, total, rows, started = self.label, self.done, self.total, self.rows, self.started
            elapsed = max(time.monotonic() - started, 0.001)
            if total is not None:
                fraction = min(done / total, 1.0) if total else 1.0
                filled = int(fraction * 16)
                bar = "#" * filled + "-" * (16 - filled)
                eta = f"{(total-done)/(done/elapsed)/60:.1f}m" if done else "?"
                line = f"{label} [{bar}] {fraction:6.2%} | {rows:,} rec | {rows/elapsed:,.0f}/s | ETA {eta}"
            else:
                spinner = "|/-\\"[tick % 4]
                line = f"{label} {spinner} | {elapsed/60:.1f}m"
            width = max(1, shutil.get_terminal_size((100, 24)).columns - 2)
            # Stay below terminal width to prevent wrapping; overwrite the same line.
            sys.stdout.write("\r" + line[:width].ljust(width))
            sys.stdout.flush()
            tick += 1

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()
        width = max(1, shutil.get_terminal_size((100, 24)).columns - 2)
        sys.stdout.write("\r" + " " * width + "\r")
        sys.stdout.flush()


@lru_cache(maxsize=4096)
def normalized_string(s):
    s = s.strip().lower().replace("-", "_").replace(".", "_").replace("/", "_")
    return re.sub("_+", "_", re.sub("[^a-z0-9_]+", "_", s)).strip("_")


def norm(x):
    return normalized_string(str(x or ""))


def dumps(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


@lru_cache(maxsize=16384)
def scalar_json(x):
    return dumps(x)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def nonnegative_int(x):
    if isinstance(x, bool) or x is None:
        return None
    try:
        if isinstance(x, float) and (not math.isfinite(x) or not x.is_integer()):
            return None
        n = int(x)
        return n if 0 <= n <= 2**63 - 1 else None
    except (ValueError, TypeError, OverflowError):
        return None


def reason(event, target, ports):
    if norm(event.get("app_proto")) == target:
        return "app_proto"
    if norm(event.get("event_type")) == target:
        return "event_type"
    if any(nonnegative_int(event.get(k)) in ports[target] for k in ("src_port", "dest_port")):
        return "port_fallback"
    return "unmatched"


def timestamp(x):
    if not isinstance(x, str):
        return None
    try:
        t = datetime.fromisoformat(x.replace("Z", "+00:00"))
        return t if t.tzinfo is not None else None
    except ValueError:
        return None


def flow_identity(e):
    # The two inputs MUST come from the same capture/sensor namespace.
    # Missing endpoints are excluded instead of inventing a flow assignment.
    fid = e.get("flow_id")
    if isinstance(fid, bool) or not isinstance(fid, (str, int)) or str(fid).strip() == "":
        return None
    if not all(e.get(k) is not None and str(e.get(k)).strip() for k in ("src_ip", "dest_ip", "proto")):
        return None
    proto = str(e["proto"]).upper()
    sp, dp = nonnegative_int(e.get("src_port")), nonnegative_int(e.get("dest_port"))
    if proto in {"TCP", "UDP"} and (sp is None or dp is None or sp > 65535 or dp > 65535):
        return None
    endpoints = sorted([(str(e["src_ip"]), -1 if sp is None else sp),
                        (str(e["dest_ip"]), -1 if dp is None else dp)])
    # Explicit sensor/capture tags are retained; in_iface alone is not a sensor ID.
    return dumps([e.get("sensor_id"), e.get("host"), e.get("capture_id"),
                  e.get("in_iface"), str(fid), proto, endpoints])


SCHEMA = """
CREATE TABLE records(hash BLOB PRIMARY KEY, n INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE record_spool(hash BLOB, n INTEGER NOT NULL);
CREATE TABLE stats(dim TEXT, value TEXT, n INTEGER NOT NULL,
 PRIMARY KEY(dim,value)) WITHOUT ROWID;
CREATE TABLE flows(k TEXT PRIMARY KEY, rows INTEGER, alerts INTEGER,
 noalerts INTEGER, counter_rows INTEGER, sum_p REAL, sum_b REAL,
 max_ps INTEGER, max_pc INTEGER, max_bs INTEGER, max_bc INTEGER,
 first_ts TEXT, last_ts TEXT) WITHOUT ROWID;
CREATE TABLE snapshots(k TEXT, counters TEXT, n INTEGER,
 PRIMARY KEY(k,counters)) WITHOUT ROWID;
CREATE TABLE starts(k TEXT, start TEXT, PRIMARY KEY(k,start)) WITHOUT ROWID;
CREATE TABLE flow_protocols(k TEXT, protocol TEXT,
 PRIMARY KEY(k,protocol)) WITHOUT ROWID;
"""
FLOW_UPSERT = """INSERT INTO flows VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(k) DO UPDATE SET rows=rows+excluded.rows,
alerts=alerts+excluded.alerts,noalerts=noalerts+excluded.noalerts,
counter_rows=counter_rows+excluded.counter_rows,
sum_p=sum_p+excluded.sum_p,sum_b=sum_b+excluded.sum_b,
max_ps=max(max_ps,excluded.max_ps),max_pc=max(max_pc,excluded.max_pc),
max_bs=max(max_bs,excluded.max_bs),max_bc=max(max_bc,excluded.max_bc),
first_ts=min(first_ts,excluded.first_ts),last_ts=max(last_ts,excluded.last_ts)"""


def export_query(db, sql, path, params=()):
    cur = db.execute(sql, params)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow([c[0] for c in cur.description])
        while rows := cur.fetchmany(10000):
            w.writerows(rows)


def leaves(x, prefix=""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from leaves(v, f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(x, list):
        for v in x:
            yield from leaves(v, prefix + "[]")
    else:
        yield prefix, x


def scan(app, input_path, out_path, ports, progress=None):
    source, out = Path(input_path), Path(out_path)
    out.mkdir()
    original = source.stat()
    db = sqlite3.connect(out / "index.sqlite")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute(f"PRAGMA cache_size=-{SQLITE_CACHE_MIB * 1024}")
    db.execute("PRAGMA temp_store=FILE")
    db.executescript(SCHEMA)
    counts = Counter()
    stats, hashes = Counter(), Counter()
    flow_rows, snapshots, starts, protocols = {}, Counter(), set(), set()
    examples = {"malformed": [], "unmatched": [], "fallback_known_protocol": [],
                "conflicting_explicit": [], "quic_h3_offer": []}
    begin, last_print = time.monotonic(), time.monotonic()
    input_sha = hashlib.sha256()
    min_t = max_t = previous_t = None
    if progress:
        progress.scan(app.upper() + " scan", 0, original.st_size, 0)

    def stat(dim, value):
        encoded = scalar_json(value) if isinstance(value, str) or value is None else dumps(value)
        stats[(dim, encoded)] += 1

    def example(kind, line, e):
        if len(examples[kind]) < 15:
            examples[kind].append({"line": line, "record": e})

    def flush():
        with db:
            # Append sequentially; build the random-hash index once after the scan.
            db.executemany("INSERT INTO record_spool VALUES(?,?)", hashes.items())
            db.executemany("INSERT INTO stats VALUES(?,?,?) ON CONFLICT(dim,value) DO UPDATE SET n=n+excluded.n",
                           ((d, v, n) for (d, v), n in sorted(stats.items())))
            db.executemany(FLOW_UPSERT, (flow_rows[k] for k in sorted(flow_rows)))
            db.executemany("INSERT INTO snapshots VALUES(?,?,?) ON CONFLICT(k,counters) DO UPDATE SET n=n+excluded.n",
                           ((k, c, n) for (k, c), n in sorted(snapshots.items())))
            db.executemany("INSERT OR IGNORE INTO starts VALUES(?,?)", sorted(starts))
            db.executemany("INSERT OR IGNORE INTO flow_protocols VALUES(?,?)", sorted(protocols))
        hashes.clear(); stats.clear(); flow_rows.clear(); snapshots.clear(); starts.clear(); protocols.clear()

    with source.open("rb") as f:
        for line_no, raw in enumerate(f, 1):
            input_sha.update(raw)
            counts["lines"] += 1
            counts["bytes_read"] += len(raw)
            if progress and line_no % 1000 == 0:
                progress.scan(app.upper() + " scan", counts["bytes_read"], original.st_size, counts["records"])
            if not raw.strip():
                counts["blank_lines"] += 1
                continue
            try:
                # Accept a BOM only at the beginning of the file.
                text = raw.decode("utf-8-sig" if line_no == 1 else "utf-8")
                e = json.loads(text, parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)))
                if not isinstance(e, dict):
                    counts["non_object_json"] += 1
                    continue
                canonical = dumps(e)
            except (ValueError, UnicodeError, RecursionError) as exc:
                counts["malformed_json"] += 1
                example("malformed", line_no, {"error": str(exc), "preview": raw[:160].decode("utf-8", errors="replace")})
                continue
            counts["records"] += 1
            hashes[hashlib.sha256(canonical.encode("utf-8")).digest()] += 1
            ap, et = norm(e.get("app_proto")), norm(e.get("event_type"))
            proto = str(e.get("proto") or "<missing>").upper()
            for key in ("timestamp", "flow_id", "src_ip", "dest_ip", "src_port", "dest_port", "proto", "event_type", "app_proto"):
                if e.get(key) is None or str(e.get(key)).strip() == "":
                    counts[f"missing_{key}"] += 1
            for key in ("src_port", "dest_port"):
                if e.get(key) is not None:
                    port = nonnegative_int(e[key])
                    if port is None or port > 65535:
                        counts[f"invalid_{key}"] += 1
            stat("event_type", et); stat("app_proto", ap); stat("transport", proto)
            stat("app_proto_x_event_type", [ap, et])
            routes = {a: reason(e, a, ports) for a in PORTS}
            for a, route in routes.items():
                stat("legacy_route_to_" + a, route)
            stat("route_pair", routes)
            own = routes[app]
            stat("membership_x_protocol", [own, ap, et, proto])
            if own == "unmatched":
                counts["unmatched_under_configured_legacy_rule"] += 1
                example("unmatched", line_no, e)
            if all(r != "unmatched" for r in routes.values()):
                counts["matches_both_legacy_groups"] += 1
            if own == "port_fallback" and ap not in UNKNOWN:
                counts["fallback_despite_known_app_proto"] += 1
                example("fallback_known_protocol", line_no, e)
            if ap not in UNKNOWN and et not in GENERIC_EVENTS and ap != et:
                counts["different_explicit_names_requires_review"] += 1
                example("conflicting_explicit", line_no, e)
            if own == "port_fallback" or ap == "quic" or et == "quic":
                stat("port_evidence", [own, ap, et, proto, e.get("src_port"), e.get("dest_port")])

            t = timestamp(e.get("timestamp"))
            iso = ""
            if t:
                utc = t.astimezone(timezone.utc)
                iso = utc.isoformat()
                min_t = utc if min_t is None else min(min_t, utc)
                max_t = utc if max_t is None else max(max_t, utc)
                if previous_t and utc < previous_t:
                    counts["timestamps_decrease_in_file_order"] += 1
                previous_t = utc
                stat("hour_utc", utc.strftime("%Y-%m-%dT%H:00Z"))
                stat("day_as_logged", t.strftime("%Y-%m-%d"))
                stat("timestamp_offset", str(t.utcoffset()))
            else:
                counts["invalid_or_naive_timestamp"] += 1

            alert = e.get("alert")
            ad = alert if isinstance(alert, dict) else {}
            category = str(ad.get("category") or "").strip().lower()
            severity = nonnegative_int(ad.get("severity"))
            valid_pipeline = isinstance(alert, dict) and severity is not None and severity > 0 and category not in IGNORED
            valid_splitter = isinstance(alert, dict) and ad.get("severity") is not None and str(ad.get("severity")).strip() != "" and category not in IGNORED
            positive = et == "alert" or valid_pipeline
            counts["event_type_alert"] += int(et == "alert")
            counts["alert_object"] += int(isinstance(alert, dict))
            counts["valid_alert_pipeline"] += int(valid_pipeline)
            counts["valid_alert_splitter"] += int(valid_splitter)
            counts["splitter_pipeline_valid_alert_disagreement"] += int(valid_pipeline != valid_splitter)
            counts["base_alert_positive_pipeline"] += int(positive)
            counts["ignored_category_alert_objects"] += int(isinstance(alert, dict) and category in IGNORED)
            if isinstance(alert, dict):
                stat("alert_category", category)
                stat("alert_signature", [ad.get("gid"), ad.get("signature_id"), ad.get("signature")])
                stat("alert_severity", ad.get("severity"))

            for obj in ("http", "tls", "quic", "flow"):
                counts["object_" + obj] += int(isinstance(e.get(obj), dict))
            # Field paths are counted per event, not per array element.
            paths = set()
            for obj in ("http", "tls", "quic"):
                if isinstance(e.get(obj), dict):
                    paths.update(p for p, _ in leaves(e[obj], obj))
            for p in paths:
                stat("metadata_field_presence", p)
            q = e.get("quic") if isinstance(e.get("quic"), dict) else {}
            ext = q.get("extensions")
            if isinstance(ext, list):
                for extension in ext:
                    if not isinstance(extension, dict):
                        continue
                    name = str(extension.get("name") or "").lower()
                    if str(extension.get("type")) == "16" or "alpn" in name or "application_layer_protocol" in norm(name):
                        stat("quic_alpn_extension_values", extension.get("values"))
                        values = extension.get("values")
                        if isinstance(values, list) and "h3" in values:
                            counts["quic_records_h3_in_hello_extension"] += 1
                            example("quic_h3_offer", line_no, e)
                        # Log content alone does not establish selected/negotiated ALPN.

            flow = e.get("flow") if isinstance(e.get("flow"), dict) else {}
            nums = [nonnegative_int(flow.get(k)) for k in FIELDS]
            for k, n in zip(FIELDS, nums):
                if k in flow:
                    counts["present_counter_" + k] += 1
                    if n is None:
                        counts["invalid_counter_" + k] += 1
            any_counter = any(n is not None for n in nums)
            ps, pc, bs, bc = [n or 0 for n in nums]
            counts["sum_packet_counters_per_event"] += ps + pc
            counts["sum_byte_counters_per_event"] += bs + bc
            if any_counter:
                stat("counter_event_type", et)
            fk = flow_identity(e)
            if fk is None:
                counts["records_without_reliable_flow_key"] += 1
            else:
                row = flow_rows.get(fk)
                if row is None:
                    flow_rows[fk] = [fk, 1, int(positive), int(not positive), int(any_counter),
                                     ps + pc, bs + bc, ps, pc, bs, bc, iso, iso]
                else:
                    row[1] += 1
                    row[2] += int(positive)
                    row[3] += int(not positive)
                    row[4] += int(any_counter)
                    row[5] += ps + pc
                    row[6] += bs + bc
                    for idx, val in zip((7, 8, 9, 10), (ps, pc, bs, bc)):
                        row[idx] = max(row[idx], val)
                    row[11], row[12] = min(row[11], iso), max(row[12], iso)
                if any_counter:
                    # Include absent values; partial snapshots are not equated to full zero counters.
                    snapshots[(fk, dumps(nums))] += 1
                if flow.get("start") is not None:
                    starts.add((fk, str(flow["start"])))
                if ap not in UNKNOWN:
                    protocols.add((fk, ap))
                elif et not in GENERIC_EVENTS:
                    protocols.add((fk, et))
            if counts["records"] % BATCH_RECORDS == 0:
                flush()
            now = time.monotonic()
            if now - last_print >= PRINT_INTERVAL:
                write_json(out / "progress.json", {"status": "scanning", "counts": dict(counts)})
                last_print = now
    if progress:
        progress.phase(app.upper() + " finalizing indexes / counter audit")
    flush()
    end_stat = source.stat()
    if original.st_size != end_stat.st_size or original.st_mtime_ns != end_stat.st_mtime_ns:
        raise RuntimeError(f"Input changed during scan: {source}")
    if progress:
        progress.phase(app.upper() + " sorting / building record hash index")
    with db:
        db.execute("INSERT INTO records SELECT hash,sum(n) FROM record_spool GROUP BY hash ORDER BY hash")
        db.execute("DROP TABLE record_spool")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    unique_records = db.execute("SELECT count(*) FROM records").fetchone()[0]
    flow_summary = dict(zip(
        ["flow_keys", "multi_record_flow_keys", "flow_keys_with_repeated_counter_events",
         "noalert_records_in_flow_with_alert", "event_packet_sum_on_keyed_flows", "event_byte_sum_on_keyed_flows",
         "sum_of_per_direction_packet_maxima", "sum_of_per_direction_byte_maxima"],
        db.execute("""SELECT count(*),coalesce(sum(rows>1),0),coalesce(sum(counter_rows>1),0),
        coalesce(sum(CASE WHEN alerts>0 THEN noalerts ELSE 0 END),0),
        coalesce(sum(sum_p),0),coalesce(sum(sum_b),0),coalesce(sum(max_ps+max_pc),0),
        coalesce(sum(max_bs+max_bc),0) FROM flows""").fetchone()))
    flow_summary["repeated_identical_counter_snapshot_extra_events"] = db.execute(
        "SELECT coalesce(sum(n-1),0) FROM snapshots WHERE n>1").fetchone()[0]
    flow_summary["keys_with_multiple_flow_start_values"] = db.execute(
        "SELECT count(*) FROM (SELECT k FROM starts GROUP BY k HAVING count(*)>1)").fetchone()[0]
    flow_summary["keys_with_multiple_protocol_names"] = db.execute(
        "SELECT count(*) FROM (SELECT k FROM flow_protocols GROUP BY k HAVING count(*)>1)").fetchone()[0]
    export_query(db, "SELECT dim,value,n FROM stats ORDER BY dim,n DESC", out / "distributions.csv")
    export_query(db, """SELECT k,rows,alerts,noalerts,counter_rows,sum_p,sum_b,max_ps,max_pc,max_bs,max_bc,
        first_ts,last_ts FROM flows WHERE counter_rows>1
        ORDER BY sum_b-(max_bs+max_bc) DESC LIMIT 50""", out / "counter_flow_examples.csv")
    export_query(db, "SELECT k,counters,n FROM snapshots WHERE n>1 ORDER BY n DESC LIMIT 50",
                 out / "repeated_snapshot_examples.csv")
    export_query(db, "SELECT k,count(*) AS distinct_start_count FROM starts GROUP BY k HAVING count(*)>1 LIMIT 50",
                 out / "flow_key_ambiguity_examples.csv")
    result = {"app": app, "input": str(source.resolve()), "input_size_bytes": original.st_size,
              "input_sha256": input_sha.hexdigest(), "counts": dict(counts),
              "input_mtime_ns": original.st_mtime_ns,
              "audit_version": 2,
              "ports": {a: sorted(p) for a, p in ports.items()},
              "unique_canonical_record_hashes": unique_records,
              "duplicate_record_extra_occurrences": counts["records"] - unique_records,
              "minimum_event_timestamp_utc": min_t.isoformat() if min_t else None,
              "maximum_event_timestamp_utc": max_t.isoformat() if max_t else None,
              "flow_audit": flow_summary, "seconds": time.monotonic() - begin,
              "flow_scope": "shared capture namespace; sensor/capture/interface + flow_id + unordered endpoints + transport",
              "counter_caveat": "Maxima are diagnostics, NOT corrected traffic totals. Repeated snapshots do not alone prove duplicated packets; zero/missing counters, resets and reused flow keys require review.",
              "alpn_caveat": "h3 in logged hello extensions is an indication/offer, not automatic evidence of negotiated HTTP/3.",
              "status": "completed"}
    write_json(out / "summary.json", result)
    write_json(out / "examples.json", examples)
    write_json(out / "progress.json", {"status": "completed"})
    db.close()
    return result


def compare_artifacts(workspace, summaries, out):
    rows = []
    for app, summary in summaries.items():
        base = workspace / "work_test" / "apps" / app / "outputs"
        for phase, name, field, actual in [
            (3, "summary.json", "rows_scanned", summary["counts"].get("records", 0)),
            (3, "summary.json", "event_type_alert_rows", summary["counts"].get("event_type_alert", 0)),
            (3, "summary.json", "valid_alert_rows", summary["counts"].get("valid_alert_pipeline", 0)),
            (8, "export_summary.json", "rows_seen", summary["counts"].get("records", 0)),
            (8, "export_summary.json", "rows_written", summary["counts"].get("records", 0)),
            (8, "export_summary.json", "target_alert_counts.1", summary["counts"].get("base_alert_positive_pipeline", 0)),
        ]:
            p = base / f"phase{phase}" / name
            try:
                artifact = json.loads(p.read_text(encoding="utf-8-sig"))
                expected = artifact
                for key in field.split("."):
                    expected = expected.get(key) if isinstance(expected, dict) else None
                status = "match" if expected == actual else "different_or_field_missing"
            except (OSError, ValueError) as exc:
                expected, status = None, f"not_read: {exc}"
            rows.append({"app": app, "artifact": str(p), "field": field,
                         "artifact_value": expected, "audit_value": actual, "status": status})
    write_json(out / "artifact_comparison.json", rows)
    return rows


def finish(run, summaries, workspace, progress=None, indexes=None):
    indexes = indexes or {a: run / a / "index.sqlite" for a in ("http", "tls")}
    db = sqlite3.connect(Path(indexes["http"]).resolve().as_uri() + "?mode=ro", uri=True)
    db.execute("ATTACH DATABASE ? AS tls", (Path(indexes["tls"]).resolve().as_uri() + "?mode=ro",))
    overlap = {}
    keys = ["shared_unique_record_hashes", "shared_record_occurrences_min_multiplicity",
            "http_occurrences_with_shared_hash", "tls_occurrences_with_shared_hash"]
    vals = db.execute("""SELECT count(*),coalesce(sum(min(h.n,t.n)),0),
        coalesce(sum(h.n),0),coalesce(sum(t.n),0)
        FROM main.records h JOIN tls.records t ON h.hash=t.hash""").fetchone()
    overlap.update(zip(keys, vals))
    if progress:
        progress.phase("Comparing shared flow keys / exporting overlap")
    overlap["shared_flow_keys"] = db.execute(
        "SELECT count(*) FROM main.flows h JOIN tls.flows t ON h.k=t.k").fetchone()[0]
    export_query(db, """SELECT h.k,h.rows AS http_records,t.rows AS tls_records
        FROM main.flows h JOIN tls.flows t ON h.k=t.k LIMIT 50""", run / "overlap_flow_examples.csv")
    export_query(db, """SELECT hex(h.hash) AS canonical_sha256,h.n AS http_occurrences,t.n AS tls_occurrences
        FROM main.records h JOIN tls.records t ON h.hash=t.hash LIMIT 50""", run / "overlap_record_examples.csv")
    overlap["method"] = "SHA-256 of canonical JSON object; whitespace/key ordering ignored; array order retained. Hash identity has negligible collision risk, not byte-for-byte source identity."
    overlap["scope"] = "Cross-group shared flow keys are not automatically duplicate records. All results cover these two inputs only."
    write_json(run / "overlap_summary.json", overlap)
    db.close()
    artifacts = compare_artifacts(workspace, summaries, run)
    report = ["# Audit dataset HTTP dan TLS", "", "Semua pemeriksaan selesai. Sumber hanya dibaca, tidak diubah.",
              "", "## Overlap", "", f"- Record unik dengan hash sama di kedua file: {overlap[keys[0]]:,}",
              f"- Jumlah kemunculan bersama (minimum multiplicity): {overlap[keys[1]]:,}",
              f"- Flow key muncul di kedua kelompok: {overlap['shared_flow_keys']:,}"]
    for app, s in summaries.items():
        c, f = s["counts"], s["flow_audit"]
        report += ["", f"## {app.upper()}", "", f"- Record objek JSON valid: {c.get('records',0):,}",
                   f"- Malformed JSON: {c.get('malformed_json',0):,}; JSON non-object: {c.get('non_object_json',0):,}",
                   f"- Duplikat record ekstra: {s['duplicate_record_extra_occurrences']:,}",
                   f"- Cocok dua kelompok menurut rule lama: {c.get('matches_both_legacy_groups',0):,}",
                   f"- Fallback walaupun app_proto sudah dikenali: {c.get('fallback_despite_known_app_proto',0):,}",
                   f"- Nama app_proto/event aplikasi berbeda (perlu review, bukan otomatis error): {c.get('different_explicit_names_requires_review',0):,}",
                   f"- Alert positif menurut pipeline: {c.get('base_alert_positive_pipeline',0):,}",
                   f"- Valid alert pipeline / splitter: {c.get('valid_alert_pipeline',0):,} / {c.get('valid_alert_splitter',0):,}",
                   f"- Flow key dengan beberapa event bercounter: {f['flow_keys_with_repeated_counter_events']:,}",
                   f"- Pengulangan snapshot counter identik (kemunculan ekstra): {f['repeated_identical_counter_snapshot_extra_events']:,}",
                   f"- Record tanpa alert pada flow yang memiliki alert: {f['noalert_records_in_flow_with_alert']:,}",
                   f"- Flow key dengan beberapa flow.start: {f['keys_with_multiple_flow_start_values']:,}",
                   f"- Timestamp event UTC: {s['minimum_event_timestamp_utc']} sampai {s['maximum_event_timestamp_utc']}",
                   f"- Durasi scan: {s['seconds']:.1f} detik"]
    report += ["", "## Cara membaca hasil", "",
               "1. distributions.csv memuat semua distribusi, pasangan app_proto/event_type, jalur masuk, transport/port, signature dan field metadata.",
               "2. Penjumlahan counter antar-event dibandingkan maxima per arah hanya diagnosis potensi overlap. Maxima bukan ground truth total trafik dan tidak mengalokasikan paket ke window waktu.",
               "3. Snapshot berulang bisa berasal dari beberapa log untuk flow sama; nol, partial counters, reset dan flow reuse perlu diperiksa. Flow key ambigu dicatat, bukan dianggap koneksi unik pasti.",
               "4. H3 dalam hello extensions adalah indikasi penawaran. Tidak otomatis membuktikan protokol dipilih atau request HTTP/3 berhasil.",
               "5. app_proto berbeda dari nama event aplikasi adalah kandidat review, bukan otomatis konflik parser.",
               "6. Audit ini tidak menilai ground truth malicious, tidak membaca isi train/test, dan tidak membuktikan record relevan yang terlewat dari raw sebelum pemisahan.",
               "7. Metadata timestamp menunjukkan waktu event, bukan selalu waktu packet capture. File dengan sensor/capture tercampur tanpa tag dapat membuat identitas flow ambigu.",
               "8. Jalur rule lama memakai daftar port tercatat dalam run_manifest.json. Ketidakcocokan bisa berarti konfigurasi historis berbeda.",
               "", "## Pencocokan artefak", ""]
    report += [f"- {r['app']} {r['field']} ({r['artifact']}): {r['status']}" for r in artifacts]
    (run / "REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")


def load_ports(path):
    if path is None:
        return PORTS
    parsed = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        key, value = line.split("=", 1)
        if key.strip() in PORTS:
            parsed[key.strip()] = {int(p.strip()) for p in value.split(",") if p.strip()}
    if set(parsed) != set(PORTS) or any(not ps or any(p < 0 or p > 65535 for p in ps) for ps in parsed.values()):
        raise ValueError("Port file must define nonempty http and tls port lists in 0..65535")
    return parsed


def reuse_completed(app, source, root, run, ports, progress):
    """Reuse completed runs only; legacy partial TLS indexes are never guessed/resumed."""
    wanted_ports = {a: sorted(ps) for a, ps in ports.items()}
    candidates = []
    for directory in root.iterdir():
        if not directory.is_dir() or directory == run:
            continue
        s = directory / app / "summary.json"
        if s.is_file():
            candidates.append(s)
    verified_digest = None
    for s in sorted(candidates, key=lambda p: p.stat().st_mtime_ns, reverse=True):
        try:
            summary = json.loads(s.read_text(encoding="utf-8"))
            if summary.get("status") != "completed" or summary.get("app") != app:
                continue
            if Path(summary["input"]).resolve() != source.resolve() or summary.get("input_size_bytes") != source.stat().st_size:
                continue
            historical = summary.get("ports")
            if historical is None:
                historical = json.loads((s.parent.parent / "run_manifest.json").read_text(encoding="utf-8"))["ports"]
            if historical != wanted_ports:
                continue
            index = s.parent / "index.sqlite"
            if not index.is_file():
                ref = json.loads((s.parent / "index_reference.json").read_text(encoding="utf-8"))
                index = Path(ref["index_path"])
            db = sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not {"records", "flows", "stats", "snapshots"}.issubset(tables):
                    continue
            finally:
                db.close()
            # A summary path/size alone cannot prove the raw file is unchanged.
            if verified_digest is None:
                initial = source.stat()
                h = hashlib.sha256()
                seen = 0
                with source.open("rb") as f:
                    while block := f.read(8 * 1024 * 1024):
                        h.update(block)
                        seen += len(block)
                        progress.scan(app.upper() + " verify SHA (reuse)", seen, initial.st_size, 0)
                final = source.stat()
                if (initial.st_size, initial.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
                    raise RuntimeError(f"Input changed while verifying reuse: {source}")
                verified_digest = h.hexdigest()
            if verified_digest != summary.get("input_sha256"):
                continue
            target = run / app
            target.mkdir()
            for file in s.parent.iterdir():
                if file.is_file() and file.suffix in {".json", ".csv"} and file.name != "index_reference.json":
                    shutil.copy2(file, target / file.name)
            write_json(target / "index_reference.json", {"index_path": str(index.resolve()),
                       "reused_summary": str(s.resolve()), "raw_sha256_verified": True,
                       "note": "Keep the original run directory; its index is used read-only."})
            return summary, index
        except (OSError, ValueError, KeyError, sqlite3.Error):
            continue
    return None


def main():
    # Resolve against this file, NOT VS Code's current working directory.
    root = Path(__file__).resolve().parent
    workspace = root.parent.parent
    inputs = {"http": workspace / "data/eve_json/eve_http.jsonl",
              "tls": workspace / "data/eve_json/eve_tls.jsonl"}
    for p in inputs.values():
        if not p.is_file():
            raise FileNotFoundError(
                f"Input not found: {p}\n"
                "Place audit_dataset.py in <workspace>/audits/dataset/ "
                "on the PC containing data/eve_json/eve_http.jsonl and eve_tls.jsonl.")
    if inputs["http"].resolve() == inputs["tls"].resolve():
        raise ValueError("HTTP and TLS inputs must be different files")
    port_file = workspace / "config/ports.txt"
    ports = load_ports(port_file if port_file.is_file() else None)
    name = datetime.now().strftime("audit-results-[%m-%d _ %H -%M]")
    run = root / name
    sequence = 1
    while True:
        try:
            run.mkdir()
            break
        except FileExistsError:
            sequence += 1
            run = root / f"{name}-{sequence:02d}"
    manifest = {"status": "running", "started_at": datetime.now().astimezone().isoformat(),
                "inputs": {a: str(p.resolve()) for a, p in inputs.items()},
                "workspace": str(workspace), "python": sys.version,
                "ports": {a: sorted(p) for a, p in ports.items()},
                "ports_source": str(port_file) if port_file.is_file() else "embedded documented defaults",
                "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "audit_version": 2,
                "execution": "HTTP then TLS; reuse matching completed results after SHA check; batched flow updates and deferred sorted record index",
                "storage": "Disk-backed SHA256 record index, flow aggregates and counter snapshots retained in index.sqlite. May require substantial free disk; no resume in this version."}
    write_json(run / "run_manifest.json", manifest)
    print(f"Output: {run}\nAudit: HTTP -> TLS -> overlap/report. All checks share each input scan.", flush=True)
    summaries, indexes = {}, {}
    try:
        with Progress() as progress:
            for a, p in inputs.items():
                progress.phase(a.upper() + " checking completed audits")
                reused = reuse_completed(a, p, root, run, ports, progress)
                if reused:
                    summaries[a], indexes[a] = reused
                else:
                    summaries[a] = scan(a, str(p), str(run / a), ports, progress)
                    indexes[a] = run / a / "index.sqlite"
            progress.phase("Comparing shared record hashes")
            finish(run, summaries, workspace, progress, indexes)
        manifest["status"] = "completed"
    except BaseException:
        manifest["status"] = "failed_or_interrupted"
        manifest["error"] = traceback.format_exc()
        raise
    finally:
        manifest["finished_at"] = datetime.now().astimezone().isoformat()
        write_json(run / "run_manifest.json", manifest)
    print(f"Completed. Read: {run / 'REPORT.md'}", flush=True)


if __name__ == "__main__":
    main()
