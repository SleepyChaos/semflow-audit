"""Reuse eligible static drafts while preserving the exact rule receipt."""

import logging

from semflow_contracts.corpus import CorpusManifest
from semflow_contracts.rules import RuleResult
from semflow_contracts.runs import RuleGenerateSpec, validate_spec
from semflow_research.public.artifacts import LocalArtifacts
from semflow_research.public.rule_results import read_projection
from semflow_research.public.runs import inspect

from app.research_bridge.stage_cache import (
    CACHE_MISS,
    confirmed_targets,
    content_identity,
    originals,
)

logger = logging.getLogger(__name__)


def _static_draft(spec):
    return (
        isinstance(spec, RuleGenerateSpec)
        and spec.inputs.development.compile
        and not spec.inputs.acceptance.fixture_validation
    )


def _corpus(spec, root):
    snapshot = spec.inputs.corpus
    ref = snapshot.manifest
    store = LocalArtifacts(root / "artifacts", ref.owner_execution_id)
    manifest = CorpusManifest.model_validate_json(store.read(ref))
    if (
        ref.sha256 != snapshot.digest
        or manifest.snapshot_id != snapshot.snapshot_id
        or manifest.collections != snapshot.collections
        or manifest.embedding != snapshot.embedding
    ):
        raise ValueError("Frozen corpus identity differs")
    for chunk in manifest.chunks:
        store.read(chunk.content)
    data = {
        "chunks": [
            row.model_dump(mode="json", exclude={"chunk_id"}) for row in manifest.chunks
        ],
        "collections": [
            row.model_dump(mode="json", exclude={"digest"})
            for row in manifest.collections
        ],
        "embedding": snapshot.model_dump(mode="json")["embedding"],
    }
    return content_identity(data), [row.chunk_id for row in manifest.chunks]


def _identity(spec):
    value = spec.model_dump(mode="json", exclude={"execution_id", "lineage"})
    value["inputs"].pop("corpus")
    value["inputs"].pop("target")
    return content_identity(value)


def _target(spec, root):
    if spec.inputs.target is None:
        return None
    values, _ = confirmed_targets(
        spec.inputs.target, root=root, snapshot_id=spec.source.snapshot_id
    )
    return values


def _read_draft(origin, root):
    envelope = inspect(origin.execution_id, root=root, missing_ok=True)
    if (
        envelope is None
        or envelope.execution_status != "completed"
        or envelope.failure is not None
        or envelope.manifest.model_dump(mode="json") != origin.manifest
        or not isinstance(envelope.result, RuleResult)
        or envelope.result.outcome != "draft"
        or envelope.result.technical_validation is not None
        or envelope.result.validation_semantics != "semflow.rule-validation/2"
        or not any(
            check.kind == "rule_compile" and check.status == "passed"
            for check in envelope.result.development_checks
        )
        or any(check.status != "passed" for check in envelope.result.development_checks)
    ):
        return None
    # Inspect verifies the receipt; the public decoder checks nested query,
    # module and diagnostics bytes before the new stage is touched.
    read_projection(envelope, root=root)
    return envelope


def reuse_rule(session, binding, stage, audit, spec, *, root):
    if (
        stage.status != "running"
        or audit.status != "completed"
        or not _static_draft(spec)
    ):
        return None
    current_corpus = current_target = None
    for previous, origin in originals(session, stage, audit):
        try:
            if (
                not origin.manifest
                or origin.receipt_execution_id != origin.execution_id
                or binding.resources != origin.resources
                or binding.legacy_source_digest != origin.legacy_source_digest
            ):
                continue
            original = validate_spec(origin.request)
            if not _static_draft(original) or _identity(original) != _identity(spec):
                continue
            if current_corpus is None:
                current_corpus, chunk_ids = _corpus(spec, root)
                current_target = _target(spec, root)
            corpus, original_ids = _corpus(original, root)
            if corpus != current_corpus or _target(original, root) != current_target:
                continue
            result = _read_draft(origin, root)
            if result is None:
                continue
            aliases = {
                f"knowledge/{old}": binding.entity_map[f"knowledge/{new}"]
                for old, new in zip(original_ids, chunk_ids, strict=True)
            }
        except CACHE_MISS as exc:
            logger.info(
                "Rule cache entry %s unavailable (%s)", previous.id, type(exc).__name__
            )
            continue
        from app.research_bridge.rule_projection import project_rule

        binding.entity_map = {**binding.entity_map, **aliases}
        return project_rule(session, binding, result, root=root, reused_from=origin)
    return None
