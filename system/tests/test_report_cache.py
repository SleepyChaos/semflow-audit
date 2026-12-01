"""A repeated defensive report keeps its new audit's identity and evidence."""

import json
from uuid import uuid4
from zipfile import ZipFile

from app.adapters.artifacts import ArtifactStore
from app.api.deps import get_workspace
from app.api.routes import stages
from app.main import app
from app.models import User
from app.persistence.knowledge_models import RuleVersion
from app.persistence.stage_models import Candidate, Decision, StageRun
from app.persistence.workspace import Workspace
from app.services.evidence import EvidenceService
from app.services.report_cache import CACHE_FILE
from app.services.report_generation import ReportService
from app.services.uploads import create_run
from app.workflows.report import build_report_graph
from fastapi.testclient import TestClient
from sqlmodel import Session


class ReportModel:
    model = "deterministic-report-test"

    def __init__(self):
        self.usage = {"calls": 0}

    def generate(self, purpose, source, schema):
        assert purpose == "report"
        self.usage["calls"] += 1
        return schema.model_validate(
            {
                "overview": f"{source['audit']['project_name']}需要核对调试配置。",
                "issues": [
                    {
                        "candidate_id": row["id"],
                        "title": "调试配置需要复核",
                        "explanation": "调试配置出现在项目源码中，需要核对部署设置。",
                        "impact": "调试模式会影响生产环境的错误响应内容。",
                        "fix_suggestions": ["在生产配置中关闭调试模式。"],
                        "verification_suggestions": ["静态检查生产配置默认值。"],
                        "evidence_ids": row["evidence_ids"],
                    }
                    for row in source["candidates"]
                ],
                "repair_review": "当前入口运行配置由项目部署环境确定。",
                "limitations": ["尚未校验部署配置。"],
                "next_steps": ["检查生产配置与源码默认值。"],
            }
        )


def _audit(db, owner, archive, name, decision=None, *, scan=False, pin=False):
    with Session(db) as session:
        audit = create_run(
            session,
            owner,
            archive,
            name,
            "python",
            suite="test.qls" if scan else None,
            pin_archive_cache=pin,
        )
        audit_id = audit.id
    if scan:
        from app.runtime.scans import run_scan

        assert run_scan(str(audit_id)).status == "completed"
    with Session(db) as session:
        from app.persistence.audit_models import AuditRun

        audit = session.get(AuditRun, audit_id)
        audit.status = "completed"
        stage = StageRun(audit_id=audit.id, kind="manual_evidence", status="completed")
        session.add(audit)
        session.add(stage)
        session.commit()
        audit_id, stage_id = audit.id, stage.id
    evidence = EvidenceService(str(audit_id), str(stage_id), []).read("config.py", 1, 1)
    candidate = Candidate(
        audit_id=audit_id,
        stage_id=stage_id,
        origin="ai",
        title="Debug configuration",
        description="Review the source default",
        weakness="CWE-489",
        location={"file": "config.py", "line": 1},
        evidence_ids=[evidence["id"]],
        status=decision or "pending",
    )
    with Session(db) as session:
        session.add(candidate)
        if decision:
            session.add(
                Decision(
                    candidate_id=candidate.id,
                    actor_id=owner,
                    status=decision,
                    reason="已人工核对配置文件",
                    evidence_ids=candidate.evidence_ids,
                )
            )
        session.commit()
        return audit_id, str(candidate.id), evidence["id"]


def _report(client, audit_id, *, force=False):
    response = client.post(
        f"/api/v1/audits/{audit_id}/report-analysis", json={"force": force}
    )
    assert response.status_code == 200, response.text
    identifier = response.json()["id"]
    model = ReportModel()
    service = ReportService(identifier, model)
    assert service.repository.claim(identifier)
    build_report_graph(service).invoke({"stage_id": identifier})
    return service.repository.get(identifier), model.usage["calls"]


