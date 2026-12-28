"""Describe runs by their own values and their dataset instead of samples and project SDRF tables.

Revision ID: 0021
Revises: 0020
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACCESSION = re.compile(r"(?:PXD|JPST|MSV|IPX)\d{6,12}", re.I)
NOTES = {
    "tissue": "characteristics[organism part]",
    "donor": "characteristics[individual]",
    "condition": "factor value[condition]",
}


def upgrade() -> None:
    op.create_table(
        "datasets",
        sa.Column("id", sa.String(100), primary_key=True),
        sa.Column("title", sa.Text()),
        sa.Column("sdrf_choice", sa.String(36), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.Column("error", sa.Text()),
        sa.Column("retry", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "sdrf_files",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("dataset_id", sa.String(100), sa.ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(1024), nullable=False),
        sa.Column("url", sa.String(2048)),
        sa.Column("columns", sa.JSON(), nullable=False),
        sa.Column("rows", sa.JSON(), nullable=False),
        sa.Column("matched_runs", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sdrf_files_dataset_id", "sdrf_files", ["dataset_id"])
    op.add_column("runs", sa.Column("dataset", sa.String(100)))
    op.add_column("runs", sa.Column("given", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("runs", sa.Column("published", sa.JSON()))
    # Filled at the next start.
    op.add_column("runs", sa.Column("about", sa.JSON()))
    op.add_column("runs", sa.Column("search_text", sa.Text()))
    op.create_index("ix_runs_dataset", "runs", ["dataset"])
    carry_notes(op.get_bind())
    op.drop_table("sdrf_rows")
    op.drop_table("sdrf_documents")
    op.drop_table("run_samples")
    with op.batch_alter_table("runs") as batch:
        batch.drop_index("ix_runs_sample_id")
        batch.drop_column("sample_id")
    op.drop_table("samples")
    op.drop_column("remote_imports", "sample_name")


def carry_notes(connection: sa.Connection) -> None:
    """Turn what agents noted when they stored a run into its dataset and values."""
    datasets = set()
    rows = connection.exec_driver_sql(
        "SELECT runs.id, runs.metadata_json, experiments.name, projects.name, "
        "CASE WHEN EXISTS (SELECT 1 FROM artifacts WHERE artifacts.run_id = runs.id AND artifacts.role = 'source' "
        "AND json_extract(artifacts.metadata_json, '$.acquisition.acquired_at') IS NOT NULL) THEN NULL ELSE runs.acquired_at END FROM runs "
        "JOIN experiments ON experiments.id = runs.experiment_id JOIN projects ON projects.id = experiments.project_id"
    ).all()
    for run_id, raw, experiment, project, own_date in rows:
        notes = json.loads(raw or "{}")
        # A folder named after one dataset holds the runs of that dataset.
        named = next((found for text in (experiment, project) if (found := ACCESSION.findall(text))), [])
        dataset = str(notes.get("accession") or (named[0] if len(named) == 1 else "")).strip()
        if ACCESSION.fullmatch(dataset):
            dataset = dataset.upper()
        elif not re.fullmatch(r"[A-Za-z0-9][\w.-]{0,99}", dataset):
            dataset = None
        # A date that the file does not state came from a person or an agent.
        given = {"comment[acquisition date]": str(own_date)[:19].replace(" ", "T")} if own_date else {}
        for name, column in NOTES.items():
            value = notes.get(name)
            if isinstance(value, str) and value and value != "technical_unassigned":
                given[column] = notes.pop(name)
        if dataset:
            datasets.add(dataset)
        connection.exec_driver_sql(
            "UPDATE runs SET dataset = ?, given = ?, metadata_json = ? WHERE id = ?",
            (dataset, json.dumps(given), json.dumps(notes), run_id),
        )
    for dataset in sorted(datasets):
        connection.exec_driver_sql(
            "INSERT INTO datasets (id, sdrf_choice, retry, created_at, updated_at) VALUES (?, 'auto', 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
            (dataset,),
        )


def downgrade() -> None:
    raise NotImplementedError("Spectarr 0.9.0 removed samples, so an older version cannot use this database")
