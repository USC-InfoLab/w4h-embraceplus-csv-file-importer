"""Write the synthetic EmbracePlus raw Avro fixture (no real data).

Field names follow the Python example in Empatica's Data Access manual (Avro v6:
``rawData.<sensor>.timestampStart`` in µs, ``samplingFrequency`` in Hz, ``values`` /
``x,y,z``, ``systolicPeaks.peaksTimeNanos``, ``tags.tagsTimeMicros``). The
``enrollment`` field names are an assumption; the importer also falls back to the
participant folder. Run: python tests/make_avro_fixture.py
"""

import math
from pathlib import Path

from fastavro import parse_schema, writer

START_S = 1791417600  # 2026-10-08T00:00:00Z
SECONDS = 30


def _wave(n, hz, amp, base):
    return [base + amp * math.sin(2 * math.pi * i / hz) for i in range(n)]


def _signal(kind):
    return {"type": "record", "name": kind, "fields": [
        {"name": "timestampStart", "type": "long"},
        {"name": "samplingFrequency", "type": "float"},
        {"name": "values", "type": {"type": "array", "items": "float" if kind != "Steps" else "int"}},
    ]}


def _imu(kind):
    params = [{"name": n, "type": "int"} for n in ("physicalMin", "physicalMax", "digitalMin", "digitalMax")]
    return {"type": "record", "name": kind, "fields": [
        {"name": "timestampStart", "type": "long"},
        {"name": "samplingFrequency", "type": "float"},
        {"name": "imuParams", "type": {"type": "record", "name": f"{kind}Params", "fields": params}},
        {"name": "x", "type": {"type": "array", "items": "int"}},
        {"name": "y", "type": {"type": "array", "items": "int"}},
        {"name": "z", "type": {"type": "array", "items": "int"}},
    ]}


SCHEMA = parse_schema({
    "type": "record", "name": "AvroRecord", "fields": [
        {"name": "enrollment", "type": {"type": "record", "name": "Enrollment", "fields": [
            {"name": "organizationID", "type": "string"},
            {"name": "studyID", "type": "string"},
            {"name": "siteID", "type": "string"},
            {"name": "participantID", "type": "string"},
        ]}},
        {"name": "timezone", "type": "int"},
        {"name": "rawData", "type": {"type": "record", "name": "RawData", "fields": [
            {"name": "accelerometer", "type": _imu("Accelerometer")},
            {"name": "gyroscope", "type": _imu("Gyroscope")},
            {"name": "eda", "type": _signal("Eda")},
            {"name": "temperature", "type": _signal("Temperature")},
            {"name": "bvp", "type": _signal("Bvp")},
            {"name": "steps", "type": _signal("Steps")},
            {"name": "systolicPeaks", "type": {"type": "record", "name": "SystolicPeaks", "fields": [
                {"name": "peaksTimeNanos", "type": {"type": "array", "items": "long"}}]}},
            {"name": "tags", "type": {"type": "record", "name": "Tags", "fields": [
                {"name": "tagsTimeMicros", "type": {"type": "array", "items": "long"}}]}},
        ]}},
    ],
})


def record():
    us = START_S * 1_000_000
    imu = {"physicalMin": -16, "physicalMax": 16, "digitalMin": -32768, "digitalMax": 32767}
    acc_n = 64 * SECONDS
    return {
        "enrollment": {"organizationID": "demo", "studyID": "1", "siteID": "1", "participantID": "P001"},
        "timezone": 7200,
        "rawData": {
            "accelerometer": {"timestampStart": us, "samplingFrequency": 64.0, "imuParams": imu,
                              "x": [0] * acc_n, "y": [0] * acc_n, "z": [2048] * acc_n},
            "gyroscope": {"timestampStart": us, "samplingFrequency": 64.0, "imuParams": imu,
                          "x": [0] * acc_n, "y": [0] * acc_n, "z": [0] * acc_n},
            "eda": {"timestampStart": us, "samplingFrequency": 4.0, "values": _wave(4 * SECONDS, 4, 0.02, 0.12)},
            "temperature": {"timestampStart": us, "samplingFrequency": 1.0, "values": _wave(SECONDS, 1, 0.1, 33.4)},
            "bvp": {"timestampStart": us, "samplingFrequency": 64.0, "values": _wave(64 * SECONDS, 64, 40, 0)},
            "steps": {"timestampStart": us, "samplingFrequency": 0.2, "values": [0, 3, 5, 4, 0, 0]},
            "systolicPeaks": {"peaksTimeNanos": [START_S * 1_000_000_000 + i * 850_000_000 for i in range(1, 35)]},
            "tags": {"tagsTimeMicros": [us + 12_000_000]},
        },
    }


def main():
    out = Path(__file__).parent / "fixtures/participant_data/2026-10-08/P001-SN0001/raw_data/v6/1-1-P001_1791417600.avro"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as f:
        writer(f, SCHEMA, [record()], codec="deflate")
    print(out, out.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
