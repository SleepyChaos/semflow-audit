"""Web scan dispatch and downloadable SARIF use the independent discovery kernel."""

from uuid import UUID, uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from app.adapters.codeql.scanner import CodeQLScanner
from app.contracts.scouting import ScoutRequest
from app.core.audit_config import audit_settings
from app.main import app
from app.models import User
from app.persistence.audit_models import AuditRun
from app.persistence.stage_models import Candidate, Evidence, StageRun
from app.research_bridge.models import ResearchAuditBinding, ResearchBinding
from app.research_bridge.requests import research_root
from app.runtime.scans import run_scan
from app.runtime.stages import run_stage
from app.services.scout_continuation import continuation_inputs
from app.services.stage_lifecycle import create_stage_run
from app.services.uploads import create_run
from fastapi.testclient import TestClient
from semflow_research.public.runs import inspect
from sqlmodel import Session, select

from tests.research_bridge_cases import CurrentScoutModel, upload


def test_new_scan_uses_public_kernel_and_keeps_old_sarif_api(bridge_case, scanner):
    db, _, _, _ = bridge_case
    audit = upload(bridge_case)
    result = run_scan(str(audit.id))
    assert result.status == "completed", result.error
    assert scanner == ["database", "analyze"]
    with Session(db) as session:
        binding = session.exec(
            select(ResearchAuditBinding).where(
                ResearchAuditBinding.audit_id == audit.id
            )
        ).one()
        receipt = inspect(binding.execution_id, root=research_root())
        assert receipt.execution_status == "completed"
        assert receipt.result.baseline is not None
        assert binding.execution_id != audit.id
        assert result.findings[0]["locations"][0]["file"] == "app.py"
        assert (
            result.coverage["research_receipt"]["legacy_source_digest"]
            == result.snapshot_hash
        )
    run_scan(str(audit.id))
    assert scanner == ["database", "analyze"]
    with TestClient(app) as client:
        sarif = client.get(f"/api/v1/audits/{audit.id}/sarif")
        assert sarif.status_code == 200
        assert sarif.json()["runs"][0]["results"][0]["ruleId"] == "py/code-injection"


def test_optional_model_failure_keeps_real_static_findings_and_failed_scout(
    bridge_case, scanner, monkeypatch
):
    db, _, _, _ = bridge_case
    monkeypatch.setattr(audit_settings, "AI_BASE_URL", "")
    audit = upload(bridge_case, dual=True)
    result = run_scan(str(audit.id))
    assert result.status == "completed", result.error
    assert scanner == ["database", "analyze"]
    assert len(result.findings) == 1
    assert result.coverage["dual_engine"]["status"] == "partial"
    assert result.coverage["dual_engine"]["scout"]["status"] == "failed"
    with Session(db) as session:
        binding = session.exec(
            select(ResearchAuditBinding).where(
                ResearchAuditBinding.audit_id == audit.id
            )
        ).one()
        scout = session.get(StageRun, binding.scout_stage_id)
        assert scout.status == "failed" and scout.error
        child = session.exec(
            select(ResearchBinding).where(ResearchBinding.stage_id == scout.id)
        ).one()
        assert child.manifest is not None


def test_bad_sarif_remains_failed_and_is_not_a_successful_empty_scan(
    bridge_case, scanner, monkeypatch
):
    monkeypatch.setattr(
        "semflow_research.adapters.codeql.scanner.CodeQLScanner.analyze",
        lambda self, database, output, log, plan: output.write_text("{broken"),
    )
    audit = upload(bridge_case)
    result = run_scan(str(audit.id))
    assert result.status == "failed" and result.error
    assert result.findings == []
    db, _, _, _ = bridge_case
    with Session(db) as session:
        binding = session.exec(
            select(ResearchAuditBinding).where(
                ResearchAuditBinding.audit_id == audit.id
            )
        ).one()
        receipt = inspect(binding.execution_id, root=research_root())
        assert receipt.failure.code == "parse_failed"
        assert receipt.result is None


