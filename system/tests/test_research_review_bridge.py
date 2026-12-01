"""Platform review calls the same unified research graph with frozen real evidence."""

from uuid import UUID

import pytest
from app.main import app
from app.persistence.stage_models import Candidate, Evidence
from app.research_bridge.models import ResearchBinding
from app.research_bridge.requests import research_root
from app.runtime.scans import run_scan
from app.runtime.stages import run_stage
from app.services.stage_lifecycle import create_stage_run
from fastapi.testclient import TestClient
from semflow_research.public.discovery_results import read_result
from sqlmodel import Session, select

from tests.research_bridge_cases import CurrentScoutModel, upload


class ReviewModel:
    model = "explicit-review-substitute"

    def __init__(self):
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        self.contexts = []

    def generate(self, purpose, payload, schema):
        assert purpose == "review"
        self.contexts.append(payload)
        self.usage["calls"] += 1
        return schema.model_validate(
            {
                "action": "final",
                "summary": "Source read, caller trust is unresolved",
                "candidate_assessments": [
                    {
                        "candidate_id": row["candidate_id"],
                        "assessment": "insufficient",
                        "weakness": "CWE-95",
                        "reason": "Source proves evaluation but caller trust is unknown",
                        "evidence_ids": row["evidence_ids"],
                        "missing_premises": ["Caller trust is unknown"],
                    }
                    for row in payload["targets"]
                ],
                "new_findings": [],
                "anchor_assessments": [],
                "root_relations": [],
            }
        )


def test_new_review_runs_kernel_and_preserves_static_identity_and_human_gate(
    bridge_case, scanner
):
    db, owner, _, _ = bridge_case
    audit = upload(bridge_case)
    assert run_scan(str(audit.id)).status == "completed"
    with Session(db) as session:
        stage = create_stage_run(
            session,
            audit.id,
            owner,
            "review",
            {"max_steps": 1, "supplement_insufficient": False},
            prompt_version="4",
        )
    model = ReviewModel()
    final = run_stage(str(stage.id), kernel_model_factory=lambda: model)
    assert final.status == "completed", final.error
    assert model.usage["calls"] == 1
    with Session(db) as session:
        binding = session.exec(
            select(ResearchBinding).where(ResearchBinding.stage_id == stage.id)
        ).one()
        rows = session.exec(
            select(Candidate).where(Candidate.stage_id == stage.id)
        ).all()
        assert len(rows) == 1 and rows[0].model_assessment == "insufficient"
        assert rows[0].status == "pending" and rows[0].static_finding_id
        native = read_result(binding.execution_id, root=research_root())
        assert len(native.candidates) == 1
        assert native.assessments[0].conclusion == "insufficient"
        assert native.candidates[0].static_finding_ref
    run_stage(str(stage.id), kernel_model_factory=lambda: model)
    assert model.usage["calls"] == 1
    with TestClient(app) as client:
        result = client.get(f"/api/v1/audits/{audit.id}/candidates")
        assert result.status_code == 200, result.text
        assert result.json()[0]["model_assessment"] == "insufficient"
        assert result.json()[0]["status"] == "pending"


