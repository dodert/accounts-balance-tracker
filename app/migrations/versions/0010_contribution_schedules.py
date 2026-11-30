"""Recurring contributions (#208): the schedules, and the link from each contribution they make

Revision ID: 0010
Revises: 0009
"""
import warnings

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "contribution_schedules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Numeric(16, 4), nullable=False),
        sa.Column("frequency", sa.Enum("weekly", "monthly", "quarterly", "yearly", name="frequency",
                                       native_enum=False, length=10), nullable=False),
        sa.Column("day", sa.Integer(), nullable=False),
        sa.Column("start", sa.Date(), nullable=False),
        sa.Column("end", sa.Date(), nullable=True),
        sa.Column("note", sa.String(300), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_contribution_schedules_account_id", "contribution_schedules", ["account_id"])
    # The contributions table is rebuilt with the new column (copied whole: every existing contribution stays, not
    # linked to any schedule; upgrade_database turns the foreign keys off meanwhile and checks them after)
    with warnings.catch_warnings():
        # Reflecting it also reads `accounts`, whose expression index (0002) SQLAlchemy can't reflect: it stays as it is
        warnings.filterwarnings("ignore", "Skipped unsupported reflection of expression-based index")
        with op.batch_alter_table("contributions", recreate="always") as batch:
            batch.add_column(sa.Column("schedule_id", sa.Integer(), nullable=True))
            batch.create_foreign_key("fk_contributions_schedule_id", "contribution_schedules", ["schedule_id"], ["id"],
                                     ondelete="CASCADE")
            batch.create_unique_constraint("uq_contribution_schedule_date", ["schedule_id", "date"])


def downgrade() -> None:
    with op.batch_alter_table("contributions", recreate="always") as batch:
        batch.drop_constraint("uq_contribution_schedule_date", type_="unique")
        batch.drop_constraint("fk_contributions_schedule_id", type_="foreignkey")
        batch.drop_column("schedule_id")
    op.drop_index("ix_contribution_schedules_account_id", "contribution_schedules")
    op.drop_table("contribution_schedules")
