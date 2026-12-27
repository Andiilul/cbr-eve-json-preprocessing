"""Profile app_proto, event_type and alerts in a full EVE JSONL file.

Python 3.10+, standard library only. Run this file directly in VS Code.
Set RAW_EVE to the original file. Results and resume checkpoint stay in one folder.
"""

from collections import Counter
from contextlib import contextmanager
import csv
from datetime import datetime
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import signal
from shutil import get_terminal_size
import time


RAW_EVE = Path("E:/eve.json")  # Adjust this one path to the 400 GB file on the PC.
WORKSPACE = Path(__file__).resolve().parents[3]
OUTPUT_DIR = WORKSPACE / "data" / "eve_core_profile"
CHECKPOINT_SECONDS = 30
CHECK_EVERY_LINES = 10000
VERSION = 1


def timestamp_now():
    return datetime.now().astimezone().isoformat()


def atomic_json(path, value):
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.flush()
        import os
        os.fsync(file.fileno())
    temporary.replace(path)


@contextmanager
def exclusive_run(path):
    """OS lock is released on process exit, including power loss/restarts."""
    import os
    file = path.open("a+b")
    file.seek(0, 2)
    if file.tell() == 0:
        file.write(b"0")
        file.flush()
    file.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        file.close()
        raise RuntimeError("Profiler pada folder hasil ini masih digunakan proses lain.") from error
    try:
        yield
    finally:
        file.close()


def file_identity(source):
    before = source.stat()
    with source.open("rb") as file:
        head = hashlib.sha256(file.read(1024 * 1024)).hexdigest()
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise RuntimeError("Input berubah saat diperiksa.")
    return {"path": str(source.resolve()), "size_bytes": after.st_size,
            "mtime_ns": after.st_mtime_ns, "first_mib_sha256": head}


def boundary_hash(source, offset):
    with source.open("rb") as file:
        start = max(0, offset - 65536)
        file.seek(start)
        return hashlib.sha256(file.read(offset - start)).hexdigest()


@lru_cache(maxsize=8192)
def encode_token(kind, value):
    return json.dumps([kind, value], ensure_ascii=False, separators=(",", ":"))


def token(record, field):
    if field not in record:
        kind, value = "missing", None
    else:
        value = record[field]
        if value is None:
            kind = "null"
        elif isinstance(value, str):
            kind = "empty" if value == "" else "string"
        else:
            kind, value = "invalid_" + type(value).__name__, None
    return encode_token(kind, value)


def new_state(identity):
    return {"version": VERSION, "status": "running", "input": identity,
            "started_at": timestamp_now(), "updated_at": timestamp_now(),
            "offset": 0, "counts": Counter(), "app_proto": Counter(),
            "event_type": Counter(), "pairs": Counter(), "malformed_examples": []}


def save_checkpoint(source, output, state):
    # Called only between complete records, so counters and byte offset agree.
    payload = dict(state)
    payload["updated_at"] = timestamp_now()
    payload["boundary_sha256"] = boundary_hash(source, state["offset"])
    payload["pairs"] = [[app, event, count] for (app, event), count in state["pairs"].items()]
    atomic_json(output / "checkpoint.json", payload)


def load_state(source, output):
    identity = file_identity(source)
    path = output / "checkpoint.json"
    if not path.is_file():
        return new_state(identity)
    state = json.loads(path.read_text(encoding="utf-8"))
    if state.get("version") != VERSION or state.get("input") != identity:
        raise RuntimeError("Checkpoint berbeda dari file/config saat ini. Pilih OUTPUT_DIR baru untuk input berbeda.")
    offset = state.get("offset")
    if not isinstance(offset, int) or not 0 <= offset <= identity["size_bytes"]:
        raise RuntimeError("Offset checkpoint tidak valid.")
    if state.get("boundary_sha256") != boundary_hash(source, offset):
        raise RuntimeError("Isi file dekat checkpoint berubah. Resume dibatalkan.")
    for field in ("counts", "app_proto", "event_type"):
        state[field] = Counter(state[field])
    state["pairs"] = Counter({(app, event): count for app, event, count in state["pairs"]})
    return state


