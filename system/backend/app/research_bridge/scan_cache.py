"""Replay verified discovery outputs into a new audit of the same source tree."""

import logging
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from semflow_contracts.common import ArtifactRef
from semflow_contracts.errors import ResearchError
from semflow_contracts.runs import validate_spec
from semflow_research.public.runs import inspect
from sqlmodel import Session, col, select

from app.adapters.artifacts import ArtifactStore
from app.adapters.codeql.scanner import CodeQLScanner
from app.domain.audit import AuditError
from app.persistence.audit_models import AuditRun
from app.persistence.stage_models import StageRun
from app.research_bridge.models import ResearchAuditBinding, ResearchBinding
from app.research_bridge.requests import research_root
from app.research_bridge.scan_projection import project_scan
from app.research_bridge.scan_requests import attach_scout

logger = logging.getLogger(__name__)

CODEQL_SETTINGS = (
    "CODEQL_BIN",
    "CODEQL_PYTHON_BIN",
    "CODEQL_PACK_PATH",
    "CODEQL_RAM",
    "CODEQL_THREADS",
)
SCOUT_SETTINGS = ("AI_BASE_URL", "SEMANTIC_TOOL_LIMIT")


def _content_identity(value):
    if isinstance(value, list):
        return [_content_identity(item) for item in value]
    if isinstance(value, dict):
        if value.keys() == ArtifactRef.model_fields.keys():
            # The store allocates an opaque ID and owner for each reference.
            # The semantic identity is the exact bytes and their interpretation.
            return {
                key: value[key]
                for key in (
                    "kind",
                    "schema_version",
                    "sha256",
                    "size_bytes",
                    "media_type",
                )
            }
        return {key: _content_identity(item) for key, item in value.items()}
    return value


def _identity(spec):
    value = spec.model_dump(mode="json", exclude={"execution_id"})
    value["source"].pop("snapshot_id")
    return _content_identity(value)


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
    child = inspect(branch.execution_id, root=root)
    if (
        child is None
        or child.manifest != branch.result_manifest
        or child.operation != "scout"
        or child.execution_status != "completed"
        or child.failure is not None
    ):
        raise ValueError("Scout receipt changed")
    return binding, child


def reuse_scan(session: Session, binding, audit, spec):
    if audit.status != "running":
        return None
    root = research_root()
    origins = session.exec(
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
    ).all()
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
            scout = (
                _scout_origin(session, origin, result, root)
                if spec.operation == "discover"
                else None
            )
            _reproject(session, binding, audit, origin, result, scout)
        except (AuditError, ResearchError, OSError, KeyError, ValueError) as exc:
            logger.info(
                "Discovery cache entry %s unavailable (%s)",
                origin.execution_id,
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
