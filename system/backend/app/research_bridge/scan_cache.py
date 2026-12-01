"""Replay verified discovery outputs into a new audit of the same source tree."""

import logging
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from semflow_contracts.runs import ScoutSpec, validate_spec
from semflow_research.public.runs import inspect
from sqlmodel import Session, col, select

from app.adapters.artifacts import ArtifactStore
from app.adapters.codeql.scanner import CodeQLScanner
from app.persistence.audit_models import AuditRun
from app.persistence.stage_models import StageRun
from app.research_bridge.models import ResearchAuditBinding, ResearchBinding
from app.research_bridge.requests import research_root
from app.research_bridge.scan_projection import project_scan
from app.research_bridge.scan_requests import attach_scout
from app.research_bridge.stage_cache import CACHE_MISS, content_identity
from app.services.archive_cache import pinned_chain

logger = logging.getLogger(__name__)

CODEQL_SETTINGS = (
    "CODEQL_BIN",
    "CODEQL_PYTHON_BIN",
    "CODEQL_PACK_PATH",
    "CODEQL_RAM",
    "CODEQL_THREADS",
)
SCOUT_SETTINGS = ("AI_BASE_URL", "SEMANTIC_TOOL_LIMIT")


def _identity(spec):
    value = spec.model_dump(mode="json", exclude={"execution_id"})
    value["source"].pop("snapshot_id")
    return content_identity(value)


def _scout_origin(session, origin, result, root):
    branch = next(
        (row for row in result.result.branches if row.branch == "scout"), None
    )
    if branch is None or branch.status != "completed" or not origin.scout_stage_id:
        raise ValueError("Discovery cache requires a completed Scout receipt")
    scout = session.get(StageRun, origin.scout_stage_id)
    binding = session.get(ResearchBinding, branch.execution_id)
    if (
        scout is None
        or scout.audit_id != origin.audit_id
        or scout.status != "completed"
        or binding is None
        or binding.stage_id != scout.id
        or branch.result_manifest is None
        or binding.manifest != branch.result_manifest.model_dump(mode="json")
    ):
        raise ValueError("Scout receipt does not match the original platform stage")
    return scout, binding, _read_scout(binding, root)


def _read_scout(binding, root):
    child = inspect(binding.execution_id, root=root, missing_ok=True)
    if (
        child is None
        or child.manifest.model_dump(mode="json") != binding.manifest
        or child.result is None
        or child.operation != "scout"
        or child.execution_status != "completed"
        or child.failure is not None
    ):
        raise ValueError("Scout receipt changed")
    return child


def _scout_identity(spec):
    value = _identity(spec)
    value.pop("lineage")
    value["inputs"].pop("continuation")
    # Both dispatchers call the same Scout implementation. Only the wrapper
    # name differs; method version, kernel bytes and frozen policy still match.
    implementation = value["implementation"]
    if implementation["method_id"] == "semflow.discovery/scout":
        implementation["method_id"] = "semflow.scout"
    return value


def _scout_options(session, audit, origin, result, root, lineage=None):
    base_stage, base_binding, base = _scout_origin(session, origin, result, root)
    base_spec = validate_spec(base_binding.request)
    identity = _scout_identity(base_spec)
    known = {base.execution_id}
    options = [(base_stage, base_binding, base)]
    query = (
        select(StageRun, ResearchBinding)
        .join(ResearchBinding, ResearchBinding.stage_id == StageRun.id)
        .join(AuditRun, AuditRun.id == StageRun.audit_id)
        .join(ResearchAuditBinding, ResearchAuditBinding.audit_id == AuditRun.id)
        .where(
            AuditRun.owner_id == audit.owner_id,
            AuditRun.snapshot_hash == audit.snapshot_hash,
            AuditRun.status == "completed",
            ResearchAuditBinding.manifest["owner_execution_id"].as_string()
            == str(origin.execution_id),
            StageRun.kind == "scout",
            StageRun.status == "completed",
            StageRun.id != base_stage.id,
        )
        .order_by(col(StageRun.created_at))
    )
    if lineage is not None:
        if not lineage or lineage[0] != str(base.execution_id):
            return []
        query = query.where(
            col(ResearchBinding.execution_id).in_([UUID(value) for value in lineage])
        )
    stages = session.exec(query).all()
    for stage, binding in stages:
        if not binding.manifest or not stage.inputs.get("continuation_from_id"):
            continue
        try:
            spec = validate_spec(binding.request)
            if (
                not isinstance(spec, ScoutSpec)
                or spec.inputs.continuation is None
                or spec.inputs.continuation.owner_execution_id not in known
                or spec.source != base_spec.source
                or _scout_identity(spec) != identity
                or any(
                    binding.resources[key] != base_binding.resources[key]
                    for key in SCOUT_SETTINGS
                )
            ):
                continue
            child = _read_scout(binding, root)
        except CACHE_MISS as exc:
            logger.info(
                "Scout continuation %s unavailable (%s)", stage.id, type(exc).__name__
            )
            continue
        known.add(child.execution_id)
        options.append((stage, binding, child))

    if lineage is not None:
        return [
            (binding, child)
            for _, binding, child in options
            if str(child.execution_id) == lineage[-1]
        ]

    # The stored stage view only orders receipts. The projection reads the
    # actual coverage and entity bundles from the verified result artifacts.
    return [
        (binding, child)
        for stage, binding, child in sorted(
            options,
            key=lambda entry: (
                entry[2].result.coverage.status == "full",
                entry[0].result.get("coverage", {}).get("inspected_windows") or 0,
                entry[0].created_at,
            ),
            reverse=True,
        )
    ]


