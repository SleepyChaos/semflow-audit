"""Cache-only projection of frozen discovery, review, repair and draft rule inputs."""

from sqlalchemy import select

from app.research_bridge.models import ResearchAuditBinding, ResearchBinding
from app.research_bridge.requests import freeze_stage, research_root


def replay_scan(session, audit):
    from app.research_bridge.scan_cache import reuse_scan
    from app.research_bridge.scan_requests import freeze_scan

    binding = session.scalars(
        select(ResearchAuditBinding).where(ResearchAuditBinding.audit_id == audit.id)
    ).one_or_none()
    if binding is None or binding.request or binding.manifest:
        return None
    spec, _ = freeze_scan(binding, audit)
    if reuse_scan(session, binding, audit, spec) is None:
        return None
    session.commit()
    session.refresh(audit)
    return audit


def replay_stage(session, stage, audit):
    binding = session.scalars(
        select(ResearchBinding).where(ResearchBinding.stage_id == stage.id)
    ).one_or_none()
    if binding is None or binding.request or binding.manifest:
        return None
    root = research_root()
    if stage.kind == "review" and stage.prompt_version == "13":
        from app.research_bridge.review_cache import reuse_review

        spec, _ = freeze_stage(binding, stage, audit, session=session)
        return reuse_review(session, binding, stage, audit, spec, root=root)
    if stage.kind == "repair" and (
        stage.inputs.get("engine", "native") == "native"
        and not stage.inputs.get("verification_suite_id")
    ):
        from app.research_bridge.repair_cache import reuse_repair
        from app.research_bridge.repair_requests import freeze_repair

        with session.no_autoflush:
            spec = freeze_repair(binding, stage, audit, session)
        return reuse_repair(session, binding, stage, audit, spec, root=root)
    if stage.kind == "rule" and stage.inputs.get("draft_only") is True:
        from app.research_bridge.rule_cache import reuse_rule
        from app.research_bridge.rule_integrity import verify_confirmation
        from app.research_bridge.rule_requests import freeze_rule

        with session.no_autoflush:
            spec = freeze_rule(binding, stage, audit, session)
        verify_confirmation(session, stage)
        return reuse_rule(session, binding, stage, audit, spec, root=root)
    return None
