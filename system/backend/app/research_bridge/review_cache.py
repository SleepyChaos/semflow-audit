"""Reuse completed source-only review receipts within one owner and snapshot."""

import json
import logging
from hashlib import file_digest
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from semflow_contracts.bundles import (
    CandidateBundle,
    EvidenceBundle,
    StaticFindingBundle,
)
from semflow_contracts.common import BundleRef
from semflow_contracts.runs import ReviewSpec, validate_spec
from semflow_research.public.artifacts import LocalArtifacts
from semflow_research.public.discovery_results import read_result
from semflow_research.public.runs import inspect

from app.research_bridge.projection import project
from app.research_bridge.stage_cache import (
    CACHE_MISS,
    content_identity,
    originals,
    read_cache_bundle,
)

logger = logging.getLogger(__name__)


def _request_identity(spec):
    value = spec.model_dump(mode="json", exclude={"execution_id", "lineage"})
    for name in ("targets", "evidence", "source_execution_ids"):
        value["inputs"].pop(name)
    if value["inputs"]["baseline"] is not None:
        # Review uses the frozen findings and relative source locations.
        # The extractor's absolute upload path can differ across equal trees.
        value["inputs"]["baseline"].pop("original_source_root")
        value["inputs"]["baseline"].pop("database")
    return _scope_identity(value, str(spec.source.snapshot_id))


def _scope_identity(value, snapshot_id):
    """Ignore only the envelope identity of an independently captured equal tree."""

    def normalize(item):
        if isinstance(item, dict):
            return {
                key: normalize(part)
                for key, part in item.items()
                if not (key == "snapshot_id" and part == snapshot_id)
            }
        if isinstance(item, list):
            return [normalize(part) for part in item]
        return item

    return normalize(content_identity(value))


def _read(root, ref):
    return LocalArtifacts(root / "artifacts", ref.owner_execution_id).read(ref)


def _database_contents(root, archive):
    with ZipFile(BytesIO(_read(root, archive))) as database:
        contents = {}
        for entry in database.infolist():
            if entry.is_dir():
                continue
            if entry.filename in contents:
                raise ValueError("Frozen CodeQL archive repeats a database file")
            with database.open(entry) as stream:
                contents[entry.filename] = file_digest(stream, "sha256").hexdigest()
        return contents


def _same_database(current, previous, root):
    if current is None or previous is None:
        return current is previous
    first, second = current.database, previous.database
    # Different ZIP timestamps can wrap the same immutable database files.
    return first.sha256 == second.sha256 or _database_contents(
        root, first
    ) == _database_contents(root, second)


def _targets(spec, root):
    inputs = spec.inputs
    snapshot = spec.source.snapshot_id
    records = read_cache_bundle(root, inputs.targets, CandidateBundle, snapshot)
    evidence = {
        row.evidence_id: row
        for row in read_cache_bundle(root, inputs.evidence, EvidenceBundle, snapshot)
    }
    findings = {}
    values = []
    for row in records:
        value = row.model_dump(
            mode="json",
            exclude={
                "execution_id",
                "candidate_id",
                "evidence_refs",
                "static_finding_ref",
                "context",
            },
        )
        proof = []
        for ref in row.evidence_refs:
            entry = evidence[ref.entity_id]
            if (
                ref.bundle != inputs.evidence.artifact
                or ref.execution_id != entry.execution_id
            ):
                raise ValueError("Source review evidence is outside its frozen bundle")
            _read(root, entry.content)
            proof.append(
                entry.model_dump(mode="json", exclude={"evidence_id", "execution_id"})
            )
        static = row.static_finding_ref
        if static:
            if static.bundle not in findings:
                findings[static.bundle] = {
                    item.finding_id: item
                    for item in read_cache_bundle(
                        root,
                        BundleRef(artifact=static.bundle),
                        StaticFindingBundle,
                        snapshot,
                    )
                }
            finding = findings[static.bundle][static.entity_id]
            if finding.execution_id != static.execution_id:
                raise ValueError(
                    "Source review finding does not match its frozen producer"
                )
            value["finding"] = finding.model_dump(
                mode="json", exclude={"execution_id", "finding_id"}
            )
        if row.context:
            hypothesis = json.loads(_read(root, row.context))
            if hypothesis.pop("candidate_id") != str(
                row.candidate_id
            ) or hypothesis.pop("evidence_ids") != [
                str(ref.entity_id) for ref in row.evidence_refs
            ]:
                raise ValueError("Source hypothesis does not match its frozen target")
            value["hypothesis"] = hypothesis
        values.append(_scope_identity({**value, "proof": proof}, str(snapshot)))
    return records, values


def _links(current, previous, entity_map):
    links = {}
    for before, after in zip(previous, current, strict=True):
        if before.origin == "scout":
            links[f"{before.execution_id}/{before.candidate_id}"] = entity_map[
                f"{after.execution_id}/{after.candidate_id}"
            ]
    return links


def reuse_review(session, binding, stage, audit, spec, *, root):
    if (
        stage.status != "running"
        or stage.prompt_version != "13"
        or audit.status != "completed"
        or not isinstance(spec, ReviewSpec)
    ):
        return None
    current, material = _targets(spec, root)
    if not current:
        return None
    identity = _request_identity(spec)
    for previous, origin in originals(session, stage, audit):
        if (
            previous.prompt_version != stage.prompt_version
            or origin.resources != binding.resources
        ):
            continue
        try:
            if origin.receipt_execution_id != origin.execution_id:
                continue
            older = validate_spec(origin.request)
            if (
                not isinstance(older, ReviewSpec)
                or _request_identity(older) != identity
            ):
                continue
            prior, frozen = _targets(older, root)
            if frozen != material:
                continue
            if not _same_database(spec.inputs.baseline, older.inputs.baseline, root):
                continue
            result = inspect(origin.execution_id, root=root, missing_ok=True)
            if (
                result is None
                or result.execution_status != "completed"
                or result.result is None
                or result.manifest.model_dump(mode="json") != origin.manifest
            ):
                continue
            view = read_result(origin.execution_id, root=root)
            if (
                view.trace is None
                or view.trace.state.get("coverage_status") != "completed"
            ):
                continue
            links = _links(current, prior, binding.entity_map)
            with session.begin_nested():
                binding.entity_map = links
                projected = project(
                    session,
                    binding,
                    result,
                    root=root,
                    commit=False,
                    reused_from=origin,
                )
            session.commit()
            session.refresh(projected)
            return projected
        except CACHE_MISS + (BadZipFile,) as exc:
            logger.info("Source review receipt unavailable (%s)", type(exc).__name__)
    return None
