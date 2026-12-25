"""Store each file's scan list as one compressed block.

Revision ID: 0018
Revises: 0017
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from spectarr.spectrum_index import COLUMNS, INTEGERS, TEXT, SpectrumIndex, encode

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_TABLE = "spectrum_catalog_entries"
NEW_TABLE = "spectrum_index_blocks"


def convert(connection) -> None:
    catalogs = connection.execute(
        sa.text(
            "SELECT c.id, c.artifact_id, a.parent_artifact_id FROM spectrum_catalogs c "
            "JOIN artifacts a ON a.id = c.artifact_id WHERE c.status = 'ready' "
            "ORDER BY c.created_at"
        )
    ).all()
    catalog_of = {artifact_id: catalog_id for catalog_id, artifact_id, _ in catalogs}
    children: dict[str, list[str]] = {}
    sources = []
    for catalog_id, artifact_id, parent_id in catalogs:
        if parent_id in catalog_of:
            children.setdefault(catalog_of[parent_id], []).append(catalog_id)
        else:
            sources.append(catalog_id)

    pending: list[tuple[str, SpectrumIndex | None]] = [(catalog_id, None) for catalog_id in sources]
    while pending:
        catalog_id, parent = pending.pop()
        rows = connection.execute(
            sa.text(f"SELECT {', '.join(COLUMNS)} FROM {OLD_TABLE} WHERE catalog_id = :id ORDER BY ordinal"),
            {"id": catalog_id},
        ).all()
        data = encode({name: list(values) for name, values in zip(COLUMNS, zip(*rows))} if rows else {"ordinal": []})
        index = SpectrumIndex(data)
        # A converted copy that lists the same scans uses the index of its source file.
        if parent is None or not parent.lists_same_scans(index):
            connection.execute(
                sa.text(f"INSERT INTO {NEW_TABLE} VALUES (:id, 0, :last, :data)"),
                {"id": catalog_id, "last": max(len(rows) - 1, 0), "data": data},
            )
        connection.execute(
            sa.text("UPDATE spectrum_catalogs SET spectrum_count = :count WHERE id = :id"),
            {"id": catalog_id, "count": len(rows)},
        )
        pending.extend((child, index) for child in children.get(catalog_id, []))


def upgrade() -> None:
    connection = op.get_bind()
    tables = set(sa.inspect(connection).get_table_names())
    if NEW_TABLE not in tables:
        op.create_table(
            NEW_TABLE,
            sa.Column("catalog_id", sa.String(length=36), nullable=False),
            sa.Column("first_ordinal", sa.Integer(), nullable=False),
            sa.Column("last_ordinal", sa.Integer(), nullable=False),
            sa.Column("data", sa.LargeBinary(), nullable=False),
            sa.PrimaryKeyConstraint("catalog_id", "first_ordinal"),
            sa.ForeignKeyConstraint(["catalog_id"], ["spectrum_catalogs.id"], ondelete="CASCADE"),
        )
    if OLD_TABLE in tables:
        # Start again if an earlier attempt was interrupted.
        connection.execute(sa.text(f"DELETE FROM {NEW_TABLE}"))
        convert(connection)
        # Debian's SQLite overwrites deleted pages with zeros, which would write the whole old table to the log.
        connection.execute(sa.text("PRAGMA secure_delete = OFF"))
        op.drop_table(OLD_TABLE)


def downgrade() -> None:
    # The scan lists do not convert back. Files need indexing again.
    op.drop_table(NEW_TABLE)
    op.get_bind().execute(sa.text("DELETE FROM spectrum_catalogs"))
    required = {"ordinal", "ms_level_index", "ms_level"}
    op.create_table(
        OLD_TABLE,
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("catalog_id", sa.String(length=36), nullable=False, index=True),
        *(
            sa.Column(
                name,
                sa.Integer() if name in INTEGERS else sa.String(length=2048) if name in TEXT else sa.Float(),
                nullable=name not in required,
            )
            for name in COLUMNS
        ),
        sa.ForeignKeyConstraint(["catalog_id"], ["spectrum_catalogs.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("catalog_id", "ordinal", name="uq_spectrum_catalog_ordinal"),
    )
