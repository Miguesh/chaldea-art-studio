"""Persist Craft Essence inventory, briefs and production attempts."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ce_campaigns",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("phase", sa.String(), nullable=False),
        sa.Column("copies", sa.Integer()),
        sa.Column("error", sa.String()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "ce_entries",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("campaign_id", sa.String(), sa.ForeignKey("ce_campaigns.id"), nullable=False),
        sa.Column("region", sa.String(), nullable=False),
        sa.Column("catalog_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.JSON(), nullable=False),
        sa.Column("stage", sa.String(), nullable=False),
        sa.Column("slot", sa.Integer()),
        sa.Column("error", sa.String()),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("campaign_id", "region", "catalog_id"),
    )
    op.create_index("ix_ce_entries_campaign_id", "ce_entries", ["campaign_id"])
    op.create_index("ix_ce_entries_stage", "ce_entries", ["stage"])
    op.create_table(
        "ce_briefs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("entry_id", sa.String(), sa.ForeignKey("ce_entries.id"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("brief", sa.JSON(), nullable=False),
        sa.Column("provenance", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("entry_id", "number"),
    )
    op.create_index("ix_ce_briefs_entry_id", "ce_briefs", ["entry_id"])
    op.create_table(
        "ce_attempts",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("entry_id", sa.String(), sa.ForeignKey("ce_entries.id"), nullable=False),
        sa.Column("brief_id", sa.String(), sa.ForeignKey("ce_briefs.id"), nullable=False),
        sa.Column("job_id", sa.String(), sa.ForeignKey("jobs.id"), nullable=False, unique=True),
        sa.Column("revision_id", sa.String(), sa.ForeignKey("revisions.id")),
        sa.Column("storage", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_ce_attempts_entry_id", "ce_attempts", ["entry_id"])


def downgrade() -> None:
    for table in ("ce_attempts", "ce_briefs", "ce_entries", "ce_campaigns"):
        op.drop_table(table)
