"""Durable, idempotent Scout window and evidence follow-up queues."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from scripts.benchmarks.realvuln_prepare import save

EVIDENCE_DIMENSIONS = (
    "source_code",
    "route_registration",
    "data_flow",
    "operation",
    "protection_condition",
    "security_property",
)


def _unit_status(unit_id: str, records: dict[str, dict]) -> tuple[str, str | None]:
    row = records.get(unit_id)
    if row is None:
        return "uninspected", None
    status = row.get("status")
    if status == "inspected":
        return "inspected", None
    reason = row.get("reason") or row.get("code") or "incomplete_window"
    return "deferred", reason


def build_window_queue(project_id: str, project: dict, result: dict) -> dict:
    """Build a queue from a frozen map and durable unit receipts.

    Existing inspected receipts stay inspected. A failed/incomplete receipt is
    deferred and an absent receipt is uninspected. No status is inferred from a
    candidate or from a model answer.
    """

    records = {row["unit_id"]: row for row in result.get("units", [])}
    windows = []
    for unit in project.get("units", []):
        status, reason = _unit_status(unit["id"], records)
        windows.append(
            {
                "window_id": unit["id"],
                "file": unit["file"],
                "start_line": unit["start_line"],
                "end_line": unit["end_line"],
                "role_hint": unit.get("role_hint", "source"),
                "status": status,
                "reason": reason,
                "inspection_tasks": [
                    task["id"] for task in unit.get("inspection_tasks", [])
                ],
            }
        )
    return {
        "schema_version": "realvuln-window-queue.v1",
        "project_id": project_id,
        "snapshot": project.get("snapshot"),
        "generated_at": datetime.now(UTC).isoformat(),
        "windows": windows,
        "counts": {
            status: sum(row["status"] == status for row in windows)
            for status in ("inspected", "deferred", "uninspected")
        },
        "meaning": "Queue state is execution progress. It does not establish that an inspected window is safe.",
    }


def evidence_tasks(project_id: str, candidates: list[dict]) -> dict:
    """Create targeted follow-up tasks while retaining unknown assessments."""

    tasks = []
    for candidate in candidates:
        if candidate.get("weakness") != "unknown" and candidate.get(
            "model_assessment"
        ) not in {
            None,
            "unknown",
            "pending",
        }:
            continue
        tasks.append(
            {
                "task_id": f"evidence:{candidate.get('id', 'unknown')}",
                "candidate_id": candidate.get("id"),
                "project_id": project_id,
                "status": "unknown",
                "location": candidate.get("location"),
                "missing_dimensions": list(EVIDENCE_DIMENSIONS),
                "reason": "Candidate remains unknown until each required evidence dimension is supplied or explicitly recorded as unavailable.",
            }
        )
    return {
        "schema_version": "realvuln-evidence-queue.v1",
        "project_id": project_id,
        "tasks": tasks,
        "counts": {"unknown": len(tasks), "completed": 0},
        "meaning": "Unknown remains unresolved and is not a safe or supported verdict.",
    }


def persist_queues(
    output: Path, project_id: str, project: dict, result: dict, candidates: list[dict]
) -> tuple[dict, dict]:
    root = output / project_id
    window = build_window_queue(project_id, project, result)
    previous_path = root / "window-queue.json"
    if previous_path.exists():
        previous = json.loads(previous_path.read_text())
        previous_status = {row["window_id"]: row for row in previous.get("windows", [])}
        for row in window["windows"]:
            old = previous_status.get(row["window_id"])
            if (
                old
                and old.get("status") == "inspected"
                and row["status"] != "inspected"
            ):
                row["status"] = "inspected"
                row["reason"] = old.get("reason")
        window["counts"] = {
            status: sum(row["status"] == status for row in window["windows"])
            for status in ("inspected", "deferred", "uninspected")
        }
    evidence = evidence_tasks(project_id, candidates)
    save(root / "window-queue.json", window)
    save(root / "evidence-queue.json", evidence)
    return window, evidence


def project_from_stage_result(stage_result: dict) -> dict:
    """Reconstruct queue metadata from a persisted stage when the map is remote."""

    coverage = stage_result.get("coverage", {})
    matrix = coverage.get("task_coverage", {}).get("matrix", [])
    units = [
        {
            "id": row["unit_id"],
            "file": row["file"],
            "start_line": row["start_line"],
            "end_line": row["end_line"],
            "role_hint": row.get("role_hint", "source"),
            "inspection_tasks": [
                {"id": task["task_id"]} for task in row.get("tasks", [])
            ],
        }
        for row in matrix
    ]
    if not units:
        for row in coverage.get("deferred_windows", []):
            units.append(
                {
                    "id": row["id"],
                    "file": row["file"],
                    "start_line": row["start_line"],
                    "end_line": row["end_line"],
                    "role_hint": row.get("role_hint", "source"),
                    "inspection_tasks": row.get("inspection_tasks", []),
                }
            )
    known = {row["unit_id"] for row in stage_result.get("units", [])}
    for row in stage_result.get("units", []):
        if row["unit_id"] in {unit["id"] for unit in units}:
            continue
        units.append(
            {
                "id": row["unit_id"],
                "file": row.get("file", ""),
                "start_line": row.get("start_line", 0),
                "end_line": row.get("end_line", 0),
                "role_hint": row.get("role_hint", "source"),
                "inspection_tasks": row.get("task_checks", []),
            }
        )
    return {
        "snapshot": coverage.get("snapshot_hash"),
        "units": units,
        "known_units": len(known),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--map", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--candidates", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    project = json.loads(args.map.read_text())
    result = json.loads(args.result.read_text())
    candidates = json.loads(args.candidates.read_text()) if args.candidates else []
    window, evidence = persist_queues(
        args.output, args.project, project, result, candidates
    )
    print(
        json.dumps(
            {"windows": window["counts"], "evidence": evidence["counts"]},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