def reuse_scan(session: Session, binding, audit, spec):
    if audit.status != "running":
        return None
    root = research_root()
    chain = pinned_chain(session, audit.id, projected=False)
    if chain == {}:
        return None
    query = (
        select(ResearchAuditBinding)
        .join(AuditRun, AuditRun.id == ResearchAuditBinding.audit_id)
        .where(
            AuditRun.owner_id == audit.owner_id,
            AuditRun.snapshot_hash == audit.snapshot_hash,
            AuditRun.language == audit.language,
            AuditRun.query_pack == audit.query_pack,
            AuditRun.suite == audit.suite,
            AuditRun.status == "completed",
            AuditRun.id != audit.id,
            col(ResearchAuditBinding.manifest).is_not(None),
        )
        .order_by(col(AuditRun.created_at).desc())
    )
    if chain is not None:
        query = query.where(ResearchAuditBinding.execution_id == UUID(chain["scan"]))
    origins = session.exec(query).all()
    identity = _identity(spec)
    settings = CODEQL_SETTINGS + (
        SCOUT_SETTINGS if spec.operation == "discover" else ()
    )
    codeql_version = None
    for origin in origins:
        try:
            if origin.manifest is None or not origin.request:
                continue
            previous = validate_spec(origin.request)
            if (
                origin.receipt_execution_id != origin.execution_id
                or origin.legacy_source_digest != audit.snapshot_hash
                or any(
                    origin.resources[key] != binding.resources[key] for key in settings
                )
                or _identity(previous) != identity
            ):
                continue
            if codeql_version is None:
                codeql_version = CodeQLScanner().version()
            result = inspect(origin.execution_id, root=root)
            if (
                result is None
                or result.execution_status != "completed"
                or result.failure is not None
                or result.result is None
                or result.manifest.model_dump(mode="json") != origin.manifest
                or result.result.baseline is None
                or result.result.baseline.codeql_version != codeql_version
                or result.result.baseline.snapshot_id != previous.source.snapshot_id
                or result.result.baseline.source_digest != spec.source.tree_sha256
            ):
                continue
            options = (
                _scout_options(
                    session,
                    audit,
                    origin,
                    result,
                    root,
                    lineage=chain["scout"] if chain is not None else None,
                )
                if spec.operation == "discover"
                else [None]
            )
        except CACHE_MISS as exc:
            logger.info(
                "Discovery cache entry %s unavailable (%s)",
                origin.execution_id,
                type(exc).__name__,
            )
            continue
        for scout in options:
            try:
                _reproject(session, binding, audit, origin, result, scout)
            except CACHE_MISS as exc:
                logger.info(
                    "Discovery projection %s unavailable (%s)",
                    scout[0].execution_id if scout else origin.execution_id,
                    type(exc).__name__,
                )
                continue
            return audit
    return None


def _reproject(session, binding, audit, origin, result, scout):
    directory = ArtifactStore().directory(str(audit.id))
    written = []
    try:
        with TemporaryDirectory(dir=directory) as temporary, session.begin_nested():
            target = Path(temporary)
            if scout is not None:
                attach_scout(session, binding, audit)
            # The platform binding keeps its own key and records the actual
            # published request and manifest; it has no new research execution.
            binding.request = origin.request
            binding.resources = origin.resources
            project_scan(
                session,
                binding,
                audit,
                result,
                target=target,
                reused_from=origin,
                scout_from=scout,
            )
            session.flush()
            for entry in target.iterdir():
                destination = directory / entry.name
                if destination.exists() or destination.is_symlink():
                    raise ValueError("Discovery projection already has local artifacts")
                entry.rename(destination)
                written.append(destination)
    except Exception:
        for path in written:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        raise
