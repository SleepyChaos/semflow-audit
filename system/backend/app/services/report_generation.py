"""Per-audit AI reports with frozen input, budget, evidence binding and freshness."""

import hashlib
import json

from sqlmodel import Session

from app.adapters.artifacts import ArtifactStore
from app.adapters.snapshot import snapshot_digest
from app.contracts.ai_report import AIReportResponse, ReportIssue
from app.core.db import engine
from app.domain.audit import AuditError
from app.persistence.audit_repository import AuditRepository
from app.persistence.stage_repository import StageRepository
from app.services import report_cache
from app.services.report_materials import combine_reports, redact, report_batches
from app.services.report_overview import overview_material


def report_source(report: dict, *, scrub: bool = True) -> dict:
    audit = report["audit"]
    candidate_ids = {
        row["candidate_id"]
        for row in report.get("reader_guide", {}).get("candidates", [])
    }
    candidates = [
        {k: v for k, v in row.items() if k != "explanation"}
        for row in report.get("candidates", [])
        if not candidate_ids or row["id"] in candidate_ids
    ]
    evidence_ids = {item for row in candidates for item in row.get("evidence_ids", [])}
    material = {
        "audit": {
            k: audit.get(k)
            for k in (
                "id",
                "project_name",
                "snapshot_hash",
                "language",
                "status",
                "error",
                "findings",
            )
        },
        "summary": report.get("summary", {}),
        "coverage": report.get("coverage", {}),
        "candidates": candidates,
        "evidence": [
            row for row in report.get("evidence", []) if row["id"] in evidence_ids
        ],
        "decisions": report.get("decisions", []),
        "repairs": report.get("repairs", []),
        "verification": report.get("verification", []),
        "rules": [
            {k: row.get(k) for k in ("id", "title", "status", "validation")}
            for row in report.get("rules", [])
        ],
        "assessments": [
            {
                key: row.get(key)
                for key in (
                    "candidate_id",
                    "assessment",
                    "reason",
                    "evidence_ids",
                    "checked_premises",
                    "missing_premises",
                    "counterevidence_ids",
                    "runtime_unknowns",
                    "premises",
                    "weakness",
                    "security_property",
                    "detail",
                )
            }
            for stage in report.get("stages", [])
            if stage.get("kind") == "review"
            for batch in stage.get("result", {}).get("batches", [])
            for row in batch.get("assessments", [])
            if row.get("candidate_id") in candidate_ids or not candidate_ids
        ],
        "review_context": [
            {
                "stage_id": row.get("id"),
                "status": row.get("status"),
                "coverage_status": row.get("result", {}).get("coverage_status"),
                "stop_reason": row.get("result", {}).get("stop_reason"),
                "unreviewed_candidate_ids": row.get("result", {}).get(
                    "unreviewed_candidate_ids", []
                ),
                "root_relations": row.get("result", {}).get("root_relations", []),
            }
            for row in report.get("stages", [])
            if row.get("kind") == "review"
        ],
        "stages": [
            {k: row.get(k) for k in ("id", "kind", "status", "phase", "error")}
            for row in report.get("stages", [])
            if row.get("kind") != "report"
        ],
    }
    return redact(material) if scrub else material


def source_fingerprint(report: dict) -> str:
    return hashlib.sha256(
        json.dumps(
            report_source(report, scrub=False), ensure_ascii=False, sort_keys=True
        ).encode()
    ).hexdigest()


def validate_response(response: AIReportResponse, source: dict):
    validate_issues(response.issues, source)


def validate_issues(issues, source):
    candidates = {row["id"]: row for row in source["candidates"]}
    identifiers = [item.candidate_id for item in issues]
    if len(identifiers) != len(set(identifiers)) or set(identifiers) != set(candidates):
        raise AuditError(
            "AI 报告遗漏、重复或新增了候选，不能作为完整报告",
            code="report_identity_error",
        )
    known = {row["id"] for row in source["evidence"]}
    for issue in issues:
        permitted = set(candidates[issue.candidate_id].get("evidence_ids", [])) & known
        if not set(issue.evidence_ids).issubset(permitted) or (
            permitted and not issue.evidence_ids
        ):
            raise AuditError(
                "AI 报告引用了未关联的证据，需重新生成", code="report_evidence_error"
            )


