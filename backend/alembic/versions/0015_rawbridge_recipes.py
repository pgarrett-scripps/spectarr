"""Move stored conversion recipes to rawbridge.

Revision ID: 0015
Revises: 0014
"""

from collections.abc import Sequence
import json

import sqlalchemy as sa
from alembic import op


revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SUPPORTED_PARAMETERS = frozenset(
    {"preset", "filters", "mz_precision", "intensity_precision", "compression", "indexed"}
)


def rawbridge_parameters(parameters: dict) -> dict:
    migrated = {key: value for key, value in parameters.items() if key in SUPPORTED_PARAMETERS}
    if parameters.get("stored_centroids"):
        migrated["filters"] = [
            {"kind": "peak_picking", "algorithm": "vendor", "ms_levels": [1, 2]},
            *(migrated.get("filters") or []),
        ]
    return migrated


def upgrade() -> None:
    connection = op.get_bind()
    recipes = connection.execute(
        sa.text("SELECT id, parameters FROM conversion_recipes WHERE converter <> 'rawbridge'")
    ).mappings().all()
    for recipe in recipes:
        stored = recipe["parameters"]
        parameters = json.loads(stored) if isinstance(stored, str) else stored
        # A new revision keeps outputs made by the old converter distinguishable.
        connection.execute(
            sa.text(
                "UPDATE conversion_recipes SET converter = 'rawbridge', converter_version = NULL, "
                "parameters = :parameters, revision = revision + 1 WHERE id = :id"
            ),
            {"id": recipe["id"], "parameters": json.dumps(rawbridge_parameters(parameters or {}))},
        )


def downgrade() -> None:
    op.execute("UPDATE conversion_recipes SET converter = 'msconvert' WHERE converter = 'rawbridge'")
