# W4H EmbracePlus CSV File Importer

Notebook + CLI to import **Empatica EmbracePlus Cloud per-minute biomarker CSVs** into W4H. Point it at an Empatica Health Monitoring Platform dump (the S3 tree with `v2 / <org> / <study> / <site> / participant_data / …`). It is **not** the Empatica **E4** importer (`w4h-data-recorder-csv-file-importer`).

**Publisher:** usc-infolab · **Kinds:** notebook, CLI · **Language:** Python

`plan` → review `manifest.yaml` → `import` / `sync` via `POST /datasets/:id/import/csv-batch`. Every payload sends `table_prefix: "embrace"`.

## Name

Repo: **`w4h-embraceplus-csv-file-importer`**. CLI: `w4h-embraceplus-csv-file-import`. Use this name so Contributions does not look like E4.

## What this is (vs E4)

| | This importer | E4 recorder |
|--|---------------|-------------|
| Device | **EmbracePlus** | Empatica **E4** |
| Source | Empatica Cloud / S3 dump | E4 Connect ZIP or headered research CSVs |
| Files | Headered `*_eda.csv`, `*_pulse-rate.csv`, … under `aggregated_per_minute` | Headerless `ACC.csv` (unix t0 + Hz) |
| Raw recordings | Avro (`raw_data/`): heartbeat times, EDA, temperature, steps and tags load; pulse wave, accelerometer and gyroscope load only if chosen | E4 Connect channel CSVs |

How people get these files: Empatica shares S3 access keys; you sync `v2/<org>/<study>/<site>/`. That layout is the standard Cloud hierarchy, not a rearranged export.

## Files it reads

```
participant_data/
  2026-10-08/
    P001-3YK9K1J2P4/
      digital_biomarkers/
        aggregated_per_minute/
          1-1-P001_2026-10-08_eda.csv
          1-1-P001_2026-10-08_pulse-rate.csv
          …
```

`--data-dir` can be the site folder, `participant_data`, or a single `aggregated_per_minute` folder. Same biomarker across **days and participants** becomes **one** table (e.g. every `*_eda.csv` → `embrace_eda`). Rows are keyed by `participant_full_id` + `timestamp_iso`. Sampling interval is 1 minute.

**Reports** (`reports/<type>/<weekly|daily>/…-report.csv`) load too, one table per report: `report_wearing_detection` (minutes worn per day), `report_sleep`, `report_actigraphy`, `report_health_metrics`, `report_gait_features`, `report_extended_actigraphy`, `report_seizure`, `report_autonomic_arousal`, `report_6mwt`. Daily reports use their date as the time axis; event reports use the event time.

**Raw Avro** (`<participant>/raw_data/v6/*.avro`, one file per ~30 minutes of wear) is optional in the app (a checkbox, with the upload size; one load is at most 1 GB). From each file the importer writes the slow streams to `_w4h_raw/raw_*.csv` next to the data and loads them: `raw_eda`, `raw_temperature`, `raw_steps`, `raw_systolic_peaks` (beat time plus `ibi_ms`, the interval to the previous beat in the same file) and `raw_tags`. The pulse wave, accelerometer and gyroscope run at 64 Hz (about 115,000 rows per sensor per file), so each is a choice, off by default:

| Choice (`contribution.yaml` `options:`) | Environment variable | Table | Values |
|---|---|---|---|
| Accelerometer at full resolution | `W4H_OPTION_RAW_ACCELEROMETER=1` | `raw_accelerometer` | `x_g`, `y_g`, `z_g` in g |
| Gyroscope at full resolution | `W4H_OPTION_RAW_GYROSCOPE=1` | `raw_gyroscope` | `x_dps`, `y_dps`, `z_dps` in °/s |
| Pulse wave (BVP) at full resolution | `W4H_OPTION_RAW_BVP=1` | `raw_bvp` | `bvp`, sensor units |

The app's import dialog shows these choices once the raw Avro files are included; on the command line set the variables yourself. Without them, the importer prints how many samples it left out.

The watch stores motion as integer counts. The importer converts them with the file's `imuParams`: `physical = physicalMin + (count − digitalMin) × (physicalMax − physicalMin) / (digitalMax − digitalMin)`. It writes the parameters it used to `_w4h_raw/imu_params.json` and quotes them in the table description. A block without `imuParams` is not loaded, and the run log says so. Need a different rate or a resampled table? Resample after loading, or adapt this importer and declare your own `options:`.

`metadata/` (settings changes, demographics) is not loaded.

## Several subjects / new days / reimport

One `--data-dir` at the site (or `participant_data`) is enough. You do not run once per subject folder.

The importer does not watch the disk. After Empatica adds a date folder, **re-run `plan`** so `manifest.yaml` lists the new files, then `import`.

| Command | New minutes | Same minute again | Files you deleted from disk |
|---------|-------------|-------------------|-----------------------------|
| `import --mode append` (default) | Inserted | Skipped | Rows **stay** in the dataset |
| `import --mode replace` | Loaded after truncate | Table rebuilt from the current dump | **Removed** |

Use `append` for a growing dump. Use `replace` when the database should match the folder exactly.

Do not commit real Cloud downloads. `tests/fixtures/` is a tiny synthetic tree with the same headers.

## Who should do what

| Role | What to do |
|------|-----------|
| **Admin** | Ingest your Cloud CSVs into **your team's** catalog. CLI for cron. |
| **User** | Analyse loaded datasets. You cannot add datasets. |
| **Super admin** | Catalog this repo after it is on a git remote. |

## How it works

1. **Files** — In **Select importer…**, drop the Cloud zips (one for the site, or one per participant) or choose the unzipped `participant_data` folder. Every day and participant in that drop loads into the one dataset. The importer opens the zips and keeps the per-minute CSVs, the reports and (if ticked) the raw Avro files. **Load example** uses the tiny fixtures in [`contribution.yaml`](contribution.yaml), not your export.
2. **Plan** — profiles locally, GeoMTS mapping, six checks, writes `manifest.yaml` when you pass `--data-dir`.
3. **Import** — 500-row chunks to `csv-batch` with `table_prefix: "embrace"`. `@@PROGRESS@@` lines for the in-app bar.

## Prerequisites

- Running **w4h-api** and a personal API key
- A dataset you can ingest into
- Python 3.10+

## Credentials

```bash
cp .env.example .env
# Edit .env — W4H_API_KEY only
```

## Install

```bash
pip install -e ".[dev,notebook]"
```

## Notebook

Open [`notebook/import_embraceplus_csv_file.ipynb`](notebook/import_embraceplus_csv_file.ipynb): **pick dataset → pick files → review mapping → import**. Prefer `--data-dir` on the unzipped Cloud tree so day folders stay intact.

## CLI

```bash
w4h-embraceplus-csv-file-import plan --data-dir /path/to/site-or-participant_data
export W4H_API_KEY=w4h_sk_...
w4h-embraceplus-csv-file-import import --dataset-id my-embrace --data-dir /path/to/site-or-participant_data --mode append
```

## One-command run (`run.sh`)

```bash
./run.sh plan
./run.sh import
```

## Tests

```bash
pytest tests/ -q -m "not integration"
```