def test_repacked_source_reuses_static_receipt_across_audits(
    bridge_case, scanner, monkeypatch
):
    monkeypatch.setattr(CodeQLScanner, "version", lambda self: "scripted-codeql")
    db, owner, _, source = bridge_case
    files = {
        "app.py": (source / "app.py").read_text(),
        "docs/readme.txt": "Example source",
        "docs-note.txt": "An adjacent filename",
    }

    def imported(name, compression, items):
        archive = source.parent / name
        with ZipFile(archive, "w", compression=compression) as stream:
            for path, contents in items:
                stream.writestr(path, contents)
        with Session(db) as session:
            return create_run(session, owner, archive, name, "python", suite="test.qls")

    original = imported("original.zip", 0, files.items())
    first = run_scan(str(original.id))
    assert first.status == "completed", first.error
    second = imported("renamed.zip", ZIP_DEFLATED, reversed(list(files.items())))
    assert second.id != original.id and second.status == "queued"
    assert second.snapshot_hash == original.snapshot_hash
    result = run_scan(str(second.id))
    assert result.status == "completed", result.error
    assert result.findings == first.findings
    assert result.coverage["research_receipt"] == first.coverage["research_receipt"]
    run_scan(str(second.id))
    assert scanner == ["database", "analyze"]
    with TestClient(app) as client:
        for audit in (original, second):
            assert client.get(f"/api/v1/audits/{audit.id}/sarif").status_code == 200


def test_dual_reuse_reprojects_pending_candidates_and_evidence(
    bridge_case, scanner, monkeypatch
):
    monkeypatch.setattr(CodeQLScanner, "version", lambda self: "scripted-codeql")
    db, _, _, _ = bridge_case
    original = upload(bridge_case, dual=True)
    first = run_scan(str(original.id), model=CurrentScoutModel())
    assert first.status == "completed", first.error
    first_scout = first.coverage["dual_engine"]["scout"]
    assert first_scout["status"] == "completed", first_scout
    with Session(db) as session:
        previous = session.exec(
            select(Candidate).where(Candidate.audit_id == original.id)
        ).one()
        old_id = previous.id
        previous.status = "confirmed"
        session.add(previous)
        session.commit()

    second = upload(bridge_case, dual=True)
    result = run_scan(str(second.id))
    assert result.status == "completed", result.error
    assert result.coverage["research_receipt"] == first.coverage["research_receipt"]
    assert scanner == ["database", "analyze"]
    scout = result.coverage["dual_engine"]["scout"]
    assert scout["coverage"] == first_scout["coverage"]
    assert scout["stage_id"] != first_scout["stage_id"]
    with Session(db) as session:
        row = session.exec(
            select(Candidate).where(Candidate.audit_id == second.id)
        ).one()
        assert row.id != old_id and row.status == "pending"
        assert row.evidence_ids
        for identifier in row.evidence_ids:
            evidence = session.get(Evidence, UUID(identifier))
            assert evidence.audit_id == second.id
            assert evidence.snapshot_hash == second.snapshot_hash
        stage = session.get(StageRun, UUID(scout["stage_id"]))
        assert not stage.model_calls
        assert stage.result["units"][0]["hypotheses"][0]["candidate_id"] == str(row.id)
        binding = session.exec(
            select(ResearchBinding).where(ResearchBinding.stage_id == stage.id)
        ).one()
        assert binding.receipt_execution_id != binding.execution_id
        assert stage.result["research_receipt"]["execution_id"] == str(
            binding.receipt_execution_id
        )


