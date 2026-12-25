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
    """Return the index of a ready catalog, or the index of its parent file when both list the same scans."""
    own = indexes.get(
        catalog.id,
        lambda: session.scalar(select(SpectrumIndexBlock.data).where(SpectrumIndexBlock.catalog_id == catalog.id)),
    )
    if own is not None:
        return own
    shared = parent_index(session, catalog.artifact_id)
    return shared if shared is not None and shared.count == catalog.spectrum_count else None


def parent_index(session: Session, artifact_id: str) -> SpectrumIndex | None:
    parent_id = session.scalar(select(Artifact.parent_artifact_id).where(Artifact.id == artifact_id))
    parent = ready_catalog(session, parent_id) if parent_id else None
    return load_index(session, parent) if parent else None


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
    """Replace the building blocks with one block, or with none when the parent file lists the same scans."""
    index = SpectrumIndex(data)
    shared = parent_index(session, catalog.artifact_id)
    drop_blocks(session, catalog.id)
    if shared is None or not shared.lists_same_scans(index):
        session.add(
            SpectrumIndexBlock(catalog_id=catalog.id, first_ordinal=0, last_ordinal=max(index.count - 1, 0), data=data)
        )


def drop_copies(session: Session, catalog: SpectrumCatalog) -> None:
    """Remove the indexes of converted files that list the same scans as this source file."""
    index = load_index(session, catalog)
    copies = session.scalars(
        select(SpectrumCatalog)
        .join(Artifact, Artifact.id == SpectrumCatalog.artifact_id)
        .where(
            Artifact.parent_artifact_id == catalog.artifact_id,
            SpectrumCatalog.status == "ready",
            SpectrumCatalog.blocks.any(),
        )
    ).all()
    for copy in copies:
        copied = load_index(session, copy)
        if index is not None and copied is not None and index.lists_same_scans(copied):
            drop_blocks(session, copy.id)
            session.commit()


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
    """Rebuild the indexes that a backup left out."""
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
