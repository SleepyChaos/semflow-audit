"""Explain false negatives without changing the score or the gold labels."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.benchmarks.realvuln_prepare import save


def _line(row: dict) -> int | None:
    location = row.get("location", row)
    return location.get("start_line", location.get("line"))


def _file(row: dict) -> str:
    if row.get("file"):
        return row["file"]
    return row.get("location", {}).get("file", "")


def _windows(coverage: dict) -> list[dict]:
    matrix = coverage.get("task_coverage", {}).get("matrix", [])
    if matrix:
        return matrix
    return coverage.get("deferred_windows", []) + coverage.get("windows", [])


def diagnose_card(
    card: dict, *, coverage: dict | None = None, candidates: list[dict] | None = None
) -> list[dict]:
    candidates = candidates or []
    windows = _windows(coverage or {})
    rows = []
    for detail in card.get("details", []):
        if detail.get("classification") != "FN":
            continue
        gold = detail.get("ground_truth", detail)
        file_name, line = _file(gold), _line(gold)
        nearby = []
        for candidate in candidates:
            candidate_file, candidate_line = _file(candidate), _line(candidate)
            if candidate_file != file_name or line is None or candidate_line is None:
                continue
            nearby.append((abs(candidate_line - line), candidate))
        nearby.sort(key=lambda row: row[0])
        inspected = any(
            row.get("file") == file_name
            and row.get("start_line", 0) <= (line or 0) <= row.get("end_line", 0)
            and row.get("status", "inspected") in {"inspected", "investigated"}
            for row in windows
        )
        distance = nearby[0][0] if nearby else None
        nearest = nearby[0][1] if nearby else None
        unresolved = (
            nearest
            and distance is not None
            and distance <= 10
            and nearest.get("model_assessment", nearest.get("weakness"))
            in {"unknown", "pending"}
        )
        rows.append(
            {
                "paper_label": gold.get("id"),
                "file": file_name,
                "cwe": gold.get("primary_cwe", gold.get("cwe", "unknown")),
                "location": {
                    "start_line": line,
                    "end_line": gold.get("location", {}).get("end_line", line),
                },
                "nearest_candidate": nearest.get("id") if nearest else None,
                "inspected_window": inspected,
                "uncovered": not inspected,
                "matcher_undercount": bool(inspected and nearest and not unresolved),
                "diagnosis": "unknown_candidate"
                if unresolved
                else "uncovered_window"
                if not inspected
                else "no_matching_candidate",
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--card", type=Path, required=True)
    parser.add_argument("--coverage", type=Path)
    parser.add_argument("--candidates", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    card = json.loads(args.card.read_text())
    coverage = json.loads(args.coverage.read_text()) if args.coverage else {}
    candidates = json.loads(args.candidates.read_text()) if args.candidates else []
    save(
        args.output,
        {"diagnostics": diagnose_card(card, coverage=coverage, candidates=candidates)},
    )


if __name__ == "__main__":
    main()
