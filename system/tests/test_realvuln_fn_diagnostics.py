from scripts.benchmarks.realvuln_fn_diagnostics import diagnose_card


def test_fn_diagnostic_distinguishes_uncovered_and_unknown():
    card = {
        "details": [
            {
                "classification": "FN",
                "ground_truth": {
                    "id": "g1",
                    "file": "app.py",
                    "location": {"start_line": 10},
                    "primary_cwe": "CWE-79",
                },
            },
            {
                "classification": "FN",
                "ground_truth": {
                    "id": "g2",
                    "file": "app.py",
                    "location": {"start_line": 30},
                    "primary_cwe": "CWE-89",
                },
            },
        ]
    }
    rows = diagnose_card(
        card,
        coverage={
            "windows": [
                {
                    "file": "app.py",
                    "start_line": 1,
                    "end_line": 20,
                    "status": "inspected",
                }
            ]
        },
        candidates=[
            {
                "id": "candidate",
                "location": {"file": "app.py", "line": 10},
                "model_assessment": "unknown",
            }
        ],
    )
    assert rows[0]["inspected_window"] and rows[0]["diagnosis"] == "unknown_candidate"
    assert rows[1]["uncovered"] and rows[1]["diagnosis"] == "uncovered_window"
