from scripts.benchmarks.realvuln_five_report import corrected_scores


def test_corrected_flask_denominator_changes_only_fn_and_tn():
    scores = {
        "projects": [
            {
                "id": "realvuln-damn-vulnerable-flask-application",
                "paper_vulnerabilities": 15,
                "paper_traps": 4,
                "arms": {"raw_union": {"tp": 5, "fp": 16, "fn": 10, "tn": 4}},
            }
        ]
    }
    freeze = {
        "projects": [
            {
                "project": "realvuln-damn-vulnerable-flask-application",
                "vulnerabilities": 14,
                "traps": 5,
                "gold_source": "archive",
                "gold_sha256": "sha",
                "commit": "commit",
            }
        ]
    }
    result = corrected_scores(scores, freeze)
    card = result["projects"][0]["arms"]["raw_union"]
    assert card["fn"] == 9 and card["tn"] == 5
    assert result["aggregate_corrected"]["raw_union"]["fn"] == 9
