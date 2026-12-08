"""Load contribution.yaml and resolve automated / live sample files."""

import os
from pathlib import Path

import yaml

_PKG_ROOT = Path(__file__).resolve().parent.parent


def load_contribution(root: Path | None = None) -> dict:
    path = (root or _PKG_ROOT) / "contribution.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"contribution.yaml not found at {path}")
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("contribution.yaml must be a mapping")
    return doc


def import_batch_fields(import_from: str = "files") -> dict:
    """Identity on every csv-batch: importer slug, version, fixtures vs files."""
    kind = import_from if import_from in ("fixtures", "sample", "files") else "files"
    try:
        doc = load_contribution()
    except FileNotFoundError:
        doc = {}
    slug = os.environ.get("W4H_CONTRIBUTION_SLUG") or doc.get("slug")
    version = os.environ.get("W4H_CONTRIBUTION_VERSION") or doc.get("version")
    fields = {"import_from": kind}
    if slug:
        fields["contribution"] = str(slug)
    if version:
        fields["contribution_version"] = str(version)
    return fields


def _fixture_paths(spec: dict, root: Path) -> list[Path]:
    folder = (root / spec.get("path", "tests/fixtures")).resolve()
    named = spec.get("files")
    if named:
        paths = []
        for rel in named:
            p = Path(rel)
            candidate = p if p.is_absolute() else (folder / p)
            if not candidate.is_file():
                candidate = root / rel
            paths.append(candidate.resolve())
    else:
        # _w4h_raw holds CSVs converted from Avro at plan time, not sample files.
        paths = sorted(p for p in folder.rglob("*.csv") if "_w4h_raw" not in p.parts)
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        raise FileNotFoundError("Fixture CSVs not found:\n  " + "\n  ".join(missing))
    if not paths:
        raise FileNotFoundError(f"No CSV fixtures under {folder}")
    return paths


def automated_sample_paths(root: Path | None = None) -> list[Path]:
    pkg = root or _PKG_ROOT
    spec = (load_contribution(pkg).get("tests") or {}).get("automated") or {}
    sample = spec.get("sample") or {"kind": "fixtures", "path": "tests/fixtures"}
    if sample.get("kind") != "fixtures":
        raise ValueError("tests.automated.sample.kind must be 'fixtures'")
    return _fixture_paths(sample, pkg)


def live_sample_paths(root: Path | None = None) -> tuple[str, list[Path], Path]:
    """Files plus the fixtures root (Cloud trees are nested)."""
    pkg = root or _PKG_ROOT
    spec = ((load_contribution(pkg).get("tests") or {}).get("live") or {}).get("sample") or {}
    kind = spec.get("kind")
    if kind != "fixtures":
        raise ValueError("tests.live.sample.kind must be 'fixtures'")
    folder = (pkg / spec.get("path", "tests/fixtures")).resolve()
    return "fixtures", _fixture_paths(spec, pkg), folder
