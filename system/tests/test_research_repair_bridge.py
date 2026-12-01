"""Native repair bridge freezes human confirmed platform targets into typed inputs."""

from uuid import UUID, uuid4

import pytest
from app.persistence.audit_models import AuditRun
from app.persistence.stage_models import StageRun
from app.research_bridge.models import ResearchBinding
from app.research_bridge.repair_requests import freeze_repair
from sqlmodel import Session, select

from tests.research_repair_cases import create_confirmed_repair


@pytest.mark.parametrize("changed_decision", [False, True])
def test_native_repair_cache_across_uploads(
    bridge_case, scanner, repair_model, syntax, monkeypatch, changed_decision
):
    from app.adapters.codeql.scanner import CodeQLScanner
    from app.application import archive_fallback
    from app.persistence.stage_models import Decision, RepairRecord
    from app.research_bridge.comparison_projection import _repair_aliases
    from app.research_bridge.repair_integrity import verify_if_bound
    from app.research_bridge.requests import research_root
    from app.runtime.stages import run_stage

    monkeypatch.setattr(CodeQLScanner, "version", lambda self: "scripted-codeql")
    first = run_stage(str(create_confirmed_repair(bridge_case)))
    assert first.status == "completed", first.error
    next_id = create_confirmed_repair(bridge_case, pin_archive_cache=True)
    db = bridge_case[0]
    with Session(db) as session:
        current = session.get(StageRun, next_id)
        if changed_decision:
            candidate_id = UUID(current.inputs["candidate_ids"][0])
            decision = session.exec(
                select(Decision).where(Decision.candidate_id == candidate_id)
            ).one()
            decision.reason = "The reviewer provided different remediation requirements"
            session.add(decision)
            session.commit()
    monkeypatch.setattr(archive_fallback, "engine", db)
    monkeypatch.setattr(archive_fallback, "remaining_seconds", lambda *_: 0)
    assert archive_fallback.attempt_fallback(str(next_id), False) != changed_decision
    second = run_stage(str(next_id))
    assert second.status == "completed", second.error
    assert scanner == ["database", "analyze"]
    assert len(syntax) == (2 if changed_decision else 1)
    assert len(repair_model) == (6 if changed_decision else 3)
    assert second.id != first.id and second.audit_id != first.audit_id
    assert (
        second.result["research_receipt"] == first.result["research_receipt"]
    ) != changed_decision
    with Session(db) as session:
        record = session.get(RepairRecord, UUID(second.result["repair_id"]))
        audit = session.get(AuditRun, second.audit_id)
        assert record.candidate_ids == second.inputs["candidate_ids"]
        assert record.status == "checks_passed" and record.accepted_by is None
        assert verify_if_bound(record, audit)
        if not changed_decision:
            aliases = _repair_aliases(
                session, record, session.get(StageRun, second.id), root=research_root()
            )
            assert list(aliases.values()) == second.inputs["candidate_ids"]
    assert run_stage(str(next_id)).result == second.result


def test_native_repair_bridge_preserves_human_decision_and_scope(bridge_case, scanner):
    from app.core.audit_config import audit_settings
    from semflow_research.public.runtime import ToolSettings

    identifier = create_confirmed_repair(bridge_case)
    with Session(bridge_case[0]) as session:
        stage = session.get(StageRun, identifier)
        binding = session.exec(
            select(ResearchBinding).where(ResearchBinding.stage_id == identifier)
        ).one()
        spec = freeze_repair(
            binding, stage, session.get(AuditRun, stage.audit_id), session
        )
        session.add(binding)
        session.commit()  # Exercise real JSON serialization, not an in-memory dict.
        session.refresh(binding)
        assert spec.module == "repair" and spec.operation == "generate"
        assert spec.inputs.patch_scope.writable_paths == ("app.py",)
        assert spec.inputs.targets.decisions.artifact.kind == "decision_bundle"
        assert (
            spec.inputs.targets.candidates.artifact.owner_execution_id
            != binding.execution_id
        )
        assert spec.policy.decision_policy == "human_only"
        assert "AI_API_KEY" not in binding.resources
        assert isinstance(binding.resources["ARTIFACT_ROOT"], str)
        assert (
            ToolSettings.model_validate(binding.resources).model_dump(mode="json")
            == binding.resources
        )
        semantic = stage.model_config_snapshot["semantic_policy"]
        assert spec.inputs.method_policy.max_candidates == semantic["repair_attempts"]
        assert (
            spec.inputs.method_policy.model_call_limit == semantic["repair_call_limit"]
        )
        assert (
            spec.inputs.method_policy.inspection_limits.initial_source_steps
            == semantic["initial_source_tool_limit"]
        )
        assert (
            spec.model.output_tokens == stage.model_config_snapshot["budgets"]["repair"]
        )
        assert spec.policy.mode == audit_settings.AI_AUDIT_EXECUTION_MODE


def test_real_native_bridge_runs_graph_projects_and_serves_old_api(
    bridge_case, scanner, repair_model, syntax
):
    from app.main import app
    from app.persistence.stage_models import RepairRecord
    from app.runtime.stages import run_stage
    from fastapi.testclient import TestClient

    identifier = create_confirmed_repair(bridge_case)
    stage = run_stage(str(identifier))
    assert stage.status == "completed", (stage.error, stage.result)
    assert repair_model == [
        "inspect_semantics",
        "propose_patch",
        "assess_patch_contract",
    ]
    assert syntax == ["value = int(input())\n"]
    with Session(bridge_case[0]) as session:
        record = session.exec(
            select(RepairRecord).where(RepairRecord.stage_id == identifier)
        ).one()
        record_id = record.id
        assert record.status == "checks_passed"
    with TestClient(app) as client:
        response = client.get(f"/api/v1/repairs/{record_id}/diff")
        assert response.status_code == 200, response.text
        assert "+value = int(input())" in response.text


def test_new_bound_repair_worker_does_not_fall_back_to_legacy_provider(
    bridge_case, monkeypatch
):
    from app.jobs.stages import execute_stage
    from app.persistence.stage_models import StageRun
    from app.persistence.stage_repository import StageRepository
    from app.research_bridge import repair_runtime

    db, _owner, audit_id, _ = bridge_case
    with Session(db) as session:
        stage = StageRun(
            audit_id=audit_id,
            kind="repair",
            status="queued",
            phase="queued",
            inputs={"engine": "native", "candidate_ids": [str(uuid4())]},
        )
        session.add(stage)
        session.commit()
        session.refresh(stage)
        stage_id = stage.id
        session.add(ResearchBinding(stage_id=stage.id))
        session.commit()
    monkeypatch.setattr(
        "app.jobs.stages.CompatibleModel",
        lambda: (_ for _ in ()).throw(AssertionError("legacy provider")),
    )

    def worker(identifier, *, model):
        assert model is None
        StageRepository().update(
            identifier, status="completed", phase="repair_result_ready"
        )

    monkeypatch.setattr(repair_runtime, "execute_bound", worker)
    execute_stage.run(str(stage_id))
    assert StageRepository().get(str(stage_id)).phase == "repair_result_ready"
