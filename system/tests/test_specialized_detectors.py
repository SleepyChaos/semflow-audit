from pathlib import Path

from semflow_research.discovery.specialized_detectors import scan_source


def test_specialized_detectors_emit_observations_with_source_locations(tmp_path):
    (tmp_path / "app.py").write_text(
        "from flask import Flask, request\n"
        "app = Flask(__name__)\n"
        "PASSWORD = 'password123'\n"
        "@app.get('/reset')\n"
        "def reset():\n"
        "    return request.args.get('value')\n"
    )
    rows = scan_source(Path(tmp_path), "python")
    rules = {row["rule_id"] for row in rows}
    assert {"hardcoded-credential", "business-access-control"} <= rules
    assert all(row["status"] == "observation" and row["line"] > 0 for row in rows)
