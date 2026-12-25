"""Queue re-indexing for files that older readers indexed wrongly.

OpenMassSpec stored wrong MS levels for some vendor files, and the MGF reader
stored empty indexes for gzip-compressed files. This also shrinks the extraction
copy kept on each artifact and moves unfinished conversion jobs to the recipe
revision that migration 0015 created.

Revision ID: 0017
Revises: 0016
"""

from collections.abc import Sequence
from datetime import datetime, timezone
import hashlib
import json
from uuid import uuid4

import sqlalchemy as sa
from alembic import op


revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_KEYS = frozenset({"recipe_fingerprint", "recipe_revision", "recipe_snapshot", "force_nonce"})

jobs = sa.table(
    "jobs",
    sa.column("id", sa.String),
    sa.column("kind", sa.String),
    sa.column("state", sa.String),
    sa.column("input_artifact_id", sa.String),
    sa.column("recipe_id", sa.String),
    sa.column("progress", sa.Float),
    sa.column("attempts", sa.Integer),
    sa.column("max_attempts", sa.Integer),
    sa.column("parameters", sa.JSON),
    sa.column("idempotency_key", sa.String),
    sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value


def summarize_payload(payload: dict) -> dict:
    summary = {}
    for key, value in payload.items():
        if len(json.dumps(value)) <= 2_000:
            summary[key] = value
        else:
            summary[key] = summarize_payload(value) if isinstance(value, dict) else None
    return summary


def queue_reindexing(connection) -> None:
    artifacts = connection.execute(
        sa.text(
            "SELECT DISTINCT a.id, a.sha256 FROM artifacts a JOIN spectrum_catalogs c ON c.artifact_id = a.id "
            "WHERE a.state = 'ready' AND c.status = 'ready' "
            "AND (c.extractor = 'openmassspec' OR (c.extractor = 'spectarr-mgf' AND c.spectrum_count = 0))"
        )
    ).all()
    now = datetime.now(timezone.utc)
    for artifact_id, sha256 in artifacts:
        connection.execute(
            jobs.insert().values(
                id=str(uuid4()),
                kind="extract_metadata",
                state="queued",
                input_artifact_id=artifact_id,
                progress=0.0,
                attempts=0,
                max_attempts=3,
                parameters={"kind": "extract_metadata", "schema_version": "1.0"},
                idempotency_key=hashlib.sha256(f"reindex-0017:{artifact_id}:{sha256}".encode()).hexdigest(),
                created_at=now,
                updated_at=now,
            )
        )


def shrink_artifact_metadata(connection) -> None:
    # Read one row at a time, because each can hold a large extraction.
    for artifact_id in connection.execute(sa.text("SELECT id FROM artifacts")).scalars().all():
        metadata = decoded(
            connection.execute(
                sa.text("SELECT metadata_json FROM artifacts WHERE id = :id"), {"id": artifact_id}
            ).scalar_one()
        )
        latest = (metadata or {}).get("latest_extraction")
        if not isinstance(latest, dict):
            continue
        summary = summarize_payload(latest)
        if summary != latest:
            connection.execute(
                sa.text("UPDATE artifacts SET metadata_json = :metadata WHERE id = :id"),
                {"id": artifact_id, "metadata": json.dumps({**metadata, "latest_extraction": summary})},
            )


def refresh_conversion_jobs(connection) -> None:
    rows = connection.execute(
        sa.text(
            "SELECT j.id, j.parameters AS job_parameters, a.sha256, r.name, r.revision, r.converter, "
            "r.converter_version, r.output_format, r.parameters "
            "FROM jobs j JOIN artifacts a ON a.id = j.input_artifact_id "
            "JOIN conversion_recipes r ON r.id = j.recipe_id "
            "WHERE j.kind = 'convert' AND j.state <> 'succeeded'"
        )
    ).mappings().all()
    for row in rows:
        stored = decoded(row["job_parameters"]) or {}
        snapshot = stored.get("recipe_snapshot")
        if not isinstance(snapshot, dict) or snapshot.get("converter") == "rawbridge":
            continue
        overrides = {key: value for key, value in stored.items() if key not in JOB_KEYS}
        recipe = {
            "converter": row["converter"],
            "converter_version": row["converter_version"],
            "output_format": row["output_format"],
            "parameters": decoded(row["parameters"]),
        }
        canonical = json.dumps(
            {"source_sha256": row["sha256"], **recipe, "overrides": overrides},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        refreshed = {
            **stored,
            "recipe_fingerprint": hashlib.sha256(canonical.encode()).hexdigest(),
            "recipe_revision": row["revision"],
            "recipe_snapshot": {**snapshot, "name": row["name"], "revision": row["revision"], **recipe},
        }
        connection.execute(jobs.update().where(jobs.c.id == row["id"]).values(parameters=refreshed))


def upgrade() -> None:
    connection = op.get_bind()
    queue_reindexing(connection)
    shrink_artifact_metadata(connection)
    refresh_conversion_jobs(connection)


def downgrade() -> None:
    # The removed copies still exist in extraction_results, and the new jobs are harmless.
    pass