def report_state(stages: list, fingerprint: str) -> dict:
    reports = [row for row in stages if row.kind == "report"]
    reports.sort(key=lambda row: row.created_at, reverse=True)
    latest = reports[0] if reports else None
    if (
        latest
        and latest.status != "completed"
        and latest.inputs.get("source_fingerprint") == fingerprint
    ):
        return {
            "status": latest.status,
            "stage_id": str(latest.id),
            "error": latest.error,
        }
    current = next(
        (
            row
            for row in reports
            if row.status == "completed"
            and row.result.get("source_fingerprint") == fingerprint
        ),
        None,
    )
    if current:
        return {
            "status": "ready",
            "stage_id": str(current.id),
            "model": current.model,
            "created_at": current.created_at.isoformat(),
            "narrative": current.result["narrative"],
        }
    latest = reports[0] if reports else None
    return {
        "status": "missing"
        if latest is None
        else "stale"
        if latest.status == "completed"
        else latest.status,
        "stage_id": str(latest.id) if latest else None,
        "error": latest.error if latest else None,
        "narrative": latest.result.get("narrative")
        if latest and latest.status == "completed"
        else None,
    }


class ReportService:
    def __init__(self, stage_id, provider, *, session=None):
        self.stage_id, self.provider = stage_id, provider
        self.repository = StageRepository()
        self.session = session
        if session is None:
            self.stage = self.repository.get(stage_id)
            self.audit = AuditRepository().get(str(self.stage.audit_id))
        else:
            from uuid import UUID

            from app.persistence.audit_models import AuditRun
            from app.persistence.stage_models import StageRun

            self.stage = session.get(StageRun, UUID(stage_id))
            self.audit = session.get(AuditRun, self.stage.audit_id)
        self.directory = ArtifactStore().directory(stage_id)

    def current(self):
        from app.services.reports import build_report

        if self.session is not None:
            self.session.expire_all()
            return build_report(self.session, self.audit)
        with Session(engine) as session:
            self.audit = AuditRepository().get(str(self.stage.audit_id))
            return build_report(session, self.audit)

    def _validated_source(self, report):
        fingerprint = source_fingerprint(report)
        if fingerprint != self.stage.inputs["source_fingerprint"]:
            raise AuditError(
                "报告生成前审计结果已变化，请重新生成", code="report_stale"
            )
        source = report_source(report)
        if (
            self.stage.prompt_version == "6"
            and snapshot_digest(ArtifactStore().source(str(self.audit.source_run_id)))
            != self.audit.snapshot_hash
        ):
            raise AuditError("报告源码快照已变化", code="integrity_error")
        # Recheck cited records against their real immutable source before sending.
        if source["evidence"]:
            from uuid import UUID

            from app.services.evidence import valid_evidence

            evidence = valid_evidence(
                self.audit.id,
                [UUID(row["id"]) for row in source["evidence"]],
                False,
                session=self.session,
            )
            if self.stage.prompt_version == "6" and any(
                row.snapshot_hash != self.audit.snapshot_hash
                or hashlib.sha256(row.content.encode()).hexdigest() != row.digest
                for row in evidence
            ):
                raise AuditError("报告证据已变化", code="integrity_error")
        return source, fingerprint

    def prepare(self, _state):
        self.repository.active(self.stage_id)
        source, fingerprint = self._validated_source(self.current())
        path = self.directory / "report-source.json"
        path.write_text(
            json.dumps(source, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self.repository.update(self.stage_id, phase="write_chinese_report")
        return {
            "source_fingerprint": fingerprint,
            "material_fingerprint": hashlib.sha256(
                json.dumps(source, ensure_ascii=False, sort_keys=True).encode()
            ).hexdigest(),
        }

    def generate(self, state):
        self.repository.active(self.stage_id)
        source = json.loads(
            (self.directory / "report-source.json").read_text(encoding="utf-8")
        )
        actual = hashlib.sha256(
            json.dumps(source, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        if actual != state["material_fingerprint"]:
            raise AuditError("报告冻结材料被修改，不能继续生成", code="integrity_error")
        if self.stage.prompt_version == "6":
            source, _ = report_cache.cache_material(source)
            cached = self._cached_narrative(source)
            if cached is not None:
                return cached
        responses = []
        batches = [overview_material(source), *report_batches(source)]
        for index, batch in enumerate(batches):
            self.repository.active(self.stage_id)
            self.repository.update(self.stage_id, phase="write_chinese_report")
            response = self.provider.generate("report", batch, AIReportResponse)
            validate_response(response, batch)
            responses.append(response)
            name = (
                "report-overview.json" if index == 0 else f"report-batch-{index}.json"
            )
            (self.directory / name).write_text(
                json.dumps(response.model_dump(mode="json"), ensure_ascii=False),
                encoding="utf-8",
            )
        return {"narrative": combine_reports(responses[1:], responses[0])}

    def _cached_narrative(self, normalized_source):
        if self.stage.inputs.get("force_narrative"):
            return None
        key = report_cache.cache_key(self.stage, normalized_source)
        cached = report_cache.find_narrative(
            self.audit, self.stage, key, session=self.session
        )
        if cached is None:
            return None
        narrative, origin, model = cached
        try:
            validate_issues(
                [ReportIssue.model_validate(row) for row in narrative["issues"]],
                normalized_source,
            )
        except AuditError, KeyError, TypeError, ValueError:
            return None
        return {"narrative": narrative, "reused_from": origin, "origin_model": model}

    def replay(self):
        """Cache-only path. The caller holds the queued-to-running claim."""
        if self.session is None or self.stage.prompt_version != "6":
            return None
        source, fingerprint = self._validated_source(self.current())
        normalized, _ = report_cache.cache_material(source)
        cached = self._cached_narrative(normalized)
        if cached is None:
            return None
        self.save({**cached, "source_fingerprint": fingerprint})
        return self.stage

    def save(self, state):
        if self.session is None:
            self.repository.active(self.stage_id)
        report = self.current()
        if source_fingerprint(report) != state["source_fingerprint"]:
            raise AuditError(
                "生成期间判断或验证结果已变化，请重新生成报告", code="report_stale"
            )
        result = {
            "source_fingerprint": state["source_fingerprint"],
            "narrative": state["narrative"],
        }
        origin = state.get("reused_from")
        if self.stage.prompt_version == "6":
            current_source = report_source(report)
            source, aliases = report_cache.cache_material(current_source)
            result["narrative"] = report_cache.local_narrative(
                state["narrative"], aliases, report["audit"]["project_name"]
            )
            validate_issues(
                [
                    ReportIssue.model_validate(row)
                    for row in result["narrative"]["issues"]
                ],
                current_source,
            )
            if origin is None:
                receipt = {
                    "key": report_cache.cache_key(self.stage, source),
                    "narrative": state["narrative"],
                    "narrative_sha256": report_cache.digest(state["narrative"]),
                    "result_sha256": report_cache.digest(result),
                }
                (self.directory / report_cache.CACHE_FILE).write_text(
                    json.dumps(receipt, ensure_ascii=False), encoding="utf-8"
                )
            else:
                (self.directory / "report-cache-provenance.json").write_text(
                    json.dumps({"origin_stage_id": origin}), encoding="utf-8"
                )
        (self.directory / "ai-report.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        values = {
            "status": "completed",
            "phase": "chinese_report_ready",
            "result": result,
            "model": state.get("origin_model") if origin else self.provider.model,
            "usage": {} if origin else self.provider.usage,
        }
        if self.session is None:
            self.repository.update(self.stage_id, **values)
        else:
            from app.models import get_datetime_utc

            for key, value in values.items():
                setattr(self.stage, key, value)
            self.stage.updated_at = get_datetime_utc()
            self.session.add(self.stage)
            self.session.commit()
            self.session.refresh(self.stage)
        return {"saved": True}
