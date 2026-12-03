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
    assert "not loaded (too large for the database): pulse wave (BVP) 1,920, accelerometer 1,920, gyroscope 1,920" in out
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
