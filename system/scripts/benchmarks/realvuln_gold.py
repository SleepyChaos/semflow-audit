"""Freeze a small RealVuln gold manifest without changing benchmark labels.

The benchmark archive is the source of truth for the release metadata.  This
module intentionally records missing per-project gold files instead of
silently borrowing labels from an older local checkout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
from pathlib import Path

from scripts.benchmarks.realvuln_prepare import save

PROJECTS = (
    "realvuln-intentionally-vulnerable-python-application",
    "realvuln-insecure-web",
    "realvuln-dsvw",
    "realvuln-vfapi",
    "realvuln-damn-vulnerable-flask-application",
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _member(tar: tarfile.TarFile, name: str) -> bytes | None:
    try:
        item = tar.getmember(name)
    except KeyError:
        return None
    stream = tar.extractfile(item)
    return stream.read() if stream else None


def freeze_gold(archive: Path, output: Path, *, old_scores: Path | None = None) -> dict:
    """Write a deterministic release receipt for the selected five projects."""

    archive = archive.resolve()
    output = output.resolve()
    archive_hash = _sha256(archive.read_bytes())
    old = (
        json.loads(old_scores.read_text()) if old_scores and old_scores.exists() else {}
    )
    old_by_project = {row["id"]: row for row in old.get("projects", [])}
    with tarfile.open(archive, "r:gz") as tar:
        manifest_bytes = _member(tar, "raw/discovery/realvuln/benchmark-manifest.json")
        if manifest_bytes is None:
            raise ValueError("RealVuln archive has no benchmark-manifest.json")
        manifest = json.loads(manifest_bytes)
        records = []
        for project in PROJECTS:
            target = manifest.get("repos", {}).get(project)
            if target is None:
                raise ValueError(
                    f"Selected project missing from release manifest: {project}"
                )
            gold_name = (
                f"raw/discovery/realvuln/ground-truth/{project}/ground-truth.json"
            )
            gold_bytes = _member(tar, gold_name)
            old_row = old_by_project.get(project, {})
            records.append(
                {
                    "project": project,
                    "commit": target["commit_sha"],
                    "vulnerabilities": target["vulnerable_findings"],
                    "traps": target["false_positive_traps"],
                    "gold_sha256": _sha256(gold_bytes) if gold_bytes else None,
                    "gold_source": "realvuln-3.1-archive"
                    if gold_bytes
                    else "release-manifest-only",
                    "old_result_vulnerabilities": old_row.get("paper_vulnerabilities"),
                    "old_result_traps": old_row.get("paper_traps"),
                    "old_result_gold_sha256": old_row.get("gold_sha256"),
                    "count_discrepancy": {
                        "vulnerabilities": old_row.get("paper_vulnerabilities")
                        != target["vulnerable_findings"],
                        "traps": old_row.get("paper_traps")
                        != target["false_positive_traps"],
                    },
                }
            )
    receipt = {
        "schema_version": "realvuln-gold-freeze.v1",
        "benchmark_version": manifest["benchmark_version"],
        "ground_truth_version": manifest["ground_truth_version"],
        "manifest_sha256": _sha256(manifest_bytes),
        "archive_sha256": archive_hash,
        "projects": records,
        "policy": "Use release counts and SHA when present. Missing project gold bytes remain unresolved and are never filled from historical results.",
    }
    save(output, receipt)
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--old-scores", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            freeze_gold(args.archive, args.output, old_scores=args.old_scores),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