@pytest.mark.parametrize("dual", [False, True])
def test_source_review_reuses_across_uploads_and_keeps_uncertain_verdict(
    bridge_case, scanner, dual, monkeypatch
):
    from app.adapters.codeql.scanner import CodeQLScanner
    from app.application import archive_fallback
    from semflow_contracts.modelio.unified_review import UnifiedReviewResponse

    monkeypatch.setattr(archive_fallback, "engine", bridge_case[0])
    monkeypatch.setattr(archive_fallback, "remaining_seconds", lambda *_: 0)
    monkeypatch.setattr(CodeQLScanner, "version", lambda self: "scripted-codeql")

    class CurrentReviewModel(ReviewModel):
        def generate(self, purpose, payload, schema):
            body = (
                super()
                .generate(purpose, payload, UnifiedReviewResponse)
                .model_dump(mode="json")
            )
            for row in body["candidate_assessments"]:
                row.update(
                    reason="源码存在动态执行，但调用方输入的信任边界尚未核实。",
                    missing_premises=["调用方的信任边界尚未核实"],
                    security_property=next(
                        target["security_property"]
                        for target in payload["targets"]
                        if target["candidate_id"] == row["candidate_id"]
                    ),
                )
                row["premises"] = [
                    {
                        "premise": name,
                        "status": "missing",
                        "reason": "当前源码证据不足以建立此项必要前提。",
                        "evidence_ids": [],
                    }
                    for name in ("operation", "input_or_policy", "unsafe_protection")
                ]
            return schema.model_validate(body)

    db, owner, _, _ = bridge_case
    audit = upload(bridge_case, dual=dual)
    initial_scan = run_scan(str(audit.id), model=CurrentScoutModel() if dual else None)
    assert initial_scan.status == "completed", initial_scan.error
    with Session(db) as session:
        stage = create_stage_run(
            session,
            audit.id,
            owner,
            "review",
            {"max_steps": 1, "supplement_insufficient": False},
        )
        assert stage.prompt_version == "13"
    model = CurrentReviewModel()
    result = run_stage(str(stage.id), kernel_model_factory=lambda: model)
    assert result.status == "completed", result.error
    expected_calls = 2 if dual else 1
    assert model.usage["calls"] == expected_calls
    with Session(db) as session:
        row = session.exec(
            select(Candidate).where(
                Candidate.stage_id == stage.id, Candidate.origin == "static"
            )
        ).one()
        assert row.model_assessment == "insufficient" and row.status == "pending"
    with TestClient(app) as client:
        materials = client.get(f"/api/v1/stages/{stage.id}/materials")
        assert materials.status_code == 200, materials.text
        assert str(row.id) in {
            entry["candidate_id"] for entry in materials.json()["entries"]
        }
        assert (
            client.get(f"/api/v1/audits/{audit.id}/candidates").json()[0]["status"]
            == "pending"
        )
    another = upload(bridge_case, dual=dual, pin_archive_cache=True)
    assert (
        run_scan(str(another.id), model=CurrentScoutModel() if dual else None).status
        == "completed"
    )
    for steps in (1, 2):
        with Session(db) as session:
            repeated = create_stage_run(
                session,
                another.id,
                owner,
                "review",
                {"max_steps": steps, "supplement_insufficient": False},
            )
        repeat_model = CurrentReviewModel()
        assert archive_fallback.attempt_fallback(str(repeated.id), False) == (
            steps == 1
        )
        replayed = run_stage(
            str(repeated.id), kernel_model_factory=lambda model=repeat_model: model
        )
        assert replayed.status == "completed", replayed.error
        assert repeat_model.usage["calls"] == (0 if steps == 1 else expected_calls)
        if steps != 1:
            continue
        assert replayed.result["research_receipt"] == result.result["research_receipt"]
        with Session(db) as session:
            candidate = session.exec(
                select(Candidate).where(
                    Candidate.stage_id == repeated.id, Candidate.origin == "static"
                )
            ).one()
            assert candidate.id != row.id and candidate.audit_id == another.id
            assert (
                candidate.status == "pending"
                and candidate.model_assessment == "insufficient"
            )
            assert candidate.evidence_ids
            assert set(candidate.evidence_ids).isdisjoint(row.evidence_ids)
            assert all(
                evidence.audit_id == another.id
                for evidence in session.exec(
                    select(Evidence).where(Evidence.stage_id == repeated.id)
                )
            )
            if dual:
                scout = session.exec(
                    select(Candidate).where(
                        Candidate.stage_id == repeated.id, Candidate.origin == "ai"
                    )
                ).one()
                assert scout.related_target
                source_scout = session.get(Candidate, UUID(scout.related_target))
                assert (
                    source_scout.audit_id == another.id
                    and source_scout.stage_id != repeated.id
                )


def test_dual_discovery_and_platform_review_preserve_both_inputs_and_scout_provenance(
    bridge_case, scanner, monkeypatch
):
    from app.adapters.codeql.scanner import CodeQLScanner

    monkeypatch.setattr(CodeQLScanner, "version", lambda self: "scripted-codeql")
    db, owner, _, _ = bridge_case
    origin = upload(bridge_case, dual=True)
    scanned = run_scan(str(origin.id), model=CurrentScoutModel())
    assert scanned.status == "completed", scanned.error
    assert scanned.coverage["dual_engine"]["scout"]["status"] == "completed"
    audit = upload(bridge_case, dual=True)
    replay = run_scan(str(audit.id))
    assert replay.coverage["research_receipt"] == scanned.coverage["research_receipt"]
    assert scanner == ["database", "analyze"]
    with Session(db) as session:
        original = session.exec(
            select(Candidate).where(Candidate.audit_id == audit.id)
        ).one()
        original_id = original.id
        stage = create_stage_run(
            session,
            audit.id,
            owner,
            "review",
            {"max_steps": 1, "batch_size": 4, "supplement_insufficient": False},
            prompt_version="4",
        )
    model = ReviewModel()
    final = run_stage(str(stage.id), kernel_model_factory=lambda: model)
    assert final.status == "completed", final.error
    assert len(model.contexts[0]["targets"]) == 2
    source_target = next(
        target for target in model.contexts[0]["targets"] if target["origin"] == "scout"
    )
    assert "trust boundary" in source_target["hypothesis"]["missing_premises"][0]
    with Session(db) as session:
        rows = session.exec(
            select(Candidate).where(Candidate.stage_id == stage.id)
        ).all()
        assert len(rows) == 2
        scout = next(row for row in rows if row.origin == "ai")
        assert scout.related_target == str(original_id)
        assert all(
            row.model_assessment == "insufficient" and row.status == "pending"
            for row in rows
        )
