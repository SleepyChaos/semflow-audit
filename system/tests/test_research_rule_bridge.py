"""Real Web/worker/public rule graph with only external tool/model substitutes."""

from uuid import UUID

import pytest
from app.main import app
from app.persistence.knowledge_models import RuleVersion
from app.persistence.stage_models import StageRun
from app.runtime.stages import run_stage
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from tests.research_rule_cases import setup_rule


def test_python_credential_target_freezes_separate_anchor_prompt():
    from types import SimpleNamespace

    from app.research_bridge.rule_requests import _rule_prompt

    prompt = {"content": "base instruction", "version": "8"}
    credential = SimpleNamespace(weakness="CWE-798")
    identifier, version, content = _rule_prompt(
        prompt, language="python", candidates=[credential]
    )
    assert (identifier, version) == ("rule/python-credential-anchors", "2")
    assert content.startswith("base instruction")
    assert "pairedIdentifier" in content
    assert "same-scope" in content
    assert '"expected":[{"file":"config.py","line":1}]' in content
    assert _rule_prompt(prompt, language="javascript", candidates=[credential]) == (
        "rule",
        "8",
        "base instruction",
    )
    assert _rule_prompt(prompt, language="python", candidates=[]) == (
        "rule",
        "8",
        "base instruction",
    )


def test_static_draft_cache_reuses_only_compatible_corpus(
    bridge_case, scanner, monkeypatch
):
    from app.application import archive_fallback
    from app.persistence.knowledge_models import KnowledgeChunk

    from tests.research_repair_cases import create_confirmed_repair

    identifier, phases, _ = setup_rule(bridge_case, monkeypatch, draft_only=True)
    origin = run_stage(identifier)
    assert origin.status == "completed", origin.error
    first_phases = phases.copy()
    db = bridge_case[0]
    monkeypatch.setattr(archive_fallback, "engine", db)
    monkeypatch.setattr(archive_fallback, "remaining_seconds", lambda *_: 0)
    monkeypatch.setattr(
        "app.jobs.archive_cache.execute_archive_fallback.apply_async", lambda **_: None
    )
    for change in (False, True):
        next_repair = create_confirmed_repair(bridge_case, pin_archive_cache=True)
        with Session(db) as session:
            repair = session.get(StageRun, next_repair)
            audit_id = repair.audit_id
            inputs = {
                **origin.inputs,
                "candidate_id": repair.inputs["candidate_ids"][0],
            }
            if change:
                chunk = session.exec(select(KnowledgeChunk)).first()
                chunk.title += " revised"
                session.add(chunk)
                session.commit()
        with TestClient(app) as client:
            response = client.post(f"/api/v1/audits/{audit_id}/rule", json=inputs)
            assert response.status_code == 201, response.text
            assert (
                archive_fallback.attempt_fallback(response.json()["id"], False)
                != change
            )
            result = run_stage(response.json()["id"])
            assert result.status == "completed", result.error
            rule_id = result.result["rule_id"]
            rule = client.get(f"/api/v1/rules/{rule_id}").json()
            assert rule_id != origin.result["rule_id"]
            assert rule["status"] == "draft" and not rule["fixtures_approved"]
            assert client.post(f"/api/v1/rules/{rule_id}/publish").status_code == 409
            assert (
                result.result["research_receipt"] == origin.result["research_receipt"]
            ) != change
            assert phases == first_phases * (2 if change else 1)


def test_rule_retrieval_failure_remains_failed_without_legacy_fallback(
    bridge_case, scanner, monkeypatch
):
    stage_id, phases, _ = setup_rule(bridge_case, monkeypatch, missing_corpus=True)
    stage = run_stage(stage_id)
    assert stage.status == "failed", (stage.error, stage.result)
    assert phases == ["inspect_semantics"]
    with Session(bridge_case[0]) as session:
        assert (
            session.exec(
                select(RuleVersion).where(RuleVersion.stage_id == UUID(stage_id))
            ).first()
            is None
        )


def test_web_draft_only_finishes_after_automatic_development_checks(
    bridge_case, scanner, monkeypatch
):
    stage_id, phases, _ = setup_rule(bridge_case, monkeypatch, draft_only=True)
    stage = run_stage(stage_id)
    assert stage.status == "completed", (stage.error, stage.result)
    assert phases == [
        "inspect_semantics",
        "generate_rule",
        "fixture_validation",
        "project_replay",
    ]
    with TestClient(app) as client:
        rule = client.get(f"/api/v1/rules/{stage.result['rule_id']}").json()
        assert rule["status"] == "draft" and rule["fixtures_approved"] is False
        assert client.get(f"/api/v1/rules/{rule['id']}/query").status_code == 200
        assert client.post(f"/api/v1/rules/{rule['id']}/publish").status_code == 409


