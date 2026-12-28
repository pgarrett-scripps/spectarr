"""Store the instrument model and acquisition method of each run for search.

The metadata worker reads them from every original file that has none yet.

Revision ID: 0020
Revises: 0019
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("instrument_model", sa.String(255)))
    op.add_column("runs", sa.Column("acquisition_method", sa.String(100)))
    op.create_index("ix_runs_instrument_model", "runs", ["instrument_model"])
    op.create_index("ix_runs_acquisition_method", "runs", ["acquisition_method"])


def downgrade() -> None:
    op.drop_index("ix_runs_acquisition_method", "runs")
    op.drop_index("ix_runs_instrument_model", "runs")
    op.drop_column("runs", "acquisition_method")
    op.drop_column("runs", "instrument_model")
