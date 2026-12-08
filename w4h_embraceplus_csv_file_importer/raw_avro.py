"""EmbracePlus raw Avro recordings → CSV files the planner already reads.

Empatica writes one Avro file for about every 30 minutes of wear, under
``participant_data/<date>/<participant>-<serial>/raw_data/<schema_version>/``
(Empatica Health Monitoring Platform Data Access, "Raw data - Avro schema").
Each record holds ``rawData`` with one block per sensor: ``timestampStart`` (µs,
UTC), ``samplingFrequency`` (Hz) and the samples; systolic peaks and tags are
lists of event times (ns and µs).

The slow streams are always loaded: systolic peaks (heartbeat times, with the
inter-beat interval), tags (button presses), EDA, temperature and steps. The fast
signals (BVP, accelerometer, gyroscope) run at 64 Hz, millions of rows per
participant-day, so each loads only when the run asks for it (contribution.yaml
``options``; in-app Run sets ``W4H_OPTION_RAW_<SENSOR>=1``). Otherwise they are
counted, and the counts are printed so people can see what was left out.

Accelerometer and gyroscope samples are stored by the watch as integer counts. They
are loaded in g and °/s, converted with the block's ``imuParams``::

    physical = physicalMin + (count - digitalMin) * (physicalMax - physicalMin) / (digitalMax - digitalMin)

The parameters used are written to ``_w4h_raw/imu_params.json`` and quoted in the
table's description, so the conversion can be checked or undone.
"""

from __future__ import annotations

import csv
import json
import os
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
# Fast streams loaded at full resolution when chosen: stream → (file, value columns, unit).
FAST_OUTPUT = {
    "accelerometer": ("raw_accelerometer.csv", ["x_g", "y_g", "z_g"], "g"),
    "gyroscope": ("raw_gyroscope.csv", ["x_dps", "y_dps", "z_dps"], "°/s"),
    "bvp": ("raw_bvp.csv", ["bvp"], None),
}
IMU_PARAMS_FILE = "imu_params.json"
_TRUE = ("1", "true", "yes", "on")


def fast_streams_from_env(environ=None) -> set[str]:
    """Fast streams the run asked for: ``W4H_OPTION_RAW_ACCELEROMETER=1`` and so on."""
    env = os.environ if environ is None else environ
    return {s for s in FAST_OUTPUT if str(env.get(f"W4H_OPTION_RAW_{s.upper()}", "")).strip().lower() in _TRUE}


def imu_scale(params) -> tuple[float, float, float] | None:
    """(physicalMin, digitalMin, physical units per count), or None when the block has no usable imuParams."""
    if not isinstance(params, dict):
        return None
    try:
        p_min, p_max = float(params["physicalMin"]), float(params["physicalMax"])
        d_min, d_max = float(params["digitalMin"]), float(params["digitalMax"])
    except (KeyError, TypeError, ValueError):
        return None
    if d_max == d_min:
        return None
    return p_min, d_min, (p_max - p_min) / (d_max - d_min)


def to_physical(count, scale) -> float:
    p_min, d_min, per_count = scale
    return round(p_min + (float(count) - d_min) * per_count, 6)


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


def convert_avro_tree(data_dir: Path, fast: set[str] | None = None) -> dict:
    """Write the slow streams of every Avro file under data_dir to ``_w4h_raw/*.csv``,
    plus the fast streams in ``fast`` (default: the run's options, fast_streams_from_env).

    Returns counts: rows written per stream, samples not loaded per fast stream, files read,
    and the imuParams seen per motion sensor. Writes nothing when there are no Avro files.
    """
    fast = fast_streams_from_env() if fast is None else {s for s in fast if s in FAST_OUTPUT}
    files = find_avro_files(data_dir)
    summary = {"files": 0, "skipped_files": [], "rows": {}, "fast_samples": {}, "imu": {}, "unscaled": {}}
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
        for stream in sorted(fast):
            name, cols, _ = FAST_OUTPUT[stream]
            handles[stream] = (out_dir / name).open("w", newline="")
            writers[stream] = csv.writer(handles[stream])
            writers[stream].writerow(["participant_full_id", "timestamp_iso", *cols])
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
                    if stream in fast:
                        _write_fast(writers[stream], stream, block, pid, summary)
                        continue
                    n = len(block.get("values") or block.get("x") or [])
                    if n:
                        summary["fast_samples"][stream] = summary["fast_samples"].get(stream, 0) + n
    finally:
        for handle in handles.values():
            handle.close()
    # Streams with no rows get no table.
    names = {**OUTPUT_FILES, **{s: FAST_OUTPUT[s][0] for s in FAST_OUTPUT}}
    for stream, name in names.items():
        if not summary["rows"].get(stream):
            (out_dir / name).unlink(missing_ok=True)
    params_path = out_dir / IMU_PARAMS_FILE
    if summary["imu"]:
        params_path.write_text(json.dumps(summary["imu"], indent=2, sort_keys=True) + "\n")
    else:
        params_path.unlink(missing_ok=True)
    print_summary(summary)
    return summary


