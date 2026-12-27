#!/usr/bin/env python3
"""
build_dataset.py

STEP 1 — Build dataset release dari output Phase 8.

Lokasi:
    src/scripts/build_dataset_release/build_dataset.py

DEFAULT TANPA ARGUMEN:
    python src/scripts/build_dataset_release/build_dataset.py

Secara default script akan:
- memproses HTTP dan TLS;
- mencari output Phase 8 secara otomatis;
- menggabungkan train.csv + test.csv;
- menghasilkan:
    dataset-release-unhas-2026/data/HTTP_dataset.csv.gz
    dataset-release-unhas-2026/data/TLS_dataset.csv.gz
- menghasilkan / memperbarui:
    dataset-release-unhas-2026/metadata/compression_report.json

Tidak melakukan:
- preprocessing ulang;
- feature selection;
- relabeling;
- perubahan nilai fitur;
- penambahan kolom split;
- penghapusan source train/test.

Argumen CLI tetap tersedia sebagai override, tetapi TIDAK WAJIB.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Optional

SCRIPT_VERSION = "1.1.0"

# ============================================================
# DEFAULT CONFIG — bisa diubah langsung di sini bila diperlukan
# ============================================================

DEFAULT_APP = "all"                  # "http", "tls", atau "all"
DEFAULT_GZIP_LEVEL = 6               # 1-9
DEFAULT_CHUNK_MIB = 16
DEFAULT_VERIFY = False
DEFAULT_SHA256 = False
DEFAULT_OVERWRITE = False
DEFAULT_RELEASE_DIRNAME = "dataset-release-unhas-2026"


def project_root_from_script() -> Path:
    # <project>/src/scripts/build_dataset_release/build_dataset.py
    return Path(__file__).resolve().parents[3]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def format_bytes(size: int) -> str:
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    value = float(size)

    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            return f"{value:,.2f} {unit}"
        value /= 1024.0

    return f"{size:,} B"


def format_elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def open_binary_input(path: Path) -> BinaryIO:
    if path.name.lower().endswith(".gz"):
        return gzip.open(path, "rb")
    return path.open("rb")


def find_split_file(phase8_dir: Path, stem: str) -> Path:
    for candidate in (
        phase8_dir / f"{stem}.csv",
        phase8_dir / f"{stem}.csv.gz",
    ):
        if candidate.is_file():
            return candidate

    raise FileNotFoundError(
        f"Tidak menemukan {stem}.csv atau {stem}.csv.gz di:\n{phase8_dir}"
    )


def has_phase8_pair(path: Path) -> bool:
    if not path.is_dir():
        return False

    train_exists = (
        (path / "train.csv").is_file()
        or (path / "train.csv.gz").is_file()
    )
    test_exists = (
        (path / "test.csv").is_file()
        or (path / "test.csv.gz").is_file()
    )

    return train_exists and test_exists


def phase8_candidates(project_root: Path, app: str) -> list[Path]:
    """
    Kandidat layout yang sesuai dengan struktur project yang pernah digunakan.
    Tidak recursive-scan seluruh project agar .venv / dataset besar tidak ikut dipindai.
    """
    return [
        project_root / "work_large" / "apps" / app / "outputs" / "phase8",
        project_root / "work_test" / "apps" / app / "outputs" / "phase8",
        project_root / "outputs_test" / app / "outputs" / "phase8",
        project_root / "outputs_test" / app / "phase8",
        project_root / app / "outputs" / "phase8",
    ]


def autodetect_phase8(project_root: Path, app: str) -> Path:
    checked = phase8_candidates(project_root, app)
    valid = [path for path in checked if has_phase8_pair(path)]

    if len(valid) == 1:
        return valid[0]

    if len(valid) > 1:
        print(
            f"[WARN] Ditemukan beberapa Phase 8 valid untuk {app.upper()}:",
            file=sys.stderr,
        )
        for path in valid:
            print(f"       - {path}", file=sys.stderr)

        # Fallback deterministic: gunakan kandidat dengan prioritas tertinggi.
        selected = valid[0]
        print(
            f"[WARN] Menggunakan prioritas pertama: {selected}",
            file=sys.stderr,
        )
        return selected

    checked_text = "\n".join(f"  - {p}" for p in checked)
    raise FileNotFoundError(
        f"Phase 8 {app.upper()} tidak ditemukan otomatis.\n"
        f"Lokasi yang diperiksa:\n{checked_text}"
    )


def normalized_header(header: bytes) -> bytes:
    return header.lstrip(b"\xef\xbb\xbf").rstrip(b"\r\n")


def parse_header_columns(header: bytes) -> list[str]:
    text = normalized_header(header).decode("utf-8-sig", errors="replace")
    return next(csv.reader([text]))


def copy_payload(
    source: BinaryIO,
    destination: BinaryIO,
    *,
    chunk_size: int,
    progress_callback,
) -> tuple[int, bytes]:
    copied = 0
    last_byte = b""

    while True:
        block = source.read(chunk_size)
        if not block:
            break

        destination.write(block)
        copied += len(block)
        last_byte = block[-1:]
        progress_callback(copied)

    return copied, last_byte


def verify_gzip(path: Path, chunk_size: int) -> int:
    total = 0

    with gzip.open(path, "rb") as f:
        while True:
            block = f.read(chunk_size)
            if not block:
                break
            total += len(block)

    return total


def sha256_file(path: Path, chunk_size: int) -> str:
    digest = hashlib.sha256()

    with path.open("rb") as f:
        while True:
            block = f.read(chunk_size)
            if not block:
                break
            digest.update(block)

    return digest.hexdigest()


def load_report(report_path: Path) -> dict:
    if not report_path.exists():
        return {
            "report_type": "dataset_release_build",
            "schema_version": 1,
            "script": {
                "name": "build_dataset.py",
                "version": SCRIPT_VERSION,
            },
            "applications": {},
        }

    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(
            f"Gagal membaca report existing:\n{report_path}\n{exc}"
        ) from exc

    if not isinstance(data, dict):
        raise RuntimeError(f"Format report tidak valid: {report_path}")

    data.setdefault("report_type", "dataset_release_build")
    data.setdefault("schema_version", 1)
    data["script"] = {
        "name": "build_dataset.py",
        "version": SCRIPT_VERSION,
    }
    data.setdefault("applications", {})
    return data


def save_report_atomic(report_path: Path, report: dict) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    temp = report_path.with_name(report_path.name + ".part")

    temp.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    os.replace(temp, report_path)


def build_application_dataset(
    *,
    app: str,
    phase8_dir: Path,
    release_root: Path,
    gzip_level: int,
    chunk_size: int,
    overwrite: bool,
    verify: bool,
    calculate_sha256: bool,
) -> dict:
    app = app.lower().strip()

    train_path = find_split_file(phase8_dir, "train")
    test_path = find_split_file(phase8_dir, "test")

    data_dir = release_root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    output_path = data_dir / f"{app.upper()}_dataset.csv.gz"
    temp_path = output_path.with_name(output_path.name + ".part")

    if output_path.exists() and not overwrite:
        raise FileExistsError(
            f"Output sudah ada:\n{output_path}\n"
            "Set DEFAULT_OVERWRITE=True atau gunakan --overwrite untuk mengganti."
        )

    if temp_path.exists():
        temp_path.unlink()

    train_size = train_path.stat().st_size
    test_size = test_path.stat().st_size
    source_size = train_size + test_size

    inputs_plain_csv = (
        train_path.name.lower().endswith(".csv")
        and test_path.name.lower().endswith(".csv")
    )

    print()
    print("=" * 80)
    print(f"BUILD {app.upper()} RELEASE DATASET")
    print("=" * 80)
    print(f"Phase 8      : {phase8_dir}")
    print(f"Train        : {train_path} ({format_bytes(train_size)})")
    print(f"Test         : {test_path} ({format_bytes(test_size)})")
    print(f"Output       : {output_path}")
    print(f"Gzip level   : {gzip_level}")
    print(f"Chunk        : {format_bytes(chunk_size)}")
    print(f"Verify       : {'YES' if verify else 'NO'}")
    print(f"SHA-256      : {'YES' if calculate_sha256 else 'NO'}")
    print("=" * 80)

    started_at = utc_now_iso()
    start_time = time.perf_counter()

    completed = 0
    last_print = 0.0
    payload_written = 0

    def progress(current_file_bytes: int) -> None:
        nonlocal last_print

        now = time.perf_counter()
        if now - last_print < 1.0:
            return

        last_print = now
        processed = completed + current_file_bytes
        elapsed = max(now - start_time, 1e-9)
        speed = processed / elapsed

        if inputs_plain_csv and source_size > 0:
            pct = min(100.0, processed / source_size * 100.0)
            msg = (
                f"\rProcessed: {format_bytes(processed)} / "
                f"{format_bytes(source_size)} "
                f"({pct:6.2f}%) | "
                f"{format_bytes(int(speed))}/s | "
                f"{format_elapsed(elapsed)}"
            )
        else:
            msg = (
                f"\rProcessed: {format_bytes(processed)} | "
                f"{format_bytes(int(speed))}/s | "
                f"{format_elapsed(elapsed)}"
            )

        print(msg, end="", flush=True)

    try:
        with temp_path.open("wb") as raw_out:
            with gzip.GzipFile(
                filename="",
                mode="wb",
                fileobj=raw_out,
                compresslevel=gzip_level,
                mtime=0,
            ) as gz_out:

                # TRAIN
                with open_binary_input(train_path) as train_file:
                    train_header = train_file.readline()
                    if not train_header:
                        raise RuntimeError(f"train file kosong: {train_path}")

                    columns = parse_header_columns(train_header)

                    gz_out.write(train_header)
                    payload_written += len(train_header)
                    completed += len(train_header)

                    copied, train_last = copy_payload(
                        train_file,
                        gz_out,
                        chunk_size=chunk_size,
                        progress_callback=progress,
                    )
                    payload_written += copied
                    completed += copied

                # Jaga agar record terakhir train tidak menempel dengan test.
                if train_last and train_last not in {b"\n", b"\r"}:
                    gz_out.write(b"\n")
                    payload_written += 1
                    completed += 1

                # TEST
                with open_binary_input(test_path) as test_file:
                    test_header = test_file.readline()
                    if not test_header:
                        raise RuntimeError(f"test file kosong: {test_path}")

                    if normalized_header(train_header) != normalized_header(test_header):
                        raise RuntimeError(
                            "Header train.csv dan test.csv berbeda. "
                            "Build dihentikan."
                        )

                    copied, _ = copy_payload(
                        test_file,
                        gz_out,
                        chunk_size=chunk_size,
                        progress_callback=progress,
                    )
                    payload_written += copied
                    completed += copied

        if output_path.exists():
            output_path.unlink()

        os.replace(temp_path, output_path)

    except BaseException:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
        print()
        raise

    elapsed = time.perf_counter() - start_time
    compressed_size = output_path.stat().st_size

    if source_size > 0:
        ratio = compressed_size / source_size
        saved_percent = (1.0 - ratio) * 100.0
    else:
        ratio = None
        saved_percent = None

    verified = False
    verified_uncompressed_bytes: Optional[int] = None
    verification_seconds: Optional[float] = None

    if verify:
        print("\nVerifying gzip...")
        verify_start = time.perf_counter()
        verified_uncompressed_bytes = verify_gzip(output_path, chunk_size)
        verification_seconds = time.perf_counter() - verify_start
        verified = True
        print("Verification: OK")

    output_sha256: Optional[str] = None

    if calculate_sha256:
        print("Calculating SHA-256...")
        output_sha256 = sha256_file(output_path, chunk_size)
        print(f"SHA-256: {output_sha256}")

    print("\r" + " " * 140 + "\r", end="")
    print(f"{app.upper()} DONE")
    print(f"Source size  : {format_bytes(source_size)}")
    print(f"Output size  : {format_bytes(compressed_size)}")

    if saved_percent is not None:
        print(f"Space saved  : {saved_percent:.2f}%")

    print(f"Elapsed      : {format_elapsed(elapsed)}")
    print(f"Output       : {output_path}")
    print("=" * 80)

    return {
        "application": app.upper(),
        "status": "success",
        "started_at_utc": started_at,
        "finished_at_utc": utc_now_iso(),
        "source": {
            "phase": 8,
            "phase8_directory": str(phase8_dir),
            "train_file": str(train_path),
            "test_file": str(test_path),
            "train_size_bytes": train_size,
            "test_size_bytes": test_size,
            "combined_source_size_bytes": source_size,
        },
        "output": {
            "file": str(output_path),
            "file_name": output_path.name,
            "format": "csv.gz",
            "size_bytes": compressed_size,
            "compression": "gzip",
            "compression_level": gzip_level,
        },
        "structure_validation": {
            "train_test_header_match": True,
            "header_written_once": True,
            "column_count": len(columns),
            "columns": columns,
            "split_column_added": False,
        },
        "processing": {
            "chunk_size_bytes": chunk_size,
            "elapsed_seconds": round(elapsed, 6),
            "average_input_speed_bytes_per_second": (
                round(payload_written / elapsed, 3)
                if elapsed > 0
                else None
            ),
            "uncompressed_payload_bytes_written_to_gzip": payload_written,
        },
        "compression_statistics": {
            "source_size_bytes": source_size,
            "compressed_size_bytes": compressed_size,
            "compressed_to_source_ratio": (
                round(ratio, 8) if ratio is not None else None
            ),
            "space_saved_percent": (
                round(saved_percent, 4)
                if saved_percent is not None
                else None
            ),
        },
        "verification": {
            "gzip_verified": verified,
            "verified_uncompressed_bytes": verified_uncompressed_bytes,
            "verification_seconds": (
                round(verification_seconds, 6)
                if verification_seconds is not None
                else None
            ),
        },
        "integrity": {
            "sha256": output_sha256,
        },
        "notes": [
            "Built from Phase 8 train.csv and test.csv.",
            "The test header is omitted so the release CSV contains one header only.",
            "No preprocessing, feature selection, relabeling, or split-column insertion is performed.",
            "Original train/test files are not deleted.",
        ],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build compressed HTTP/TLS dataset release dari Phase 8.",
    )

    parser.add_argument(
        "--app",
        choices=("http", "tls", "all"),
        default=DEFAULT_APP,
        help=f"Default: {DEFAULT_APP}.",
    )

    parser.add_argument(
        "--phase8-dir",
        type=Path,
        default=None,
        help="Optional explicit Phase 8 path untuk single-app run.",
    )

    parser.add_argument(
        "--release-root",
        type=Path,
        default=None,
        help="Optional override untuk root dataset release.",
    )

    parser.add_argument(
        "--level",
        type=int,
        choices=range(1, 10),
        default=DEFAULT_GZIP_LEVEL,
        metavar="1-9",
    )

    parser.add_argument(
        "--chunk-mib",
        type=int,
        default=DEFAULT_CHUNK_MIB,
    )

    parser.add_argument(
        "--verify",
        action="store_true",
        default=DEFAULT_VERIFY,
    )

    parser.add_argument(
        "--sha256",
        action="store_true",
        default=DEFAULT_SHA256,
    )

    parser.add_argument(
        "--overwrite",
        action="store_true",
        default=DEFAULT_OVERWRITE,
    )

    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if args.chunk_mib <= 0:
        print("ERROR: chunk size harus > 0.", file=sys.stderr)
        return 2

    if args.app == "all" and args.phase8_dir is not None:
        print(
            "ERROR: --phase8-dir hanya berlaku untuk HTTP atau TLS tunggal.",
            file=sys.stderr,
        )
        return 2

    project_root = project_root_from_script()

    release_root = (
        args.release_root.expanduser().resolve()
        if args.release_root is not None
        else project_root / DEFAULT_RELEASE_DIRNAME
    )

    metadata_dir = release_root / "metadata"
    metadata_dir.mkdir(parents=True, exist_ok=True)

    report_path = metadata_dir / "compression_report.json"

    print("=" * 80)
    print("STEP 1 — DATASET RELEASE BUILD")
    print("=" * 80)
    print(f"Project root : {project_root}")
    print(f"Release root : {release_root}")
    print(f"Application  : {args.app.upper()}")
    print("=" * 80)

    try:
        report = load_report(report_path)

        apps = ("http", "tls") if args.app == "all" else (args.app,)

        for app in apps:
            phase8_dir = (
                args.phase8_dir.expanduser().resolve()
                if args.phase8_dir is not None
                else autodetect_phase8(project_root, app)
            )

            result = build_application_dataset(
                app=app,
                phase8_dir=phase8_dir,
                release_root=release_root,
                gzip_level=args.level,
                chunk_size=args.chunk_mib * 1024 * 1024,
                overwrite=args.overwrite,
                verify=args.verify,
                calculate_sha256=args.sha256,
            )

            report["applications"][app] = result
            report["updated_at_utc"] = utc_now_iso()

            # Save setelah tiap aplikasi supaya hasil HTTP tetap tersimpan
            # apabila TLS gagal atau proses dihentikan.
            save_report_atomic(report_path, report)

        print()
        print("=" * 80)
        print("STEP 1 COMPLETE")
        print("=" * 80)
        print(f"Release root : {release_root}")
        print(f"Report       : {report_path}")

        return 0

    except KeyboardInterrupt:
        print("\nDibatalkan oleh pengguna.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
