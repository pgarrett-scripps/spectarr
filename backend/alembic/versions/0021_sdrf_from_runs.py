"""Keep SDRF values only on runs and samples.

The separate SDRF table of each project is folded into its runs and samples. A table that came from a file is
also kept as an import, so its rows without a file can still fill in runs that arrive later.

Revision ID: 0021
Revises: 0020
"""

import json
from collections.abc import Sequence
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWN_COLUMNS = {"source name", "comment[label]", "comment[data file]", "comment[associated data file]"}
PADDING = {"", "not available", "not applicable"}


def group(columns: list[str], values: list[str]) -> dict[str, str | list[str]]:
    cells: dict[str, list[str]] = {}
    for column, value in zip(columns, values):
        if value and (value != "not available" or column not in OWN_COLUMNS):
            cells.setdefault(column.casefold().strip(), []).append(value)
    found = {
        column: ([item for item in items if item not in PADDING] or items[:1]) if len(items) > 1 else items
        for column, items in cells.items()
    }
    return {column: items[0] if len(items) == 1 else items for column, items in found.items()}


def upgrade() -> None:
    op.create_table(
        "sdrf_imports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("experiment_id", sa.String(36), sa.ForeignKey("experiments.id", ondelete="CASCADE")),
        sa.Column("filename", sa.String(1024), nullable=False),
        sa.Column("columns", sa.JSON(), nullable=False),
        sa.Column("rows", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sdrf_imports_project_id", "sdrf_imports", ["project_id"])
    op.create_index("ix_sdrf_imports_experiment_id", "sdrf_imports", ["experiment_id"])
    op.add_column("projects", sa.Column("sdrf_checks", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))

    connection = op.get_bind()
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")

    def update(table: str, identifier: str, change) -> None:
        text = connection.execute(sa.text(f"SELECT metadata_json FROM {table} WHERE id = :id"), {"id": identifier}).scalar()
        if text is not None:
            connection.execute(
                sa.text(f"UPDATE {table} SET metadata_json = :value WHERE id = :id"),
                {"id": identifier, "value": json.dumps(change(json.loads(text)))},
            )

    documents = connection.execute(sa.text("SELECT id, project_id, columns, source_filename FROM sdrf_documents")).all()
    for document_id, project_id, columns_text, filename in documents:
        columns = json.loads(columns_text)
        rows = connection.execute(
            sa.text('SELECT "values", run_id, sample_id FROM sdrf_rows WHERE document_id = :id ORDER BY position DESC'),
            {"id": document_id},
        ).all()
        # From the last row to the first, so the first row of a run or sample decides.
        for values_text, run_id, sample_id in rows:
            cells = group(columns, json.loads(values_text))
            about_sample = {key: value for key, value in cells.items() if key.startswith("characteristics[") and value != "not available"}
            about_run = {
                key: value for key, value in cells.items()
                if key not in OWN_COLUMNS and not key.startswith(("characteristics[", "factor value["))
                and (key != "assay name" or value != "not available")
            }
            factors = {key: value for key, value in cells.items() if key.startswith("factor value[")}
            if run_id:
                update("runs", run_id, lambda old: {**old, "sdrf": {**old.get("sdrf", {}), **about_run}})
            if sample_id:
                update("samples", sample_id, lambda old: {**old, **about_sample})
            if run_id and sample_id and factors:
                position = columns.index("comment[label]") if "comment[label]" in columns else None
                label = json.loads(values_text)[position] if position is not None else ""
                links = connection.execute(
                    sa.text("SELECT id FROM run_samples WHERE run_id = :run AND sample_id = :sample AND label = :label"),
                    {"run": run_id, "sample": sample_id, "label": label or "label free sample"},
                ).scalars().all()
                for link_id in links:
                    update("run_samples", link_id, lambda old: {**old, **factors})
        if any(run_id is None for _, run_id, _ in rows):
            connection.execute(
                sa.text(
                    'INSERT INTO sdrf_imports (id, project_id, filename, "columns", "rows", created_at, updated_at) '
                    "VALUES (:id, :project, :filename, :columns, :rows, :now, :now)"
                ),
                {
                    "id": document_id, "project": project_id, "filename": filename or "samples.sdrf.tsv", "columns": columns_text,
                    "rows": json.dumps([json.loads(values) for values, _, _ in reversed(rows)]), "now": now,
                },
            )
    op.drop_table("sdrf_rows")
    op.drop_table("sdrf_documents")


def downgrade() -> None:
    # The values stay in runs and samples. Older versions can generate their table from them.
    def timestamps() -> list[sa.Column]:
        return [sa.Column(name, sa.DateTime(timezone=True), nullable=False) for name in ("created_at", "updated_at")]

    op.create_table(
        "sdrf_documents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("specification_version", sa.String(32), nullable=False),
        sa.Column("templates", sa.JSON(), nullable=False),
        sa.Column("columns", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("source_filename", sa.String(1024)),
        sa.Column("content_sha256", sa.String(64)),
        sa.Column("validation_engine", sa.String(255)),
        sa.Column("validation_report", sa.JSON(), nullable=False),
        *timestamps(),
    )
    for column in ("project_id", "status", "content_sha256"):
        op.create_index(f"ix_sdrf_documents_{column}", "sdrf_documents", [column])
    op.create_table(
        "sdrf_rows",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("sdrf_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("values", sa.JSON(), nullable=False),
        sa.Column("sample_id", sa.String(36), sa.ForeignKey("samples.id", ondelete="SET NULL")),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id", ondelete="SET NULL")),
        sa.Column("artifact_id", sa.String(36), sa.ForeignKey("artifacts.id", ondelete="SET NULL")),
        *timestamps(),
        sa.UniqueConstraint("document_id", "position", name="uq_sdrf_document_position"),
    )
    for column in ("document_id", "sample_id", "run_id", "artifact_id"):
        op.create_index(f"ix_sdrf_rows_{column}", "sdrf_rows", [column])
    op.drop_column("projects", "sdrf_checks")
    op.drop_table("sdrf_imports")
