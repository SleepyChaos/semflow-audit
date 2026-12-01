"""Find same-workspace stage receipts without sharing writable platform records."""

from hashlib import sha256
from uuid import UUID

from semflow_contracts.bundles import (
    CandidateBundle,
    DecisionBundle,
    EvidenceBundle,
    StaticFindingBundle,
)
from semflow_contracts.common import ArtifactRef, BundleRef
from semflow_contracts.errors import ResearchError
from semflow_research.public.artifacts import LocalArtifacts
from sqlmodel import col, select

from app.domain.audit import AuditError
from app.persistence.audit_models import AuditRun
from app.persistence.stage_models import StageRun
from app.research_bridge.models import ResearchBinding
from app.services.archive_cache import pinned_chain

CACHE_MISS = (AuditError, ResearchError, OSError, KeyError, ValueError)


def content_identity(value):
    """Ignore transport IDs only for exact, typed artifact references."""
    if isinstance(value, list):
        return [content_identity(item) for item in value]
    if isinstance(value, dict):
        if value.keys() == ArtifactRef.model_fields.keys():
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
        return {key: content_identity(item) for key, item in value.items()}
    return value


def originals(session, stage, audit):
    query = (
        select(StageRun, ResearchBinding)
        .join(AuditRun, AuditRun.id == StageRun.audit_id)
        .join(ResearchBinding, ResearchBinding.stage_id == StageRun.id)
        .where(
            AuditRun.owner_id == audit.owner_id,
            AuditRun.snapshot_hash == audit.snapshot_hash,
            AuditRun.language == audit.language,
            AuditRun.status == "completed",
            StageRun.id != stage.id,
            StageRun.kind == stage.kind,
            StageRun.status == "completed",
            col(ResearchBinding.manifest).is_not(None),
        )
        .order_by(col(StageRun.created_at).desc())
    )
    chain = pinned_chain(session, audit.id)
    if chain is not None:
        ids = chain.get("stages", {}).get(stage.kind, [])
        if not ids:
            return ()
        query = query.where(col(StageRun.id).in_([UUID(value) for value in ids]))
    return session.exec(query)


def read_cache_bundle(root, ref, schema, snapshot_id):
    if ref.entity_ids:
        raise ValueError("Stage cache expects the complete caller-owned bundle")
    artifact = ref.artifact
    store = LocalArtifacts(root / "artifacts", artifact.owner_execution_id)
    bundle = schema.model_validate_json(store.read(artifact))
    if (
        bundle.snapshot_id != snapshot_id
        or bundle.execution_id != artifact.owner_execution_id
    ):
        raise ValueError("Frozen target bundle identity differs")
    return bundle.records


def confirmed_targets(targets, *, root, snapshot_id):
    """Compare validated code evidence and the current human decision by content."""
    if targets.snapshot_id != snapshot_id:
        raise ValueError("Frozen targets belong to another snapshot")
    candidates = read_cache_bundle(
        root, targets.candidates, CandidateBundle, snapshot_id
    )
    evidence = read_cache_bundle(root, targets.evidence, EvidenceBundle, snapshot_id)
    decisions = read_cache_bundle(root, targets.decisions, DecisionBundle, snapshot_id)
    by_candidate = {row.target.entity_id: row for row in decisions}
    by_evidence = {row.evidence_id: row for row in evidence}

    def proof(ref):
        if ref.bundle != targets.evidence.artifact:
            raise ValueError("Evidence reference is outside the frozen bundle")
        row = by_evidence[ref.entity_id]
        if row.kind != "code" or row.execution_id != ref.execution_id:
            raise ValueError("Syntax cache requires frozen code evidence")
        store = LocalArtifacts(root / "artifacts", row.execution_id)
        actual = store.read(row.content)
        if sha256(actual).hexdigest() != row.digest:
            raise ValueError("Frozen evidence bytes differ")
        return (row.location.model_dump(mode="json"), row.digest)

    values, references = [], []
    for row in candidates:
        decision = by_candidate[row.candidate_id]
        if (
            row.execution_id != targets.candidates.artifact.owner_execution_id
            or decision.target.bundle != targets.candidates.artifact
            or decision.status != "confirmed"
            or decision.actor.kind != "human"
        ):
            raise ValueError("Syntax cache requires an explicit verified target")
        references.append(decision.target)
        candidate = row.model_dump(
            mode="json", exclude={"candidate_id", "execution_id", "evidence_refs"}
        )
        if row.static_finding_ref:
            reference = row.static_finding_ref
            records = read_cache_bundle(
                root,
                BundleRef(artifact=reference.bundle),
                StaticFindingBundle,
                snapshot_id,
            )
            finding = next(
                (item for item in records if item.finding_id == reference.entity_id),
                None,
            )
            if finding is None or finding.execution_id != reference.execution_id:
                raise ValueError(
                    "Static target is absent from its frozen finding bundle"
                )
            candidate["static_finding_ref"] = content_identity(
                finding.model_dump(mode="json", exclude={"finding_id", "execution_id"})
            )
        values.append(
            (
                candidate,
                tuple(map(proof, row.evidence_refs)),
                decision.actor.model_dump(mode="json"),
                decision.reason,
                tuple(map(proof, decision.evidence_refs)),
            )
        )
    if not values or len(decisions) != len(values):
        raise ValueError("Frozen target and confirmation counts differ")
    return values, references