@pytest.mark.parametrize("with_holdout", [False, True])
def test_rule_web_generation_approval_replay_and_publication(
    bridge_case, scanner, monkeypatch, with_holdout
):
    stage_id, phases, published = setup_rule(
        bridge_case, monkeypatch, with_holdout=with_holdout
    )
    stage = run_stage(stage_id)
    assert stage.status == "awaiting_confirmation", (stage.error, stage.result)
    assert phases == [
        "inspect_semantics",
        "generate_rule",
        "fixture_validation",
        "project_replay",
    ]
    with TestClient(app) as client:
        rows = client.get("/api/v1/rules/").json()
        rule = next(row for row in rows if row["stage_id"] == stage_id)
        identifier = rule["id"]
        assert rule["status"] == "draft" and rule["fixtures_approved"] is False
        assert "from Call" in client.get(f"/api/v1/rules/{identifier}/query").text
        assert client.post(f"/api/v1/rules/{identifier}/publish").status_code == 409
        approved = client.post(
            f"/api/v1/rules/{identifier}/approve-fixtures",
            json={
                "reason": "Reviewed the exact query, dependencies and positive and negative samples"
            },
        )
        assert approved.status_code == 200, approved.text
        assert published[-1] == (stage_id, True)
    resumed = run_stage(stage_id, resume=True)
    assert resumed.status == "completed", (resumed.error, resumed.result)
    assert phases.count("generate_rule") == 1 and phases.count("project_replay") == 1
    with TestClient(app) as client:
        rule = client.get(f"/api/v1/rules/{identifier}").json()
        assert rule["fixtures_approved"] is True
        assert rule["validation"]["independent_holdout"]["status"] == (
            "passed" if with_holdout else "not_evaluated"
        )
        replay = rule["validation"]["project_replay"]
        assert replay["status"] == "candidate_match_needs_confirmation"
        assert client.post(f"/api/v1/rules/{identifier}/publish").status_code == 409
        confirmed = client.post(
            f"/api/v1/rules/{identifier}/confirm-project-match",
            json={
                "finding_id": replay["matched_ids"][0],
                "reason": "Reviewed the source to sink path and confirmed it is the exact target root cause",
            },
        )
        assert confirmed.status_code == 200, confirmed.text
        outcome = client.post(f"/api/v1/rules/{identifier}/publish")
        assert outcome.status_code == (200 if with_holdout else 409), outcome.text
    previous = list(phases)
    assert run_stage(stage_id, resume=True).status == "completed"
    assert phases == previous


def test_existing_project_match_route_is_the_platform_validation_acceptance_gate(
    bridge_case, scanner, monkeypatch
):
    """The existing Web operation exposes the completed research validation receipts."""
    stage_id, phases, _ = setup_rule(bridge_case, monkeypatch, with_holdout=True)
    stage = run_stage(stage_id)
    assert stage.status == "awaiting_confirmation"
    with TestClient(app) as client:
        rule = next(
            row
            for row in client.get("/api/v1/rules/").json()
            if row["stage_id"] == stage_id
        )
        approved = client.post(
            f"/api/v1/rules/{rule['id']}/approve-fixtures",
            json={"reason": "Reviewed the exact frozen validation inputs"},
        )
        assert approved.status_code == 200
    final = run_stage(stage_id, resume=True)
    assert final.status == "completed", final.error
    with TestClient(app) as client:
        projected = client.get(f"/api/v1/rules/{rule['id']}").json()
        validation = projected["validation"]
        assert validation["status"] == "passed"
        assert validation["independent_holdout"]["status"] == "passed"
        assert (
            validation["project_replay"]["status"]
            == "candidate_match_needs_confirmation"
        )
        confirmation = client.post(
            f"/api/v1/rules/{rule['id']}/confirm-project-match",
            json={
                "finding_id": validation["project_replay"]["matched_ids"][0],
                "reason": "Human reviewed the exact saved project replay match",
            },
        )
        assert confirmation.status_code == 200
        assert client.post(f"/api/v1/rules/{rule['id']}/publish").status_code == 200
    assert phases.count("generate_rule") == 1
