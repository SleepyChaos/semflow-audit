"""Platform-owned execution binding; absence means historical legacy executor."""

from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel


class ReceiptBinding(SQLModel):
    if TYPE_CHECKING:
        execution_id: UUID
        manifest: dict | None

    @property
    def receipt_execution_id(self) -> UUID:
        # A cache projection has its own platform binding, but the receipt
        # still belongs to the original immutable research execution.
        if self.manifest is not None:
            return UUID(self.manifest["owner_execution_id"])
        return self.execution_id


class ResearchBinding(ReceiptBinding, table=True):
    __tablename__ = "research_binding"
    execution_id: UUID = Field(default_factory=uuid4, primary_key=True)
    stage_id: UUID = Field(
        foreign_key="stage_run.id", ondelete="CASCADE", unique=True, index=True
    )
    # Peer: repair_check_views / repair_projection / repair_integrity.
    # AGENT: /1 retains the historical syntax-slice codec; /2 freezes the full
    # native verification view with explicit legacy/scientific hash conversion.
    # Never reinterpret an already published binding using a different codec.
    executor: str = "semflow-research/1"
    # Peer: requests.freeze_stage -> runtime.execute_bound. AGENT: never rebuild
    # a bound request from current platform defaults; retry creates a new binding.
    request: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    resources: dict = Field(
        default_factory=dict, sa_column=Column(JSON, nullable=False)
    )
    legacy_source_digest: str = ""
    manifest: dict | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    # Peer: projection.project -> API candidate/evidence DTO readers. Keys are
    # research producer UUID/entity UUID, values platform UUIDs scoped to stage.
    # AGENT: change mapping and every nested DTO reference together; never reuse
    # a research UUID as the platform identity or overwrite human decisions.
    entity_map: dict[str, str] = Field(
        default_factory=dict, sa_column=Column(JSON, nullable=False)
    )


class ResearchAuditBinding(ReceiptBinding, table=True):
    """New scan binding; historical unbound audits retain their old executor."""

    __tablename__ = "research_audit_binding"
    execution_id: UUID = Field(default_factory=uuid4, primary_key=True)
    audit_id: UUID = Field(
        foreign_key="audit_run.id", ondelete="CASCADE", unique=True, index=True
    )
    scout_stage_id: UUID | None = Field(
        default=None, foreign_key="stage_run.id", ondelete="SET NULL"
    )
    policy: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    # Peer: archive_cache.plan_archive -> scan_cache / stage_cache / report_cache.
    # Versioned private metadata; a missing plan preserves the legacy cache path.
    archive_cache: dict | None = Field(
        default=None, sa_column=Column(JSON, nullable=True)
    )
    request: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    resources: dict = Field(
        default_factory=dict, sa_column=Column(JSON, nullable=False)
    )
    legacy_source_digest: str = ""
    manifest: dict | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    entity_map: dict[str, str] = Field(
        default_factory=dict, sa_column=Column(JSON, nullable=False)
    )
