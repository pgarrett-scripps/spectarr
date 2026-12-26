from __future__ import annotations

import hashlib
from collections.abc import Iterable

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import Artifact, ArtifactState, Job, JobKind, JobState, SpectrumCatalog, SpectrumIndexBlock
from .spectrum_index import IndexCache, SpectrumIndex, encode, merge

UNUSED = ("building", "failed", "missing")
indexes = IndexCache()


class SpectrumOverlap(ValueError):
    pass


def ready_catalog(session: Session, artifact_id: str) -> SpectrumCatalog | None:
    return session.scalar(
        select(SpectrumCatalog)
        .where(SpectrumCatalog.artifact_id == artifact_id, SpectrumCatalog.status == "ready")
        .order_by(SpectrumCatalog.created_at.desc())
    )


def load_index(session: Session, catalog: SpectrumCatalog) -> SpectrumIndex | None:
    return indexes.get(
        catalog.id,
        lambda: session.scalar(select(SpectrumIndexBlock.data).where(SpectrumIndexBlock.catalog_id == catalog.id)),
    )


def add_entries(session: Session, catalog_id: str, entries: Iterable[dict]) -> None:
    rows = sorted(entries, key=lambda row: row["ordinal"])
    first, last = rows[0]["ordinal"], rows[-1]["ordinal"]
    overlap = session.scalar(
        select(SpectrumIndexBlock.first_ordinal)
        .where(
            SpectrumIndexBlock.catalog_id == catalog_id,
            SpectrumIndexBlock.first_ordinal <= last,
            SpectrumIndexBlock.last_ordinal >= first,
        )
        .limit(1)
    )
    if overlap is not None or len({row["ordinal"] for row in rows}) != len(rows):
        raise SpectrumOverlap
    data = encode({name: [row[name] for row in rows] for name in rows[0]})
    session.add(SpectrumIndexBlock(catalog_id=catalog_id, first_ordinal=first, last_ordinal=last, data=data))


def merged_index(session: Session, catalog_id: str) -> bytes:
    return merge(
        session.scalars(
            select(SpectrumIndexBlock.data)
            .where(SpectrumIndexBlock.catalog_id == catalog_id)
            .order_by(SpectrumIndexBlock.first_ordinal)
        ).all()
    )


def store_index(session: Session, catalog: SpectrumCatalog, data: bytes) -> None:
    """Replace the building blocks with one block."""
    drop_blocks(session, catalog.id)
    last = max(SpectrumIndex(data).count - 1, 0)
    session.add(SpectrumIndexBlock(catalog_id=catalog.id, first_ordinal=0, last_ordinal=last, data=data))


def drop_blocks(session: Session, catalog_id: str) -> None:
    session.execute(
        delete(SpectrumIndexBlock)
        .where(SpectrumIndexBlock.catalog_id == catalog_id)
        .execution_options(synchronize_session=False)
    )


def delete_unused_catalogs(session: Session, artifact_id: str) -> None:
    unused = session.scalars(
        select(SpectrumCatalog.id).where(
            SpectrumCatalog.artifact_id == artifact_id, SpectrumCatalog.status.in_(UNUSED)
        )
    ).all()
    for catalog_id in unused:
        drop_blocks(session, catalog_id)
        session.execute(delete(SpectrumCatalog).where(SpectrumCatalog.id == catalog_id))
    session.commit()


def queue_missing_indexes(session: Session) -> int:
    """Rebuild the indexes that a backup or migration 0019 marked as missing."""
    queued = 0
    missing = session.execute(
        select(SpectrumCatalog.id, SpectrumCatalog.artifact_id)
        .join(Artifact, Artifact.id == SpectrumCatalog.artifact_id)
        .where(SpectrumCatalog.status == "missing", Artifact.state == ArtifactState.READY)
        .order_by(SpectrumCatalog.created_at)
    ).all()
    for catalog_id, artifact_id in missing:
        key = hashlib.sha256(f"restore-index:{catalog_id}".encode()).hexdigest()
        waiting = session.scalar(
            select(Job.id).where(
                (Job.idempotency_key == key)
                | (
                    (Job.input_artifact_id == artifact_id)
                    & (Job.kind == JobKind.EXTRACT_METADATA)
                    & Job.state.in_([JobState.QUEUED, JobState.RUNNING])
                )
            )
        )
        if waiting is None:
            session.add(
                Job(
                    kind=JobKind.EXTRACT_METADATA,
                    input_artifact_id=artifact_id,
                    parameters={"kind": "extract_metadata", "schema_version": "1.0"},
                    idempotency_key=key,
                )
            )
            queued += 1
    session.commit()
    return queued
