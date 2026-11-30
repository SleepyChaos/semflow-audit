"""Reuse a published comparison within the same audit and frozen inputs."""

from semflow_contracts.errors import ResearchError
from semflow_contracts.repair import RepairVerifyResult
from semflow_contracts.runs import RepairVerifySpec, validate_spec
from semflow_research.public.runs import inspect
from semflow_research.public.suites import read
from sqlmodel import col, select

from app.adapters.artifacts import ArtifactStore
from app.domain.audit import AuditError
from app.models import get_datetime_utc
from app.persistence.audit_models import AuditRun
from app.persistence.stage_models import StageRun
from app.research_bridge.comparison_projection import result_view
from app.research_bridge.models import ResearchBinding
from app.services.context_materials import save_json
from app.services.repair_comparison import reusable_result


def _same_inputs(current, previous, root):
    if (
        not isinstance(previous, RepairVerifySpec)
        or current.implementation != previous.implementation
        or current.policy != previous.policy
        or current.source != previous.source
        or current.language != previous.language
        or current.inputs.model_dump(exclude={"suite"})
        != previous.inputs.model_dump(exclude={"suite"})
    ):
        return False
    # Imported suites receive an execution-local UUID on every freeze. Compare
    # the actual immutable assertions, image, target refs and other suite data.
    return read(current.inputs.suite, root=root).model_dump(
        exclude={"suite_id"}
    ) == read(previous.inputs.suite, root=root).model_dump(exclude={"suite_id"})


def reuse_comparison(session, stage, spec, *, root):
    if (
        stage.status != "running"
        or session.get(AuditRun, stage.audit_id).status == "cancelled"
    ):
        return None
    identity = stage.inputs["identity"]
    image = spec.inputs.suite.image_digest
    prior = session.exec(
        select(StageRun, ResearchBinding)
        .join(ResearchBinding, ResearchBinding.stage_id == StageRun.id)
        .where(
            StageRun.audit_id == stage.audit_id,
            StageRun.kind == "verification",
            StageRun.status == "completed",
            col(ResearchBinding.manifest).is_not(None),
        )
        .order_by(col(StageRun.created_at).desc())
    )
    for origin, binding in prior:
        if not reusable_result(origin.result, identity, image):
            continue
        try:
            previous = validate_spec(binding.request)
            envelope = inspect(binding.execution_id, root=root, missing_ok=True)
            if (
                envelope is None
                or envelope.execution_status != "completed"
                or not isinstance(envelope.result, RepairVerifyResult)
                or envelope.result.receipt.status != "passed"
                or not _same_inputs(spec, previous, root)
            ):
                continue
            result = result_view(session, binding, origin, envelope, root=root)
        except AuditError, ResearchError, OSError, KeyError, ValueError:
            continue
        if result != origin.result:
            continue
        # This platform stage points at the original published research receipt.
        # Its new binding has no manifest because no new comparison was executed.
        save_json(ArtifactStore().directory(str(stage.id)) / "comparison.json", result)
        stage.status, stage.phase = "completed", "verification_ready"
        stage.result, stage.updated_at = result, get_datetime_utc()
        session.add(stage)
        session.commit()
        session.refresh(stage)
        return stage
    return None
