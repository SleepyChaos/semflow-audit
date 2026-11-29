import json
import tarfile

from scripts.benchmarks.realvuln_gold import freeze_gold


def test_release_gold_freeze_keeps_flask_14_vulnerabilities(tmp_path):
    archive = tmp_path / "realvuln.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        manifest = {
            "benchmark_version": "3.1.0",
            "ground_truth_version": "3.0.0",
            "repos": {
                "realvuln-damn-vulnerable-flask-application": {
                    "commit_sha": "commit",
                    "vulnerable_findings": 14,
                    "false_positive_traps": 5,
                },
                **{
                    project: {
                        "commit_sha": project,
                        "vulnerable_findings": 1,
                        "false_positive_traps": 1,
                    }
                    for project in (
                        "realvuln-intentionally-vulnerable-python-application",
                        "realvuln-insecure-web",
                        "realvuln-dsvw",
                        "realvuln-vfapi",
                    )
                },
            },
        }
        data = json.dumps(manifest).encode()
        info = tarfile.TarInfo("raw/discovery/realvuln/benchmark-manifest.json")
        info.size = len(data)
        tar.addfile(info, __import__("io").BytesIO(data))
        gold = b'{"findings": []}'
        info = tarfile.TarInfo(
            "raw/discovery/realvuln/ground-truth/realvuln-damn-vulnerable-flask-application/ground-truth.json"
        )
        info.size = len(gold)
        tar.addfile(info, __import__("io").BytesIO(gold))
    old = tmp_path / "old.json"
    old.write_text(
        json.dumps(
            {
                "projects": [
                    {
                        "id": "realvuln-damn-vulnerable-flask-application",
                        "paper_vulnerabilities": 15,
                        "paper_traps": 4,
                    }
                ]
            }
        )
    )
    receipt = freeze_gold(archive, tmp_path / "freeze.json", old_scores=old)
    flask = next(
        row
        for row in receipt["projects"]
        if row["project"].endswith("flask-application")
    )
    assert (flask["vulnerabilities"], flask["traps"]) == (14, 5)
    assert flask["count_discrepancy"] == {"vulnerabilities": True, "traps": True}


def test_release_gold_freeze_does_not_fill_missing_gold(tmp_path):
    archive = tmp_path / "realvuln.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        data = json.dumps(
            {
                "benchmark_version": "3.1.0",
                "ground_truth_version": "3.0.0",
                "repos": {
                    project: {
                        "commit_sha": project,
                        "vulnerable_findings": 1,
                        "false_positive_traps": 0,
                    }
                    for project in (
                        "realvuln-intentionally-vulnerable-python-application",
                        "realvuln-insecure-web",
                        "realvuln-dsvw",
                        "realvuln-vfapi",
                        "realvuln-damn-vulnerable-flask-application",
                    )
                },
            }
        ).encode()
        info = tarfile.TarInfo("raw/discovery/realvuln/benchmark-manifest.json")
        info.size = len(data)
        tar.addfile(info, __import__("io").BytesIO(data))
    receipt = freeze_gold(archive, tmp_path / "freeze.json")
    assert all(row["gold_sha256"] is None for row in receipt["projects"])