@pytest.mark.parametrize("damaged", [False, True])
def test_source_reuse_selects_compatible_scout_continuation(
    bridge_case, scanner, monkeypatch, damaged
):
    monkeypatch.setattr(CodeQLScanner, "version", lambda self: "scripted-codeql")
    monkeypatch.setattr(
        "app.research_bridge.scan_requests.ScoutRequest",
        lambda: ScoutRequest(max_units=1, steps_per_unit=1),
    )
    db, owner, _, source = bridge_case
    archive = source.parent / "two-windows.zip"
    with ZipFile(archive, "w") as stream:
        stream.write(source / "app.py", "app.py")
        stream.writestr("second.py", "answer = 42\n")

    def new_audit(*, pin_archive_cache=False):
        with Session(db) as session:
            return create_run(
                session,
                owner,
                archive,
                "two windows",
                "python",
                suite="test.qls",
                dual_engine=True,
                pin_archive_cache=pin_archive_cache,
            )

    original = new_audit()
    first = run_scan(str(original.id), model=CurrentScoutModel())
    first_scout_id = UUID(first.coverage["dual_engine"]["scout_stage_id"])
    with Session(db) as session:
        previous = session.get(StageRun, first_scout_id)
        first_receipt = previous.result["research_receipt"]
        assert previous.result["coverage"]["inspected_windows"] == 1
        inputs, initial = continuation_inputs(
            previous, session.get(AuditRun, original.id), session
        )
        continuation = create_stage_run(
            session,
            original.id,
            owner,
            "scout",
            inputs,
            initial_result=initial,
            prompt_version=previous.prompt_version,
            policy=previous.model_config_snapshot,
        )

    class RemainingWindowModel(CurrentScoutModel):
        def generate(self, purpose, payload, schema):
            assert payload["unit"]["file"] == "second.py"
            return (
                super()
                .generate(purpose, payload, schema)
                .model_copy(update={"findings": []})
            )

    completed = run_stage(
        str(continuation.id), kernel_model_factory=RemainingWindowModel
    )
    assert completed.status == "completed", completed.error
    assert completed.result["coverage"]["inspected_windows"] == 2
    expected_receipt = completed.result["research_receipt"]
    if damaged:
        result = inspect(UUID(expected_receipt["execution_id"]), root=research_root())
        ref = result.result.analysis_trace
        (
            research_root() / "artifacts" / str(ref.owner_execution_id) / ref.path
        ).write_bytes(b"invalid")
        expected_receipt = first_receipt
    # The pinned path fixes the exact usable continuation. The corruption
    # case also exercises the legacy caller's existing shorter-chain fallback.
    uploaded = new_audit(pin_archive_cache=not damaged)
    cached = run_scan(str(uploaded.id))
    assert scanner == ["database", "analyze"]
    coverage = cached.coverage["dual_engine"]["scout"]["coverage"]
    assert coverage["inspected_windows"] == (1 if damaged else 2)
    with Session(db) as session:
        stage = session.get(
            StageRun, UUID(cached.coverage["dual_engine"]["scout_stage_id"])
        )
        assert stage.result["research_receipt"] == expected_receipt
        assert stage.model_calls == []
        candidates = session.exec(
            select(Candidate).where(Candidate.stage_id == stage.id)
        ).all()
        assert len(candidates) == 1 and candidates[0].status == "pending"
        assert (
            session.get(Evidence, UUID(candidates[0].evidence_ids[0])).stage_id
            == stage.id
        )


@pytest.mark.parametrize("mismatch", ["source", "owner", "pack", "tool", "corrupt"])
def test_incompatible_or_corrupt_result_falls_back_to_scanning(
    bridge_case, scanner, monkeypatch, mismatch
):
    monkeypatch.setattr(CodeQLScanner, "version", lambda self: "scripted-codeql")
    db, owner, prior_id, source = bridge_case
    original = upload(bridge_case)
    first = run_scan(str(original.id))
    assert first.status == "completed", first.error
    if mismatch == "source":
        (source / "app.py").write_text("# changed snapshot\n")
    elif mismatch == "owner":
        owner = uuid4()
        with Session(db) as session:
            session.add(
                User(
                    id=owner, email=f"{owner}@example.test", hashed_password="test-only"
                )
            )
            session.commit()
    elif mismatch == "pack":
        suite = audit_settings.CODEQL_PACK_PATH / "codeql/python-queries/test/test.qls"
        suite.write_text(suite.read_text() + "# changed bytes\n")
    elif mismatch == "tool":
        monkeypatch.setattr(CodeQLScanner, "version", lambda self: "different-codeql")
    else:
        receipt = inspect(
            UUID(first.coverage["research_receipt"]["execution_id"]),
            root=research_root(),
        )
        ref = receipt.result.baseline.database
        (
            research_root() / "artifacts" / str(ref.owner_execution_id) / ref.path
        ).write_bytes(b"invalid")
    next_audit = upload((db, owner, prior_id, source))
    result = run_scan(str(next_audit.id))
    assert result.status == "completed", result.error
    assert scanner == ["database", "analyze", "database", "analyze"]
    assert result.coverage["research_receipt"] != first.coverage["research_receipt"]
