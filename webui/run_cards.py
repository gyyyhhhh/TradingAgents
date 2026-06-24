from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


SCHEMA_VERSION = "1.0"
METADATA_FILE = "report_metadata.json"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def list_artifacts(report_dir: Path, include_hash: bool = True) -> list[dict[str, Any]]:
    report_dir = Path(report_dir)
    artifacts: list[dict[str, Any]] = []
    if not report_dir.exists():
        return artifacts
    for path in sorted(p for p in report_dir.rglob("*") if p.is_file()):
        if path.name == METADATA_FILE:
            continue
        try:
            relative = path.relative_to(report_dir).as_posix()
        except ValueError:
            continue
        item = {
            "path": relative,
            "size_bytes": path.stat().st_size,
        }
        if include_hash:
            item["sha256"] = file_hash(path)
        artifacts.append(item)
    return artifacts


def write_report_metadata(report_dir: Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    metadata = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": utc_now(),
        "report_dir": str(report_dir),
        **dict(payload),
        "artifacts": list_artifacts(report_dir),
    }
    path = report_dir / METADATA_FILE
    path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    return metadata


def load_report_metadata(report_dir: Path) -> dict[str, Any] | None:
    path = Path(report_dir) / METADATA_FILE
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def infer_report_metadata(report_dir: Path) -> dict[str, Any]:
    report_dir = Path(report_dir)
    name = report_dir.name
    artifacts = list_artifacts(report_dir, include_hash=False)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.fromtimestamp(report_dir.stat().st_mtime, timezone.utc).isoformat().replace("+00:00", "Z"),
        "report_dir": str(report_dir),
        "kind": "recommendation" if name.startswith("recommendation_") else "single",
        "title": name,
        "artifacts": artifacts,
        "artifact_count": len(artifacts),
        "total_size_bytes": sum(int(item.get("size_bytes") or 0) for item in artifacts),
        "inferred": True,
    }


def summarize_metadata(metadata: Mapping[str, Any]) -> dict[str, Any]:
    artifacts = list(metadata.get("artifacts") or [])
    return {
        "kind": metadata.get("kind") or "single",
        "title": metadata.get("title") or "",
        "model": metadata.get("model") or "",
        "provider": metadata.get("provider") or "",
        "duration_seconds": metadata.get("duration_seconds"),
        "artifact_count": len(artifacts),
        "total_size_bytes": sum(int(item.get("size_bytes") or 0) for item in artifacts),
        "candidate_count": metadata.get("candidate_count"),
        "section_count": metadata.get("section_count"),
        "data_sources": metadata.get("data_sources") or [],
        "warnings_count": metadata.get("warnings_count") or 0,
        "inferred": bool(metadata.get("inferred")),
    }
