"""Loans (#232): mortgages become one kind of loan, with an optional APR and the account they are charged to

Revision ID: 0011
Revises: 0010
"""
import warnings

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The mortgages table is rebuilt with the new columns (copied whole: every existing mortgage stays, as a loan of
    # kind `mortgage` with no APR and no account; its prepayments keep pointing to it, upgrade_database turns the
    # foreign keys off meanwhile and checks them after)
    with warnings.catch_warnings():
        # Reflecting it also reads `accounts`, whose expression index (0002) SQLAlchemy can't reflect: it stays as it is
        warnings.filterwarnings("ignore", "Skipped unsupported reflection of expression-based index")
        with op.batch_alter_table("mortgages", recreate="always") as batch:
            batch.add_column(sa.Column("kind", sa.Enum("mortgage", "personal", "car", "other", name="loankind",
                                                       native_enum=False, length=10),
                                       nullable=False, server_default="mortgage"))
            batch.add_column(sa.Column("account_id", sa.Integer(), nullable=True))
            batch.add_column(sa.Column("apr", sa.Numeric(7, 4), nullable=True))
            batch.create_foreign_key("fk_mortgages_account_id", "accounts", ["account_id"], ["id"], ondelete="SET NULL")
            batch.create_index("ix_mortgages_account_id", ["account_id"])


def downgrade() -> None:
    with op.batch_alter_table("mortgages", recreate="always") as batch:
        batch.drop_index("ix_mortgages_account_id")
        batch.drop_constraint("fk_mortgages_account_id", type_="foreignkey")
        batch.drop_column("apr")
        batch.drop_column("account_id")
        batch.drop_column("kind")
