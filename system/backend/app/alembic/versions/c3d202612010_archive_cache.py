"""Store the private ZIP identity and pinned historical audit receipt plan."""

import sqlalchemy as sa
from alembic import op

revision = "c3d202612010"
down_revision = "c2d202611110"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("research_audit_binding", sa.Column("archive_cache", sa.JSON()))


def downgrade():
    op.drop_column("research_audit_binding", "archive_cache")
