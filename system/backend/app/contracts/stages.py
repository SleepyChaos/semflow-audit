from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReviewRequest(StrictModel):
    finding_ids: list[str] = Field(default_factory=list, max_length=50)
    paths: list[str] = Field(default_factory=list, max_length=50)
    discover: bool = True
    max_steps: int = Field(8, ge=1, le=16)
    max_context_chars: int = Field(40000, ge=4000, le=100000)
    include_scout: bool = True
    scout_candidate_ids: list[UUID] = Field(default_factory=list, max_length=200)
    batch_size: int = Field(4, ge=1, le=8)
    max_batches: int = Field(0, ge=0, le=100, description="0 schedules all candidates")
    supplement_insufficient: bool = Field(
        True,
        description="Reassess named local evidence gaps within remaining batch budget",
    )


class DecisionRequest(StrictModel):
    status: Literal["confirmed", "excluded", "pending", "insufficient"]
    reason: str = Field(min_length=10, max_length=4000)
    evidence_ids: list[UUID] = Field(default_factory=list, max_length=40)


class RepairRequest(StrictModel):
    # Interface peers: frontend RepairPanel.start -> research_bridge.repair_requests.
    # AGENT: retain the caller's engine selection; unavailable OpenHands is an
    # explicit failure, never permission to substitute the native algorithm.
    engine: Literal["native", "openhands"] = "native"
    candidate_ids: list[UUID] = Field(min_length=1, max_length=20)
    allowed_paths: list[str] = Field(default_factory=list, max_length=30)
    # Peer: research_bridge.repair_requests -> contracts.PatchScope / EvidenceService.allowed.
    # AGENT: empty readable scope means writable files only; update both mapping
    # and receiving scope enforcement if changing this JSON meaning.
    readable_paths: list[str] = Field(default_factory=list, max_length=60)
    # Peer: repair_requests -> PatchScope. AGENT: the old API authorized up to
    # 30 explicit files; omitting this new field must not impose a one-file method.
    max_changed_files: int = Field(default=30, ge=1, le=30)
    validation_profile: Literal["syntax", "python_pytest", "javascript_test"] = "syntax"
    # Peer: RepairPanel omits this field; stage_lifecycle freezes the resolved
    # boolean before research_bridge.repair_requests receives it.
    # AGENT: explicit overrides and historical frozen booleans take precedence.
    rescan: bool = Field(
        default=True,
        description="When omitted, skip the automatic rescan only if every confirmed target is AI-originated and has no linked CodeQL finding.",
    )
    verification_suite_id: UUID | None = None


class KnowledgeRequest(StrictModel):
    corpus: Literal["reference", "rule_example"] = "reference"
    provenance: dict = Field(default_factory=dict)
    title: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=500)
    language: Literal["python", "javascript", "any"]
    content: str = Field(min_length=30, max_length=100000)


class RuleRequest(StrictModel):
    purpose: Literal["review_anchor", "vulnerability_detector", "framework_model"] = (
        "review_anchor"
    )
    holdout_id: str | None = Field(default=None, max_length=100)
    requirement: str = Field(min_length=10, max_length=5000)
    candidate_id: UUID | None = None
    source_paths: list[str] = Field(default_factory=list, max_length=20)
    strategy: Literal["auto", "model", "extend", "new_query"] = "auto"
    # WIRE-RECV: RuleGenerationForm / rule_requests.freeze_rule.
    # AGENT: true ends after development checks and saves an unpublished
    # artifact. Absent/false preserves the original approval workflow.
    draft_only: bool = False

    @model_validator(mode="after")
    def draft_has_no_release_holdout(self):
        if self.draft_only and self.holdout_id is not None:
            raise ValueError("草稿生成不接受发布用独立验收集")
        return self


class FixtureApproval(StrictModel):
    reason: str = Field(min_length=10, max_length=4000)


class ProjectMatchConfirmation(StrictModel):
    baseline_exclusion_reason: str | None = Field(
        default=None, min_length=10, max_length=4000
    )
    finding_id: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=10, max_length=4000)


class RepairAcceptance(StrictModel):
    comparison_stage_id: UUID | None = None
    test_reviewed: bool = False
    reason: str = Field(min_length=10, max_length=4000)


class ToolCall(StrictModel):
    name: Literal[
        "read_source", "search_source", "callers", "knowledge", "static_query"
    ]
    arguments: dict = Field(default_factory=dict)


class ProposedFinding(StrictModel):
    candidate_id: UUID | None = None
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=10, max_length=5000)
    assessment: Literal["supported", "excluded", "pending", "insufficient"]
    evidence_ids: list[UUID] = Field(default_factory=list, max_length=30)
    related_target: str | None = None
    weakness: str = Field(default="unknown", pattern=r"^(unknown|CWE-[0-9]+)$")
    primary_location: dict | None = None


class ReviewResponse(StrictModel):
    action: Literal["tool", "final"]
    tool: ToolCall | None = None
    findings: list[ProposedFinding] = Field(default_factory=list, max_length=50)
    summary: str = Field(default="", max_length=5000)


class ProposedChange(StrictModel):
    file: str = Field(min_length=1, max_length=300)
    old_text: str = Field(min_length=1, max_length=50000)
    new_text: str = Field(max_length=50000)
    reason: str = Field(min_length=10, max_length=2000)


class RepairResponse(StrictModel):
    changes: list[ProposedChange] = Field(min_length=1, max_length=8)
    summary: str = Field(min_length=10, max_length=5000)


class TestFixture(StrictModel):
    files: dict[str, str]
    expected: list[dict] = Field(default_factory=list)


class RuleResponse(StrictModel):
    purpose: Literal["review_anchor", "vulnerability_detector", "framework_model"] = (
        "review_anchor"
    )
    title: str = Field(min_length=1, max_length=200)
    strategy: Literal["model", "extend", "new_query"]
    coverage_analysis: str = Field(min_length=10, max_length=5000)
    query: str = Field(min_length=20, max_length=50000)
    modules: dict[str, str] = Field(default_factory=dict)
    knowledge_ids: list[UUID] = Field(min_length=1, max_length=20)
    positive: TestFixture
    negative: TestFixture


class RuleResponseV6(RuleResponse):
    purpose: Literal["review_anchor", "vulnerability_detector", "framework_model"]
