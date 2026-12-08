# AGENTS.md — w4h-embraceplus-csv-file-importer

Importer module for **user-supplied Empatica EmbracePlus Cloud CSV files** (notebook + CLI + tests). Per-minute digital biomarkers from an Empatica Health Monitoring Platform dump (`participant_data/<date>/<participant>-<serial>/digital_biomarkers/aggregated_per_minute/`). **Not** Empatica E4 Connect (that is `w4h-data-recorder-csv-file-importer`). No bundled Cloud download. The notebook picks files with a chooser. In-app **Run** / `./run.sh` calls the CLI and loads the synthetic fixtures declared in `contribution.yaml`.

- API key via `W4H_API_KEY` in local `.env` only — never in git.
- Do not add direct Postgres / `to_sql` paths; use the W4H API (`POST /datasets/:id/import/csv-batch`).
- The module owns its mapping logic (`profile.py`, `mapping.py`, `reconcile.py`, `catalog.py`, `shapes.py`). Do not call any W4H API route except `csv-batch` and `GET /datasets` (notebook picker).
- Recurse Cloud trees; group same-biomarker files across days into one signal (`files:`). Do not flatten the dump in git.
- Official E4 Connect (unix t0 + Hz, no header) is out of scope here.
- Also loads Empatica **reports** (`reports/<type>/<weekly|daily>/*-report.csv`, one `report_<type>` table each; time axis per report in `shapes.REPORT_SHAPES`) and the **slow raw streams** from Avro (`raw_avro.py`: EDA, temperature, steps, systolic peaks with `ibi_ms`, tags → `_w4h_raw/raw_*.csv`, then the CSV path). **BVP, accelerometer and gyroscope** (64 Hz, millions of rows per participant-day) load only when the run chooses them: `contribution.yaml` `options:` → in-app Run sets `W4H_OPTION_RAW_ACCELEROMETER|GYROSCOPE|BVP=1` (w4h-docs ADR-022 §9, MVP D-38); otherwise they are counted and the counts printed. Motion is loaded in g and °/s via `imuParams` (never raw counts; blocks without `imuParams` are skipped and reported). The parameters go to `_w4h_raw/imu_params.json` and the table description (`raw_avro.apply_imu_notes`).
- `_w4h_raw/` is generated at plan time next to the data and is git-ignored. Avro field names follow the manual's Python example (v6); `enrollment` keys are a guess, so the participant falls back to the folder's per-minute CSVs, then the file name.
- Every `csv-batch` payload sends `table_prefix: "embrace"` (`config.TABLE_PREFIX`) — do not drop it.
- Progress: keep printing `@@PROGRESS@@ {json}` lines (contribution-runner.js parses them).
- Tests: `pytest tests/ -q -m "not integration"`. `contribution.yaml` is the test contract. `-m integration` tests need a running w4h-api.
