"""Pin eligible platform receipts from one historical ZIP and workspace."""

import json
from hashlib import file_digest
from uuid import UUID

from sqlmodel import select

from app.core.audit_config import audit_settings
from app.persistence.audit_models import AuditRun
from app.persistence.stage_models import StageRun
from app.research_bridge.models import ResearchAuditBinding, ResearchBinding


def _directory(identifier):
    return audit_settings.ARTIFACT_ROOT / "runs" / str(identifier)


def _sha256(path):
    try:
        with path.open("rb") as stream:
            return file_digest(stream, "sha256").hexdigest()
    except OSError:
        return None


def pinned_chain(session, audit_id, *, projected=True):
    binding = session.exec(
        select(ResearchAuditBinding).where(ResearchAuditBinding.audit_id == audit_id)
    ).first()
    metadata = binding.archive_cache if binding else None
    if not metadata or "chain" not in metadata:
        return None
    if metadata.get("version") != 1:
        return {}
    chain = metadata["chain"]
    # If discovery had to run afresh, its downstream stages use that new
    # context. They cannot fall back to unrelated historical producers.
    if (
        projected
        and chain
        and (
            not binding.manifest
            or binding.manifest.get("owner_execution_id") != chain["scan"]
        )
    ):
        return {}
    return chain


def _canonical_stage(session, stage, binding, audit):
    if not binding or not binding.manifest:
        return None
    try:
        producer = session.get(ResearchBinding, binding.receipt_execution_id)
    except KeyError, ValueError:
        return None
    if not producer or producer.manifest != binding.manifest:
        return None
    original = session.get(StageRun, producer.stage_id)
    origin = session.get(AuditRun, original.audit_id) if original else None
    if (
        not origin
        or origin.owner_id != audit.owner_id
        or origin.snapshot_hash != audit.snapshot_hash
        or origin.status != "completed"
        or original.kind != stage.kind
        or original.status != "completed"
    ):
        return None
    return original


def _canonical_report(session, stage, audit):
    directory = _directory(stage.id)
    if (directory / "report-narrative-cache.json").is_file():
        return stage
    try:
        provenance = json.loads(
            (directory / "report-cache-provenance.json").read_text()
        )
        original = session.get(StageRun, UUID(provenance["origin_stage_id"]))
    except OSError, ValueError, TypeError, KeyError:
        return None
    if original and original.kind == "report" and original.status == "completed":
        origin = session.get(AuditRun, original.audit_id)
        if (
            origin
            and origin.owner_id == audit.owner_id
            and origin.snapshot_hash == audit.snapshot_hash
        ):
            return original
    return None


def _scout_lineage(session, audit, stage_ids, base):
    for stage_id in stage_ids:
        binding = session.exec(
            select(ResearchBinding).where(ResearchBinding.stage_id == UUID(stage_id))
        ).first()
        lineage = []
        while binding and binding.manifest:
            identifier = str(binding.execution_id)
            stage = session.get(StageRun, binding.stage_id)
            if (
                identifier in lineage
                or identifier != str(binding.receipt_execution_id)
                or not _canonical_stage(session, stage, binding, audit)
                or stage.kind != "scout"
            ):
                break
            lineage.append(identifier)
            if identifier == base:
                return list(reversed(lineage))
            continuation = binding.request.get("inputs", {}).get("continuation")
            parent = continuation and continuation.get("owner_execution_id")
            binding = session.get(ResearchBinding, UUID(parent)) if parent else None
    return [base]


def _eligible_stage(stage, binding):
    if stage.kind == "scout":
        return True
    if stage.kind == "review":
        return (
            stage.prompt_version == "13"
            and stage.result.get("coverage_status") == "completed"
        )
    if stage.kind == "rule":
        return (
            stage.inputs.get("draft_only") is True
            and binding.request.get("operation") == "generate"
        )
    if stage.kind == "repair":
        return (
            stage.inputs.get("engine", "native") == "native"
            and not stage.inputs.get("verification_suite_id")
            and stage.result.get("status") in {"checks_passed", "needs_review"}
        )
    return False


