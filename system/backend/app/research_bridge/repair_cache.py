"""Reuse the checked output of a native, syntax-validated repair."""

import logging

from semflow_contracts.repair import RepairResult
from semflow_contracts.runs import RepairGenerateSpec, validate_spec
from semflow_research.public.repair_results import read_projection
from semflow_research.public.runs import inspect

from app.domain.audit import AuditError
from app.research_bridge.stage_cache import (
    CACHE_MISS,
    confirmed_targets,
    content_identity,
    originals,
)

logger = logging.getLogger(__name__)


def _static_checks(spec):
    if not isinstance(spec, RepairGenerateSpec):
        return False
    plan = spec.inputs.validation_plan
    return (
        spec.inputs.engine == "native"
        and spec.inputs.suite is None
        and plan.syntax
        and not (plan.before_after or plan.project_tests)
    )


def _identity(spec):
    value = spec.model_dump(mode="json", exclude={"execution_id", "lineage"})
    value["inputs"].pop("targets")
    return content_identity(value)


def equivalent(binding, origin, *, root):
    current = validate_spec(binding.request)
    previous = validate_spec(origin.request)
    if (
        not _static_checks(current)
        or not _static_checks(previous)
        or current.source != previous.source
        or binding.resources != origin.resources
        or _identity(current) != _identity(previous)
    ):
        return None
    current_values, current_refs = confirmed_targets(
        current.inputs.targets, root=root, snapshot_id=current.source.snapshot_id
    )
    original_values, origin_refs = confirmed_targets(
        previous.inputs.targets, root=root, snapshot_id=previous.source.snapshot_id
    )
    if current_values != original_values:
        return None
    return dict(zip(origin_refs, current_refs, strict=True))


def cached_targets(binding, origin, result, requested, *, root):
    aliases = equivalent(binding, origin, root=root)
    if aliases is None:
        raise AuditError("缓存补丁目标或当前确认已变化", code="integrity_error")
    targets, mapping = [], {}
    for ref in result.target_refs:
        current = aliases.get(ref)
        if current is None:
            raise AuditError("缓存补丁与已验证目标不一致", code="identity_mismatch")
        mapped = binding.entity_map.get(f"{current.execution_id}/{current.entity_id}")
        if mapped is None:
            raise AuditError("缓存补丁目标未映射到当前任务", code="identity_mismatch")
        mapping[f"{ref.execution_id}/{ref.entity_id}"] = mapped
        targets.append(mapped)
    if len(set(targets)) != len(targets) or set(targets) != set(requested):
        raise AuditError("缓存补丁目标范围变化", code="identity_mismatch")
    return targets, mapping


def reuse_repair(session, binding, stage, audit, spec, *, root):
    if (
        stage.status != "running"
        or audit.status != "completed"
        or not _static_checks(spec)
    ):
        return None
    for previous, origin in originals(session, stage, audit):
        try:
            if (
                not origin.manifest
                or origin.receipt_execution_id != origin.execution_id
                or origin.legacy_source_digest != binding.legacy_source_digest
                or equivalent(binding, origin, root=root) is None
            ):
                continue
            result = inspect(origin.execution_id, root=root, missing_ok=True)
            if (
                result is None
                or result.execution_status != "completed"
                or result.failure is not None
                or result.manifest.model_dump(mode="json") != origin.manifest
                or not isinstance(result.result, RepairResult)
                or result.result.outcome != "checks_passed"
                or "syntax" not in {check.kind for check in result.result.checks}
                or any(
                    check.kind
                    not in {
                        "syntax",
                        "patch_application",
                        "semantic_consistency",
                        "rescan",
                    }
                    for check in result.result.checks
                )
            ):
                continue
            read_projection(result.result, root=root)
        except CACHE_MISS as exc:
            logger.info(
                "Repair cache entry %s unavailable (%s)",
                previous.id,
                type(exc).__name__,
            )
            continue
        from app.research_bridge.repair_projection import project_repair

        return project_repair(session, binding, result, root=root, reused_from=origin)
    return None
