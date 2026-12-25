"""Store a small summary beside each extraction payload for run lists.

Revision ID: 0016
Revises: 0015
"""

from collections.abc import Sequence
import json

import sqlalchemy as sa
from alembic import op


revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def summarize_payload(payload: dict) -> dict:
    summary = {}
    for key, value in payload.items():
        if len(json.dumps(value)) <= 2_000:
            summary[key] = value
        else:
            summary[key] = summarize_payload(value) if isinstance(value, dict) else None
    return summary


def upgrade() -> None:
    op.add_column("extraction_results", sa.Column("summary", sa.JSON(), nullable=False, server_default="{}"))
    connection = op.get_bind()
    # Read one payload at a time, because a library can hold gigabytes of them.
    for result_id in connection.execute(sa.text("SELECT id FROM extraction_results")).scalars().all():
        stored = connection.execute(
            sa.text("SELECT payload FROM extraction_results WHERE id = :id"), {"id": result_id}
        ).scalar_one()
        payload = json.loads(stored) if isinstance(stored, str) else stored
        # updated_at decides which result a run shows, so it must not change here.
        connection.execute(
            sa.text("UPDATE extraction_results SET summary = :summary WHERE id = :id"),
            {"id": result_id, "summary": json.dumps(summarize_payload(payload or {}))},
        )


def downgrade() -> None:
    op.drop_column("extraction_results", "summary")