def _chain(session, audit, binding):
    stages = session.exec(
        select(StageRun, ResearchBinding)
        .outerjoin(ResearchBinding, ResearchBinding.stage_id == StageRun.id)
        .where(StageRun.audit_id == audit.id, StageRun.status == "completed")
        .order_by(StageRun.created_at.desc(), StageRun.id)
    )
    producer = session.get(ResearchAuditBinding, binding.receipt_execution_id)
    original = session.get(AuditRun, producer.audit_id) if producer else None
    if (
        not original
        or original.owner_id != audit.owner_id
        or original.snapshot_hash != audit.snapshot_hash
        or original.status != "completed"
        or producer.manifest != binding.manifest
        or producer.policy != binding.policy
    ):
        return None
    sources = {}
    scout = []
    for stage, receipt in stages:
        if stage.kind == "report" and stage.prompt_version == "6":
            origin = _canonical_report(session, stage, audit)
        elif receipt and _eligible_stage(stage, receipt):
            origin = _canonical_stage(session, stage, receipt, audit)
        else:
            continue
        if origin and stage.kind == "scout":
            coverage = stage.result.get("coverage", {})
            scout.append(
                (
                    coverage.get("status") == "completed",
                    coverage.get("inspected_windows") or 0,
                    stage.created_at,
                    str(origin.id),
                )
            )
        elif origin:
            entries = sources.setdefault(stage.kind, [])
            if str(origin.id) not in entries:
                entries.append(str(origin.id))
    scout.sort(reverse=True)
    lineage = []
    if audit.coverage.get("pipeline_version") == "2":
        if producer.scout_stage_id is None or not scout:
            return None
        base = session.exec(
            select(ResearchBinding.execution_id).where(
                ResearchBinding.stage_id == producer.scout_stage_id
            )
        ).first()
        if base is None:
            return None
        lineage = _scout_lineage(session, audit, [row[3] for row in scout], str(base))
    return {
        "audit_id": str(audit.id),
        "scan": str(binding.receipt_execution_id),
        "scout": lineage,
        "stages": sources,
    }, scout[0][:2] if scout else (False, 0)


def plan_archive(session, audit, binding_policy, archive):
    """Historical binding rows remain readable; only new Web uploads pin a plan."""
    cache = {"version": 1, "sha256": _sha256(archive), "chain": {}}
    if not cache["sha256"]:
        return cache
    prior = session.exec(
        select(AuditRun, ResearchAuditBinding)
        .join(ResearchAuditBinding, ResearchAuditBinding.audit_id == AuditRun.id)
        .where(
            AuditRun.id != audit.id,
            AuditRun.owner_id == audit.owner_id,
            AuditRun.snapshot_hash == audit.snapshot_hash,
            AuditRun.language == audit.language,
            AuditRun.status == "completed",
            AuditRun.query_pack == audit.query_pack,
            AuditRun.suite == audit.suite,
        )
    ).all()
    best = None
    for old, binding in prior:
        if (
            not binding.manifest
            or binding.policy != binding_policy
            or old.custom_rule_ids != audit.custom_rule_ids
            or old.coverage.get("pipeline_version")
            != audit.coverage.get("pipeline_version")
        ):
            continue
        indexed = (binding.archive_cache or {}).get("sha256")
        if indexed is None:
            indexed = _sha256(_directory(old.source_run_id) / "upload.zip")
        if indexed != cache["sha256"]:
            continue
        try:
            entry = _chain(session, old, binding)
        except KeyError, TypeError, ValueError:
            continue
        if entry is None:
            continue
        chain, (full, reviewed) = entry
        score = (full, len(chain["stages"]), reviewed, old.created_at, old.id)
        if best is None or score > best:
            best, cache["chain"] = score, chain
    return cache
