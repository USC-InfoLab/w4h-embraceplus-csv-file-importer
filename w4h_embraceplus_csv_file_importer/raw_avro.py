"""EmbracePlus raw Avro recordings → CSV files the planner already reads.

Empatica writes one Avro file for about every 30 minutes of wear, under
``participant_data/<date>/<participant>-<serial>/raw_data/<schema_version>/``
(Empatica Health Monitoring Platform Data Access, "Raw data - Avro schema").
Each record holds ``rawData`` with one block per sensor: ``timestampStart`` (µs,
UTC), ``samplingFrequency`` (Hz) and the samples; systolic peaks and tags are
lists of event times (ns and µs).

Only the slow streams are loaded: systolic peaks (heartbeat times, with the
inter-beat interval), tags (button presses), EDA, temperature and steps. The fast
signals (BVP, accelerometer, gyroscope) are counted, not loaded: at tens of Hz they
are millions of rows per participant-day. The counts are printed so people can see
what was left out.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

RAW_DIR = "_w4h_raw"
MAX_AVRO_BYTES = 200 * 1024 * 1024

# stream → (output column, description)
SLOW_STREAMS = {
    "eda": ("eda_usiemens", "Skin conductance (EDA), µS"),
    "temperature": ("temperature_celsius", "Skin temperature, °C"),
    "steps": ("steps", "Steps in each sampling interval"),
}
FAST_STREAMS = {
    "bvp": "pulse wave (BVP)",
    "accelerometer": "accelerometer",
    "gyroscope": "gyroscope",
}
OUTPUT_FILES = {
    "eda": "raw_eda.csv",
    "temperature": "raw_temperature.csv",
    "steps": "raw_steps.csv",
    "systolicPeaks": "raw_systolic_peaks.csv",
    "tags": "raw_tags.csv",
}
HEADERS = {
    "eda": ["participant_full_id", "timestamp_iso", "eda_usiemens"],
    "temperature": ["participant_full_id", "timestamp_iso", "temperature_celsius"],
    "steps": ["participant_full_id", "timestamp_iso", "steps"],
    "systolicPeaks": ["participant_full_id", "timestamp_iso", "ibi_ms"],
    "tags": ["participant_full_id", "timestamp_iso", "tag"],
}


def _iso_from_micros(us: float) -> str:
    return datetime.fromtimestamp(us / 1e6, tz=timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _participant_from_enrollment(record: dict) -> str | None:
    """Organization-study-site-participant, the same id as ``participant_full_id`` in the CSVs."""
    enrollment = record.get("enrollment")
    if not isinstance(enrollment, dict):
        return None
    lowered = {str(k).lower(): v for k, v in enrollment.items()}

    def pick(word: str):
        return next((v for k, v in lowered.items() if word in k and v not in (None, "")), None)

    parts = [pick("organization"), pick("study"), pick("site"), pick("participant")]
    if parts[-1] is None:
        return None
    return "-".join(str(p) for p in parts if p is not None)


def _participant_from_biomarkers(avro_path: Path) -> str | None:
    """Read ``participant_full_id`` from a per-minute CSV of the same participant folder."""
    for parent in avro_path.parents:
        if parent.name in ("raw_data",):
            continue
        for csv_path in sorted(parent.glob("digital_biomarkers/aggregated_per_minute/*.csv"))[:3]:
            try:
                with csv_path.open(newline="", encoding="utf-8-sig") as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        value = (row.get("participant_full_id") or "").strip()
                        if value:
                            return value
            except (OSError, csv.Error, UnicodeDecodeError):
                continue
        if parent.name == "participant_data":
            break
    return None


def _participant_from_name(avro_path: Path) -> str:
    """``STUDY-SITE-AB001_1610609653.avro`` → ``STUDY-SITE-AB001``."""
    return avro_path.stem.rsplit("_", 1)[0]


def find_avro_files(data_dir: Path) -> list[Path]:
    return sorted(p for p in Path(data_dir).rglob("*.avro") if p.is_file() and RAW_DIR not in p.parts)


def convert_avro_tree(data_dir: Path) -> dict:
    """Write the slow streams of every Avro file under data_dir to ``_w4h_raw/*.csv``.

    Returns counts: rows written per stream, samples skipped per fast stream, files read.
    Writes nothing when there are no Avro files.
    """
    files = find_avro_files(data_dir)
    summary = {"files": 0, "skipped_files": [], "rows": {}, "fast_samples": {}}
    if not files:
        return summary
    try:
        from fastavro import reader as avro_reader
    except ImportError as e:  # pragma: no cover - dependency is in pyproject
        raise RuntimeError("Reading raw Avro files needs the fastavro package (pip install fastavro).") from e

    out_dir = Path(data_dir) / RAW_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    handles = {}
    writers = {}
    try:
        for stream, name in OUTPUT_FILES.items():
            handles[stream] = (out_dir / name).open("w", newline="")
            writers[stream] = csv.writer(handles[stream])
            writers[stream].writerow(HEADERS[stream])
            summary["rows"][stream] = 0
        for path in files:
            if path.stat().st_size > MAX_AVRO_BYTES:
                summary["skipped_files"].append(f"{path.name} (over 200 MB)")
                continue
            try:
                with path.open("rb") as f:
                    records = list(avro_reader(f))
            except Exception as e:  # corrupt or not Avro
                summary["skipped_files"].append(f"{path.name} ({e.__class__.__name__})")
                continue
            summary["files"] += 1
            fallback = _participant_from_biomarkers(path) or _participant_from_name(path)
            for record in records:
                pid = _participant_from_enrollment(record) or fallback
                raw = record.get("rawData") or {}
                for stream in SLOW_STREAMS:
                    block = raw.get(stream) or {}
                    values = block.get("values") or []
                    hz = float(block.get("samplingFrequency") or 0)
                    start = block.get("timestampStart")
                    if not values or not hz or start is None:
                        continue
                    step = 1e6 / hz
                    for i, value in enumerate(values):
                        writers[stream].writerow([pid, _iso_from_micros(start + i * step), value])
                    summary["rows"][stream] += len(values)
                peaks = (raw.get("systolicPeaks") or {}).get("peaksTimeNanos") or []
                previous = None
                for ns in peaks:
                    ibi = "" if previous is None else round((ns - previous) / 1e6, 3)
                    writers["systolicPeaks"].writerow([pid, _iso_from_micros(ns / 1e3), ibi])
                    previous = ns
                summary["rows"]["systolicPeaks"] += len(peaks)
                for us in (raw.get("tags") or {}).get("tagsTimeMicros") or []:
                    writers["tags"].writerow([pid, _iso_from_micros(us), 1])
                    summary["rows"]["tags"] += 1
                for stream in FAST_STREAMS:
                    block = raw.get(stream) or {}
                    n = len(block.get("values") or block.get("x") or [])
                    if n:
                        summary["fast_samples"][stream] = summary["fast_samples"].get(stream, 0) + n
    finally:
        for handle in handles.values():
            handle.close()
    # Streams with no rows get no table.
    for stream, name in OUTPUT_FILES.items():
        if not summary["rows"].get(stream):
            (out_dir / name).unlink(missing_ok=True)
    print_summary(summary)
    return summary


def print_summary(summary: dict) -> None:
    if not summary["files"] and not summary["skipped_files"]:
        return
    loaded = ", ".join(f"{s} {n:,}" for s, n in summary["rows"].items() if n)
    print(f"raw Avro: read {summary['files']} file(s); rows to load: {loaded or 'none'}", flush=True)
    if summary["fast_samples"]:
        fast = ", ".join(f"{FAST_STREAMS[s]} {n:,}" for s, n in summary["fast_samples"].items())
        print(f"raw Avro: not loaded (too large for the database): {fast} samples", flush=True)
    for name in summary["skipped_files"]:
        print(f"raw Avro: skipped {name}", flush=True)