def test_identical_upload_reuses_report_and_rebinds_citations(bridge_case, monkeypatch):
    db, owner, _, _ = bridge_case
    RuleVersion.__table__.create(db)
    monkeypatch.setattr("app.services.report_generation.engine", db)
    monkeypatch.setattr("app.services.report_cache.engine", db)
    monkeypatch.setattr(stages.execute_stage, "delay", lambda *_: None)
    archive = ArtifactStore().directory(str(uuid4())) / "fixture.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("config.py", "DEBUG = True\n")
    original, _, _ = _audit(db, owner, archive, "初次项目")
    repeated, candidate, evidence = _audit(db, owner, archive, "重传项目")
    decided, _, _ = _audit(db, owner, archive, "另一次重传", decision="confirmed")
    foreign_owner = uuid4()
    with Session(db) as session:
        session.add(
            User(
                id=foreign_owner,
                email="foreign@example.test",
                hashed_password="test-only",
            )
        )
        session.commit()
    foreign, _, _ = _audit(db, foreign_owner, archive, "另一工作区项目")
    with TestClient(app) as client:
        first, calls = _report(client, original)
        assert calls == 2
        second, calls = _report(client, repeated)
        assert calls == 0
        assert second.id != first.id and second.status == "completed"
        assert second.usage == {} and second.model_calls == []
        narrative = second.result["narrative"]
        assert "重传项目" in narrative["overview"]
        assert "初次项目" not in narrative["overview"]
        assert narrative["issues"][0]["candidate_id"] == candidate
        assert narrative["issues"][0]["evidence_ids"] == [evidence]
        provenance = (
            ArtifactStore().directory(str(second.id)) / "report-cache-provenance.json"
        )
        assert json.loads(provenance.read_text()) == {"origin_stage_id": str(first.id)}
        same = client.post(f"/api/v1/audits/{repeated}/report-analysis", json={})
        assert same.json()["id"] == str(second.id)
        changed, calls = _report(client, decided)
        assert calls == 2 and changed.status == "completed"
        with monkeypatch.context() as isolated:
            isolated.setitem(
                app.dependency_overrides,
                get_workspace,
                lambda: Workspace(foreign_owner),
            )
            _, calls = _report(client, foreign)
            assert calls == 2
        corrupted = ArtifactStore().directory(str(first.id)) / CACHE_FILE
        corrupted.write_text("{}")
        after_corruption, _, _ = _audit(db, owner, archive, "校验缓存")
        _, calls = _report(client, after_corruption)
        assert calls == 2
        _, calls = _report(client, repeated, force=True)
        assert calls == 2


def test_report_fallback_uses_pinned_narrative_and_local_citations(
    bridge_case, scanner, monkeypatch
):
    from app.adapters.codeql.scanner import CodeQLScanner
    from app.application import archive_fallback

    db, owner, _, _ = bridge_case
    RuleVersion.__table__.create(db)
    monkeypatch.setattr(CodeQLScanner, "version", lambda self: "scripted-codeql")
    monkeypatch.setattr("app.services.report_generation.engine", db)
    monkeypatch.setattr("app.services.report_cache.engine", db)
    monkeypatch.setattr(archive_fallback, "engine", db)
    monkeypatch.setattr(archive_fallback, "remaining_seconds", lambda *_: 0)
    monkeypatch.setattr(stages.execute_stage, "delay", lambda *_: None)
    scheduled = []
    monkeypatch.setattr(
        "app.jobs.archive_cache.execute_archive_fallback.apply_async",
        lambda **kwargs: scheduled.append(kwargs),
    )
    archive = ArtifactStore().directory(str(uuid4())) / "config.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("app.py", "DEBUG = False\n")
        bundle.writestr("config.py", "DEBUG = False\n")
    origin, _, _ = _audit(db, owner, archive, "初次项目", scan=True)
    with TestClient(app) as client:
        first, calls = _report(client, origin)
        assert calls == 2
        repeated, candidate, evidence = _audit(
            db, owner, archive, "重新上传", scan=True, pin=True
        )
        response = client.post(f"/api/v1/audits/{repeated}/report-analysis", json={})
        assert response.status_code == 200, response.text
        identifier = response.json()["id"]
        assert scheduled == [
            {"args": [identifier, False], "countdown": 0, "queue": "archive-cache"}
        ]
        assert archive_fallback.attempt_fallback(identifier, False)
        assert not archive_fallback.attempt_fallback(identifier, False)
    stage = ReportService(identifier, None).stage
    assert stage.status == "completed" and stage.usage == {} and stage.model_calls == []
    assert stage.result["narrative"]["issues"][0]["candidate_id"] == candidate
    assert stage.result["narrative"]["issues"][0]["evidence_ids"] == [evidence]
    provenance = ArtifactStore().directory(identifier) / "report-cache-provenance.json"
    assert json.loads(provenance.read_text()) == {"origin_stage_id": str(first.id)}
