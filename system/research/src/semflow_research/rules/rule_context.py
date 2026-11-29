"""Algorithm extracted from app.services.rule_context.

Runtime dependencies are passed explicitly; no platform ORM or configuration.
Changes to JSON require checking the corresponding semflow_contracts/wire peer.
"""

"""A lossless code/knowledge view; full provenance stays in immutable artifacts."""
import json

from semflow_research.adapters.codeql.custom import fixed_dependencies
from semflow_research.domain.errors import AuditError
from semflow_research.evidence.context_materials import digest


def compact_rule_context(context):
    result = dict(context)
    result["knowledge"] = [
        {
            **{
                k: row[k]
                for k in (
                    "id",
                    "title",
                    "source",
                    "corpus",
                    "language",
                    "content",
                    "retrieval_slot",
                    "version",
                )
                if k in row
            },
            "provenance": {
                k: value
                for k, value in row.get("provenance", {}).items()
                if k
                in {
                    "api_version",
                    "cwe",
                    "cwe_ids",
                    "license",
                    "commit",
                    "source_sha256",
                    "query_pack",
                    "library_pack",
                }
            },
            "validation": {
                k: value
                for k, value in row.get("provenance", {}).get("validation", {}).items()
                if k in {"status", "kind"}
            }
            if isinstance(row.get("provenance", {}).get("validation"), dict)
            else "API reference",
            "artifact_record_digest": digest(row),
        }
        for row in context["knowledge"]
    ]
    inspection = dict(context["semantic_inspection"])
    inspection.pop("inventory", None)
    result["semantic_inspection"] = inspection
    result["materials_note"] = (
        "Complete evidence/knowledge content is retained. Expanded provenance, dependency lock and verification logs are in rule-materials.json. IDs and hashes bind this model view to that artifact."
    )
    return result


def rule_model_chars(context):
    return len(json.dumps({"untrusted_analysis_material": context}, ensure_ascii=False))


def bound_rule_context(context, max_chars):
    """Fit complete knowledge records while preserving every retrieved role and slot."""
    if rule_model_chars(context) <= max_chars:
        return context

    rows = context["knowledge"]
    previous_ids = set(
        (context.get("previous_candidate") or {}).get("knowledge_ids", [])
    )
    selected = set()
    slots = set()

    # Keep one prior citation for each retrieval role first. A previous
    # candidate may cite several records from the same role, but retaining all
    # of them can crowd out the compiler feedback needed for a retry.
    for row in rows:
        slot = (row["corpus"], tuple(row.get("retrieval_slot") or ()))
        if row["id"] in previous_ids and slot not in slots:
            selected.add(row["id"])
            slots.add(slot)
    for row in rows:
        slot = (row["corpus"], tuple(row.get("retrieval_slot") or ()))
        if slot not in slots:
            selected.add(row["id"])
            slots.add(slot)

    def view(ids):
        visible = [row for row in rows if row["id"] in ids]
        return {
            **context,
            "knowledge": visible,
            "output_contract": {
                **context["output_contract"],
                "knowledge_ids": [row["id"] for row in visible],
            },
            "materials_note": (
                "Retrieved records remain complete in rule-materials.json. Cite only "
                "the displayed knowledge IDs. Exact project evidence is retained."
            ),
        }

    bounded = view(selected)
    if rule_model_chars(bounded) > max_chars:
        raise AuditError(
            "规则必需证据和检索材料超过上下文预算，请缩小目标范围",
            code="context_budget",
        )
    # Restore additional prior citations when they fit, then use any remaining
    # retrieved records in rank order.
    candidates = [
        row for row in rows if row["id"] in previous_ids and row["id"] not in selected
    ] + [row for row in rows if row["id"] not in previous_ids]
    for row in candidates:
        if row["id"] in selected:
            continue
        expanded = view(selected | {row["id"]})
        if rule_model_chars(expanded) <= max_chars:
            selected.add(row["id"])
            bounded = expanded
    return bounded


def build_rule_context(synthesis, state, *, _kernel):
    s = synthesis.service
    if s.execution.method_version in {"6", "7", "8"}:
        from semflow_research.rules.rule_materials import load_rule_materials

        bundle = load_rule_materials(s, state, _kernel=_kernel)
        state = {**state, "knowledge": bundle["knowledge"], "target": bundle["target"]}
    context = {
        "requirement": s.inputs.requirement,
        "strategy": s.inputs.strategy,
        "purpose": s.inputs.purpose,
        "language": s.source_context.language,
        "knowledge": state["knowledge"],
        "confirmed_target": state.get("target"),
        "existing_coverage": {
            "baseline": s.source_context.query_pack,
            "alerts": s.source_context.findings,
            "published_versions": s.source_context.custom_rule_ids,
        },
        "dependencies": fixed_dependencies(s.source_context.language, _kernel=_kernel),
        "compiler_feedback": None,
    }
    if s.execution.method_version in {"6", "7", "8"}:
        context["phase"] = "generate_rule"
        context["output_contract"] = {
            "purpose": s.inputs.purpose,
            "strategies": ["new_query", "extend", "model"],
            "namespace": "audit/ or custom/ (server may assign metadata ID)",
            "knowledge_ids": [row["id"] for row in state["knowledge"]],
        }
        context["semantic_inspection"] = {
            k: v for k, v in bundle["inspection"].items() if k != "inventory"
        }
        target_files = {bundle["target"].get("location", {}).get("file")}
        if s.execution.method_version in {"7", "8"} and (
            not bundle["target"].get("candidate_id")
        ):
            target_files = set(s.inputs.source_paths)
        context["existing_coverage"]["alerts"] = [
            f
            for f in s.source_context.findings
            if any(loc.get("file") in target_files for loc in f.get("locations", []))
        ]
        context["existing_coverage"]["total_alerts"] = len(s.source_context.findings)
        if s.execution.method_version == "8":
            context["source_windows"] = bundle["preparation_context"]["source_windows"]
            context["existing_coverage"] = {
                **bundle["preparation_context"]["existing_coverage"],
                "published_versions": s.source_context.custom_rule_ids,
            }
    full = s.execution.method_version in {
        "3",
        "4",
        "5",
        "6",
        "7",
        "8",
    } and s.experiment.get("full_feedback", True)
    if full:
        context["previous_candidate"] = None
    if state.get("attempt", 0):
        previous = synthesis._pack(state)
        diagnostic = json.loads((previous / "diagnostic.json").read_text())
        context["compiler_feedback"] = (
            diagnostic
            if full
            else diagnostic["message"] + "\n" + diagnostic["log_tail"][-5000:]
        )
        if full:
            context["previous_candidate"] = synthesis._load(state).model_dump(
                mode="json"
            )
        for name in ("development_feedback", "type_feedback"):
            path = previous / f"{name}.json"
            if path.exists():
                value = json.loads(path.read_text())
                context[name] = value
                if name == "type_feedback":
                    feedback = context.get("compiler_feedback")
                    if isinstance(feedback, dict):
                        context["compiler_feedback"] = {
                            **feedback,
                            "structured_diagnostics": value,
                        }
        replay = previous / "project-replay.json"
        if replay.exists():
            context["project_feedback"] = json.loads(replay.read_text())
    if s.execution.method_version in {"7", "8"} and s.experiment.get(
        "compact_context", True
    ):
        context = compact_rule_context(context)
    if (
        s.execution.method_version == "8"
        and state.get("attempt", 0)
        and s.experiment.get("compact_context", True)
    ):
        from semflow_research.rules.rule_feedback import compact_feedback

        context = compact_feedback(context, str(previous.relative_to(s.directory)))
    return context
