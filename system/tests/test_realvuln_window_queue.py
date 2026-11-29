from scripts.benchmarks.realvuln_window_queue import (
    EVIDENCE_DIMENSIONS,
    build_window_queue,
    evidence_tasks,
)


def _project():
    return {
        "snapshot": "snapshot",
        "units": [
            {
                "id": "done",
                "file": "app.py",
                "start_line": 1,
                "end_line": 5,
                "role_hint": "entrypoint",
                "inspection_tasks": [{"id": "authentication"}],
            },
            {
                "id": "retry",
                "file": "app.py",
                "start_line": 6,
                "end_line": 10,
                "role_hint": "business",
                "inspection_tasks": [{"id": "data_flow"}],
            },
            {
                "id": "new",
                "file": "app.py",
                "start_line": 11,
                "end_line": 15,
                "role_hint": "source",
                "inspection_tasks": [],
            },
        ],
    }


def test_window_queue_preserves_inspected_and_distinguishes_gaps():
    queue = build_window_queue(
        "project",
        _project(),
        {
            "units": [
                {"unit_id": "done", "status": "inspected"},
                {
                    "unit_id": "retry",
                    "status": "incomplete",
                    "code": "budget_exhausted",
                },
            ]
        },
    )
    assert queue["counts"] == {"inspected": 1, "deferred": 1, "uninspected": 1}
    assert {row["status"] for row in queue["windows"]} == {
        "inspected",
        "deferred",
        "uninspected",
    }
    assert (
        next(row for row in queue["windows"] if row["window_id"] == "done")["status"]
        == "inspected"
    )


def test_unknown_evidence_queue_keeps_all_required_dimensions():
    queue = evidence_tasks(
        "project",
        [
            {
                "id": "candidate",
                "weakness": "unknown",
                "location": {"file": "app.py", "line": 1},
            }
        ],
    )
    assert queue["counts"] == {"unknown": 1, "completed": 0}
    assert queue["tasks"][0]["missing_dimensions"] == list(EVIDENCE_DIMENSIONS)
