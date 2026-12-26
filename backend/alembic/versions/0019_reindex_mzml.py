"""Rebuild the scan lists of mzML files.

0.6.1 showed the source file's values for converted files, and older mzML lists
have no activation type. Startup queues every list marked as missing.

Revision ID: 0019
Revises: 0018
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE spectrum_catalogs SET status = 'missing' WHERE status = 'ready' "
            "AND (extractor = 'spectarr-mzml' OR id NOT IN (SELECT catalog_id FROM spectrum_index_blocks))"
        )
    )


def downgrade() -> None:
    pass