def reject_constant(value):
    raise ValueError(f"Konstanta JSON tidak valid {value}")


JSON_DECODER = json.JSONDecoder(parse_constant=reject_constant)


def consume_line(raw, state):
    counts = state["counts"]
    counts["lines"] += 1
    if not raw.strip():
        counts["blank"] += 1
        return
    try:
        text = raw.decode("utf-8-sig" if counts["lines"] == 1 else "utf-8")
        record = JSON_DECODER.decode(text)
    except (ValueError, RecursionError) as error:
        counts["malformed"] += 1
        if len(state["malformed_examples"]) < 5:
            state["malformed_examples"].append({"line": counts["lines"], "error": str(error)})
        return
    if not isinstance(record, dict):
        counts["non_object_json"] += 1
        return
    counts["valid_objects"] += 1
    app, event = token(record, "app_proto"), token(record, "event_type")
    state["app_proto"][app] += 1
    state["event_type"][event] += 1
    state["pairs"][app, event] += 1
    is_alert = record.get("event_type") == "alert"
    has_object = isinstance(record.get("alert"), dict)
    counts["event_type_alert"] += int(is_alert)
    counts["alert_object"] += int(has_object)
    counts["both_event_and_object"] += int(is_alert and has_object)
    counts["either_event_or_object"] += int(is_alert or has_object)
    counts["alert_event_without_object"] += int(is_alert and not has_object)
    counts["alert_object_without_alert_event"] += int(has_object and not is_alert)
    counts["alert_object_empty"] += int(has_object and not record["alert"])


def scan(source, output, state, stop_requested=None):
    counts = state["counts"]
    started = last_checkpoint = last_display = time.monotonic()
    start_offset, start_lines = state["offset"], counts["lines"]
    initial = state["input"]
    width = max(1, get_terminal_size((110, 24)).columns - 2)
    print(f"Mulai dari baris {start_lines:,}; posisi {start_offset:,} byte", flush=True)
    try:
        with source.open("rb", buffering=8 * 1024 * 1024) as file:
            file.seek(start_offset)
            while raw := file.readline():
                consume_line(raw, state)
                state["offset"] += len(raw)
                if stop_requested is not None and stop_requested():
                    save_checkpoint(source, output, state)
                    return False
                if counts["lines"] % CHECK_EVERY_LINES:
                    continue
                now = time.monotonic()
                if now - last_display >= 0.5:
                    elapsed = max(now - started, 0.001)
                    speed = (state["offset"] - start_offset) / elapsed
                    fraction = state["offset"] / max(initial["size_bytes"], 1)
                    bar = "#" * int(fraction * 16) + "-" * (16 - int(fraction * 16))
                    eta = f"{(initial['size_bytes']-state['offset'])/speed/60:.1f}m" if speed else "?"
                    message = (f"Profile [{bar}] {fraction:6.2%} | {counts['lines']:,} lines | "
                               f"{(counts['lines']-start_lines)/elapsed:,.0f}/s | ETA {eta}")
                    print("\r" + message[:width].ljust(width), end="", flush=True)
                    last_display = now
                if now - last_checkpoint >= CHECKPOINT_SECONDS:
                    save_checkpoint(source, output, state)
                    last_checkpoint = now
        current = source.stat()
        if (current.st_size, current.st_mtime_ns) != (initial["size_bytes"], initial["mtime_ns"]):
            raise RuntimeError("Input berubah saat scan. Hasil belum dinyatakan selesai.")
        assert sum(counts[k] for k in ("blank", "malformed", "non_object_json", "valid_objects")) == counts["lines"]
        assert sum(state["app_proto"].values()) == counts["valid_objects"]
        assert sum(state["event_type"].values()) == counts["valid_objects"]
        assert sum(state["pairs"].values()) == counts["valid_objects"]
        state["status"] = "completed"
        save_checkpoint(source, output, state)
        return True
    finally:
        print("\r" + " " * width + "\r", end="", flush=True)


def distribution(counter, total):
    return [{"kind": json.loads(key)[0], "value": json.loads(key)[1], "count": count,
             "percent_of_valid_objects": round(100 * count / total, 6) if total else 0}
            for key, count in counter.most_common()]