def _write_fast(writer, stream: str, block: dict, pid: str, summary: dict) -> None:
    hz = float(block.get("samplingFrequency") or 0)
    start = block.get("timestampStart")
    if not hz or start is None:
        return
    step = 1e6 / hz
    if stream == "bvp":
        values = block.get("values") or []
        for i, value in enumerate(values):
            writer.writerow([pid, _iso_from_micros(start + i * step), value])
        summary["rows"][stream] += len(values)
        return
    xs, ys, zs = (block.get(axis) or [] for axis in ("x", "y", "z"))
    n = min(len(xs), len(ys), len(zs))
    if not n:
        return
    scale = imu_scale(block.get("imuParams"))
    if scale is None:
        # No conversion parameters: the counts cannot be put in g or °/s, so they are not loaded.
        summary["unscaled"][stream] = summary["unscaled"].get(stream, 0) + n
        return
    params = {k: block["imuParams"][k] for k in ("physicalMin", "physicalMax", "digitalMin", "digitalMax")}
    seen = summary["imu"].setdefault(stream, [])
    if params not in seen:
        seen.append(params)
    for i in range(n):
        writer.writerow([
            pid, _iso_from_micros(start + i * step),
            to_physical(xs[i], scale), to_physical(ys[i], scale), to_physical(zs[i], scale),
        ])
    summary["rows"][stream] += n


def load_imu_params(data_dir: Path) -> dict:
    path = Path(data_dir) / RAW_DIR / IMU_PARAMS_FILE
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def describe_imu(stream: str, params_list: list[dict]) -> str:
    """Plain-words note for the table description: how counts became g or °/s."""
    unit = FAST_OUTPUT[stream][2]
    parts = [
        f"counts {p['digitalMin']}…{p['digitalMax']} → {p['physicalMin']}…{p['physicalMax']} {unit}"
        for p in params_list
    ]
    differs = " (differs between recordings)" if len(parts) > 1 else ""
    return f"Converted from the watch's raw counts with the file's imuParams: {'; '.join(parts)}{differs}."


def apply_imu_notes(manifest: dict, data_dir: Path) -> None:
    """Quote the imuParams used in the motion tables' descriptions, in place."""
    seen = load_imu_params(data_dir)
    for signal in manifest.get("signals", []):
        stream = (signal.get("slug") or "").removeprefix("raw_")
        if stream in ("accelerometer", "gyroscope") and seen.get(stream):
            note = describe_imu(stream, seen[stream])
            if note not in (signal.get("description") or ""):
                signal["description"] = f"{signal.get('description') or ''} {note}".strip()


def print_summary(summary: dict) -> None:
    if not summary["files"] and not summary["skipped_files"]:
        return
    loaded = ", ".join(f"{s} {n:,}" for s, n in summary["rows"].items() if n)
    print(f"raw Avro: read {summary['files']} file(s); rows to load: {loaded or 'none'}", flush=True)
    if summary["fast_samples"]:
        fast = ", ".join(f"{FAST_STREAMS[s]} {n:,}" for s, n in summary["fast_samples"].items())
        print(f"raw Avro: not loaded (not chosen for this import): {fast} samples", flush=True)
    for stream, n in summary.get("unscaled", {}).items():
        print(f"raw Avro: {FAST_STREAMS[stream]} {n:,} samples not loaded: the file has no imuParams to convert them", flush=True)
    for name in summary["skipped_files"]:
        print(f"raw Avro: skipped {name}", flush=True)
