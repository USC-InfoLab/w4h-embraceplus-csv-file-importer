"""Empatica reports (CSV) and the slow raw streams from Avro load next to the per-minute data."""

import shutil
from pathlib import Path

from w4h_embraceplus_csv_file_importer.csv_import import import_signal
from w4h_embraceplus_csv_file_importer.mapping import plan_directory
from w4h_embraceplus_csv_file_importer.reconcile import reconcile_manifest

FIXTURES = Path(__file__).parent / "fixtures"


class FakeClient:
    def __init__(self):
        self.imports = []

    def import_csv_batch(self, dataset_id, payload):
        self.imports.append((dataset_id, payload))
        return {"inserted": len(payload["rows"]), "skipped": 0, "physical_schema": "ds", "physical_table": "t"}


def _plan(tmp_path):
    dest = tmp_path / "dump"
    shutil.copytree(FIXTURES, dest, ignore=shutil.ignore_patterns("_w4h_raw"))
    return dest, plan_directory(dest)


def _sig(manifest, slug):
    return next(s for s in manifest["signals"] if s["slug"] == slug)


def test_reports_use_their_day_or_event_time(tmp_path):
    _, manifest = _plan(tmp_path)
    assert reconcile_manifest(manifest)["errors"] == []
    wear = _sig(manifest, "report_wearing_detection")
    assert wear["matched_shape"] == "embrace_report_wearing_detection"
    assert wear["geomts_mapping"]["subject"] == "participant_full_id"
    assert wear["geomts_mapping"]["time"] == {"column": "date_utc"}
    assert [v["name"] for v in wear["geomts_mapping"]["values"]] == [
        "device_worn_correctly_min", "device_not_worn_correctly_min", "device_not_recording_min",
    ]
    seizure = _sig(manifest, "report_seizure")
    assert seizure["geomts_mapping"]["time"] == {"column": "seizure_time_iso"}
    assert seizure["geomts_mapping"]["values"] == []  # the Unix copy of the time is not a value
    walk = _sig(manifest, "report_6mwt")
    assert walk["geomts_mapping"]["time"]["column"].endswith("6mwt_start_time_iso")
    assert _sig(manifest, "report_sleep")["geomts_mapping"]["time"] == {"column": "date"}


def test_slow_raw_streams_from_avro(tmp_path, capsys):
    dest, manifest = _plan(tmp_path)
    out = capsys.readouterr().out
    assert "raw Avro: read 1 file(s)" in out
    assert "not loaded (not chosen for this import): pulse wave (BVP) 1,920, accelerometer 1,920, gyroscope 1,920" in out
    peaks = _sig(manifest, "raw_systolic_peaks")
    assert peaks["matched_shape"] == "embrace_raw_systolic_peaks"
    assert peaks["geomts_mapping"]["time"] == {"column": "timestamp_iso", "zone": "UTC"}
    client = FakeClient()
    import_signal(client, "ds", peaks, dest, mode="replace")
    rows = [r for _, p in client.imports for r in p["rows"]]
    assert len(rows) == 34
    assert rows[0]["participant_full_id"] == "demo-1-1-P001"
    assert rows[0]["ibi_ms"] == "" and float(rows[1]["ibi_ms"]) == 850.0
    client = FakeClient()
    import_signal(client, "ds", _sig(manifest, "raw_eda"), dest, mode="replace")
    eda = [r for _, p in client.imports for r in p["rows"]]
    assert len(eda) == 120
    assert eda[0]["timestamp_iso"] == "2026-10-08T00:00:00.000000Z"
    assert eda[1]["timestamp_iso"] == "2026-10-08T00:00:00.250000Z"
    for slug, n in (("raw_temperature", 30), ("raw_steps", 6), ("raw_tags", 1)):
        client = FakeClient()
        import_signal(client, "ds", _sig(manifest, slug), dest, mode="replace")
        assert sum(len(p["rows"]) for _, p in client.imports) == n, slug


def test_fast_streams_load_in_physical_units_when_chosen(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("W4H_OPTION_RAW_ACCELEROMETER", "1")
    monkeypatch.setenv("W4H_OPTION_RAW_GYROSCOPE", "true")
    monkeypatch.setenv("W4H_OPTION_RAW_BVP", "1")
    dest, manifest = _plan(tmp_path)
    out = capsys.readouterr().out
    assert "accelerometer 1,920" in out and "not loaded" not in out
    assert reconcile_manifest(manifest)["errors"] == []

    acc = _sig(manifest, "raw_accelerometer")
    assert acc["matched_shape"] == "embrace_raw_accelerometer"
    assert [(v["name"], v.get("unit")) for v in acc["geomts_mapping"]["values"]] == [
        ("x_g", "g"), ("y_g", "g"), ("z_g", "g"),
    ]
    assert "imuParams: counts -32768…32767 → -16…16 g" in acc["description"]
    client = FakeClient()
    import_signal(client, "ds", acc, dest, mode="replace")
    rows = [r for _, p in client.imports for r in p["rows"]]
    assert len(rows) == 1920
    # 2048 counts on a ±16 g range is 1 g (gravity on a watch lying flat).
    assert abs(float(rows[0]["z_g"]) - 1.0) < 1e-3
    assert rows[1]["timestamp_iso"] == "2026-10-08T00:00:00.015625Z"

    gyro = _sig(manifest, "raw_gyroscope")
    assert [v.get("unit") for v in gyro["geomts_mapping"]["values"]] == ["°/s"] * 3
    assert "°/s" in gyro["description"]
    bvp = _sig(manifest, "raw_bvp")
    client = FakeClient()
    import_signal(client, "ds", bvp, dest, mode="replace")
    assert sum(len(p["rows"]) for _, p in client.imports) == 1920


def test_fast_streams_need_imu_params(tmp_path):
    from w4h_embraceplus_csv_file_importer.raw_avro import _write_fast, imu_scale

    assert imu_scale(None) is None
    assert imu_scale({"physicalMin": -16, "physicalMax": 16, "digitalMin": 5, "digitalMax": 5}) is None
    summary = {"rows": {"accelerometer": 0}, "imu": {}, "unscaled": {}}
    block = {"timestampStart": 0, "samplingFrequency": 64.0, "x": [1], "y": [1], "z": [1]}
    _write_fast(None, "accelerometer", block, "p", summary)
    assert summary["unscaled"] == {"accelerometer": 1} and summary["rows"]["accelerometer"] == 0


def test_fast_streams_off_by_default(monkeypatch):
    from w4h_embraceplus_csv_file_importer.raw_avro import fast_streams_from_env

    assert fast_streams_from_env({}) == set()
    assert fast_streams_from_env({"W4H_OPTION_RAW_BVP": "1", "W4H_OPTION_RAW_GYROSCOPE": "0"}) == {"bvp"}