def write_csv(path, headers, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(headers)
        writer.writerows(rows)


def export_results(output, state):
    valid = state["counts"]["valid_objects"]
    report = {"status": state["status"], "input": state["input"], "counts": dict(state["counts"]),
              "started_at": state["started_at"], "finished_at": timestamp_now(),
              "scope": "Full input; exact field values and case preserved. Counts refer to EVE records.",
              "app_proto": distribution(state["app_proto"], valid),
              "event_type": distribution(state["event_type"], valid),
              "alert_definition": 'event_type_alert counts exact event_type="alert". alert_object counts JSON objects under alert, including empty objects.',
              "malformed_examples": state["malformed_examples"]}
    atomic_json(output / "summary.json", report)
    for field in ("app_proto", "event_type"):
        write_csv(output / f"{field}_values.csv", ("kind", "value", "count", "percent_of_valid_objects"),
                  [(row["kind"], row["value"], row["count"], row["percent_of_valid_objects"])
                   for row in report[field]])
    write_csv(output / "app_proto_x_event_type.csv", ("app_kind", "app_proto", "event_kind", "event_type", "count"),
              [(*json.loads(app), *json.loads(event), count) for (app, event), count in state["pairs"].most_common()])
    lines = ["HASIL PROFILING RAW EVE", "", f"Status {state['status']}",
             f"Baris dibaca {state['counts']['lines']:,}", f"Record objek JSON valid {valid:,}",
             f"Event alert {state['counts']['event_type_alert']:,}",
             f"Record dengan objek alert {state['counts']['alert_object']:,}", ""]
    for field in ("app_proto", "event_type"):
        lines.append(f"Nilai teratas {field}")
        for row in report[field][:10]:
            value = row["value"] if row["kind"] == "string" else f"<{row['kind']}>"
            lines.append(f"  {value}: {row['count']:,} ({row['percent_of_valid_objects']:.3f}%)")
        for value in ("http", "http2", "http3", "tls", "quic"):
            key = json.dumps(["string", value], ensure_ascii=False, separators=(",", ":"))
            lines.append(f"  Exact {field}={value}: {state[field][key]:,}")
        lines.append("")
    lines += ["Interpretasi", "Nilai app_proto menunjukkan identifikasi aplikasi yang tercatat pada record.",
              "Nilai event_type menunjukkan jenis log. Keduanya diperiksa bersama pada CSV tabulasi silang.",
              "Field yang tidak tersedia tidak membuktikan protokol tersebut tidak pernah lewat di jaringan.",
              "Jumlah alert bukan jumlah serangan terverifikasi.",
              "Hasil ini menjadi dasar memilih aplikasi yang tersedia dan meninjau definisi dataset skripsi."]
    (output / "REPORT.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    if not RAW_EVE.is_file():
        raise FileNotFoundError(f"Sesuaikan RAW_EVE di awal script. File belum ditemukan di {RAW_EVE}")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Input {RAW_EVE}\nHasil {OUTPUT_DIR}", flush=True)
    with exclusive_run(OUTPUT_DIR / "run.lock"):
        state = load_state(RAW_EVE, OUTPUT_DIR)
        if state["status"] != "completed":
            save_checkpoint(RAW_EVE, OUTPUT_DIR, state)
            stopping = False

            def request_stop(signum, frame):
                nonlocal stopping
                stopping = True

            previous_handler = signal.signal(signal.SIGINT, request_stop)
            try:
                completed = scan(RAW_EVE, OUTPUT_DIR, state, lambda: stopping)
            except KeyboardInterrupt:
                print("Terhenti. Jalankan file yang sama untuk melanjutkan dari checkpoint terakhir.")
                return
            finally:
                signal.signal(signal.SIGINT, previous_handler)
            if not completed:
                print(f"Tersimpan sampai baris {state['counts']['lines']:,}. "
                      "Jalankan lagi untuk melanjutkan dari baris berikutnya.")
                return
        export_results(OUTPUT_DIR, state)
    print(f"Selesai. Buka {OUTPUT_DIR / 'REPORT.txt'}", flush=True)


if __name__ == "__main__":
    main()