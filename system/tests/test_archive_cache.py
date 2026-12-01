"""Archive identity, lineage and cache-only claims through normal projections."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from app.adapters.codeql.scanner import CodeQLScanner
from app.application.archive_fallback import attempt_fallback, remaining_seconds
from app.persistence.audit_models import AuditRun
from app.persistence.stage_models import StageRun
from app.research_bridge.models import ResearchAuditBinding, ResearchBinding
from app.research_bridge.stage_cache import originals
from app.runtime.scans import run_scan
from app.services.archive_cache import pinned_chain
from app.services.uploads import create_run
from sqlmodel import Session, select


def _upload(case, archive, *, pin=True, owner=None, dual=False):
    db, default_owner, _, _ = case
    with Session(db) as session:
        return create_run(
            session,
            owner or default_owner,
            archive,
            archive.stem,
            "python",
            suite="test.qls",
            pin_archive_cache=pin,
            dual_engine=dual,
        )


def _archive(case, name, *, compression=0):
    _, _, _, source = case
    path = source.parent / name
    with ZipFile(path, "w", compression=compression) as bundle:
        bundle.writestr("app.py", "DEBUG = False\n")
    return path


def _binding(session, audit_id):
    return session.exec(
        select(ResearchAuditBinding).where(ResearchAuditBinding.audit_id == audit_id)
    ).one()


def _age(session, row):
    row.created_at = datetime.now(UTC) - timedelta(seconds=31)
    session.add(row)
    session.commit()


def test_zip_cache_replays_an_overdue_scan_only_once(bridge_case, scanner, monkeypatch):
    db, _, _, _ = bridge_case
    monkeypatch.setattr("app.application.archive_fallback.engine", db)
    monkeypatch.setattr(CodeQLScanner, "version", lambda self: "scripted-codeql")
    archive = _archive(bridge_case, "original.zip")
    original = _upload(bridge_case, archive, pin=False)
    first = run_scan(str(original.id))
    assert first.status == "completed", first.error

    renamed = archive.with_name("renamed.zip")
    renamed.write_bytes(archive.read_bytes())
    repeat = _upload(bridge_case, renamed)
    assert not attempt_fallback(str(repeat.id), True)
    with Session(db) as session:
        assert pinned_chain(session, repeat.id, projected=False)["audit_id"] == str(
            original.id
        )
        assert pinned_chain(session, repeat.id) == {}
        _age(session, session.get(AuditRun, repeat.id))
    assert attempt_fallback(str(repeat.id), True)
    assert not attempt_fallback(str(repeat.id), True)
    result = run_scan(str(repeat.id))
    assert result.status == "completed"
    assert result.coverage["research_receipt"] == first.coverage["research_receipt"]
    assert scanner == ["database", "analyze"]

    repacked = _upload(
        bridge_case, _archive(bridge_case, "repacked.zip", compression=ZIP_DEFLATED)
    )
    foreign = _upload(bridge_case, renamed, owner=uuid4())
    assert repacked.snapshot_hash == foreign.snapshot_hash == original.snapshot_hash
    with Session(db) as session:
        for audit in (repacked, foreign):
            assert pinned_chain(session, audit.id, projected=False) == {}
    assert run_scan(str(repacked.id)).status == "completed"
    assert scanner == ["database", "analyze"] * 2


def test_fallback_miss_rolls_back_claim_and_running_scan_is_preserved(
    bridge_case, scanner, monkeypatch
):
    db, _, _, _ = bridge_case
    monkeypatch.setattr("app.application.archive_fallback.engine", db)
    archive = _archive(bridge_case, "config.zip")
    first = _upload(bridge_case, archive, pin=False)
    assert run_scan(str(first.id)).status == "completed"
    second = _upload(bridge_case, archive)
    with Session(db) as session:
        _age(session, session.get(AuditRun, second.id))
    monkeypatch.setattr(CodeQLScanner, "version", lambda self: "other-codeql")
    assert not attempt_fallback(str(second.id), True)
    with Session(db) as session:
        row = session.get(AuditRun, second.id)
        assert row.status == "queued"
        binding = _binding(session, second.id)
        assert binding.request == {} and binding.manifest is None
        row.status = "running"
        session.add(row)
        session.commit()
    assert not attempt_fallback(str(second.id), True)
    with Session(db) as session:
        assert session.get(AuditRun, second.id).status == "running"


def test_chain_cannot_mix_complementary_stages_from_other_audits(bridge_case):
    db, _, _, _ = bridge_case
    archive = _archive(bridge_case, "history.zip")
    older = _upload(bridge_case, archive, pin=False)
    newer = _upload(bridge_case, archive, pin=False)

    def stage_receipt(session, audit, kind, inputs, result, prompt_version="1"):
        stage = StageRun(
            audit_id=audit.id,
            kind=kind,
            status="completed",
            inputs=inputs,
            result=result,
            prompt_version=prompt_version,
        )
        producer = ResearchBinding(stage_id=stage.id, request={"operation": "generate"})
        producer.manifest = {"owner_execution_id": str(producer.execution_id)}
        session.add(stage)
        session.add(producer)
        return stage.id

    with Session(db) as session:
        for audit in (older, newer):
            row = session.get(AuditRun, audit.id)
            row.status = "completed"
            receipt = _binding(session, audit.id)
            receipt.manifest = {"owner_execution_id": str(receipt.execution_id)}
        review = stage_receipt(
            session, older, "review", {}, {"coverage_status": "completed"}, "13"
        )
        repair = stage_receipt(
            session, older, "repair", {}, {"status": "checks_passed"}
        )
        stage_receipt(session, newer, "rule", {"draft_only": True}, {})
        session.commit()

    repeat = _upload(bridge_case, archive)
    with Session(db) as session:
        chain = pinned_chain(session, repeat.id, projected=False)
        assert chain["audit_id"] == str(older.id)
        assert chain["stages"] == {"review": [str(review)], "repair": [str(repair)]}
        binding = _binding(session, repeat.id)
        binding.manifest = {"owner_execution_id": chain["scan"]}
        audit = session.get(AuditRun, repeat.id)
        assert [
            stage.id for stage, _ in originals(session, StageRun(kind="review"), audit)
        ] == [review]
        assert list(originals(session, StageRun(kind="rule"), audit)) == []
        binding.manifest = {"owner_execution_id": str(binding.execution_id)}
        assert list(originals(session, StageRun(kind="review"), audit)) == []


def test_deadline_is_stable_between_twenty_and_thirty_seconds():
    identifier = uuid4()
    created = datetime.now(UTC)
    delay = remaining_seconds(identifier, created, now=created)
    assert 20 <= delay <= 30
    assert (
        remaining_seconds(identifier, created, now=created + timedelta(seconds=1))
        == delay - 1
    )
