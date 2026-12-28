"""Keep SDRF values only on runs and samples.

The separate SDRF table of each project is folded into its runs and samples. The table is also kept as an
import, so its rows without a file can still fill in runs that arrive later.

Revision ID: 0021
Revises: 0020
"""

import json
import re
from collections.abc import Sequence
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWN_COLUMNS = {"source name", "comment[label]", "comment[data file]", "comment[associated data file]"}
ACCESSION = re.compile(r"(?:RPXD|PXD|JPST|MSV|IPX|PASS)\d{4,}", re.IGNORECASE)
PADDING = {"", "not available", "not applicable"}


def is_sample_column(column: str) -> bool:
    return column.startswith("characteristics[") and column != "characteristics[pooled sample]"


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
        sa.Column("dataset", sa.String(1024), nullable=False),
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
        filename = filename or "samples.sdrf.tsv"
        columns = json.loads(columns_text)
        names = [column.casefold().strip() for column in columns]
        accession = ACCESSION.search(filename)
        table = [
            (json.loads(values), run_id, sample_id)
            for values, run_id, sample_id in connection.execute(
                sa.text('SELECT "values", run_id, sample_id FROM sdrf_rows WHERE document_id = :id ORDER BY position'), {"id": document_id},
            )
        ]
        by_run: dict[str, list[tuple[dict, str | None, str]]] = {}
        about_samples: dict[str, dict] = {}
        for values, run_id, sample_id in table:
            cells = group(columns, values)
            if sample_id:
                found = about_samples.setdefault(sample_id, {})
                for key, value in cells.items():
                    if is_sample_column(key) and value != "not available":
                        found.setdefault(key, value)
                # Imports from PRIDE noted the dataset of each run. One old table could hold several datasets.
                noted = connection.execute(sa.text("SELECT json_extract(metadata_json, '$.accession') FROM runs WHERE id = :id"), {"id": run_id}).scalar()
                dataset = cells.get("comment[proteomexchange accession number]")
                dataset = dataset if isinstance(dataset, str) and dataset not in PADDING else noted
                dataset = dataset or (accession.group().upper() if accession else None)
                if dataset and "source name" in names:
                    found.setdefault("sdrf_name", values[names.index("source name")])
                    found.setdefault("sdrf_dataset", dataset)
            if run_id:
                label = values[names.index("comment[label]")] if "comment[label]" in names else ""
                by_run.setdefault(run_id, []).append((cells, sample_id, label or "label free sample"))
        for sample_id, found in about_samples.items():
            update("samples", sample_id, lambda old: {**old, **found})
        for run_id, rows in by_run.items():
            about = [
                {
                    key: value for key, value in cells.items()
                    if key not in OWN_COLUMNS and not is_sample_column(key) and (key != "assay name" or value != "not available")
                }
                for cells, _, _ in rows
            ]
            # A value that all samples of a run share belongs to the run. The others belong to one sample in the run.
            shared = {
                key: value for key, value in about[0].items()
                if not key.startswith(("factor value[", "characteristics[")) and all(item.get(key) == value for item in about)
            }
            update("runs", run_id, lambda old: {**old, "sdrf": {**{
                key: value for key, value in old.get("sdrf", {}).items() if not any(key in item for item in about)
            }, **shared}})
            for item, (_, sample_id, label) in zip(about, rows):
                own = {key: value for key, value in item.items() if key not in shared}
                plain = {key: value for key, value in own.items() if "[" not in key}
                links = connection.execute(
                    sa.text("SELECT id FROM run_samples WHERE run_id = :run AND sample_id = :sample AND label = :label"),
                    {"run": run_id, "sample": sample_id, "label": label},
                ).scalars().all()
                for link_id in links if own else []:
                    update("run_samples", link_id, lambda old: {
                        **old, **{key: value for key, value in own.items() if "[" in key}, **({"sdrf": plain} if plain else {}),
                    })
        if table:
            connection.execute(
                sa.text(
                    'INSERT INTO sdrf_imports (id, project_id, filename, dataset, "columns", "rows", created_at, updated_at) '
                    "VALUES (:id, :project, :filename, :dataset, :columns, :rows, :now, :now)"
                ),
                {
                    "id": document_id, "project": project_id, "filename": filename, "columns": columns_text, "now": now,
                    "dataset": accession.group().upper() if accession else re.sub(r"(\.sdrf)?\.(tsv|txt)$", "", filename),
                    "rows": json.dumps([values for values, _, _ in table]),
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
