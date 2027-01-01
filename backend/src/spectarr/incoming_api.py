"""Import files that were copied straight to the storage server."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from .api import (
    SessionDep,
    SettingsDep,
    StorageDep,
    checked_description,
    create_artifact_record,
    create_run,
    fetch_or_404,
    import_record_id,
    infer_format,
)
from .auth import require_visible
from .locking import file_lock
from .models import Artifact, ArtifactRole, ArtifactState, Experiment, Run
from .schemas import ArtifactRead, RunCreate
from .sciex import require_sciex_source
from .storage import LocalArtifactStorage, source_signature

router = APIRouter()
logger = logging.getLogger(__name__)


class IncomingRead(BaseModel):
    server_path: str = Field(description="Incoming folder on the API server, possibly inside a container")
    rsync_incoming: str | None = Field(description="rsync location of the incoming folder")
    rsync_library: str | None = Field(description="rsync location of the library")


class IncomingImport(BaseModel):
    path: str = Field(min_length=1, max_length=4096, description="File or vendor folder, relative to the incoming folder")
    experiment_id: str
    run_name: str | None = Field(default=None, min_length=1, max_length=255, description="Defaults to the file name without its extension")
    dataset: str | None = Field(default=None, max_length=100, description="Where the file was published, for example PXD000001")
    values: dict[str, str] = Field(default_factory=dict, description="What is known about the run, for example organism and tissue")
    format: str | None = Field(default=None, max_length=32)
    expected_bytes: int | None = Field(default=None, ge=0)
    expected_files: int | None = Field(default=None, ge=1)


@router.get("/incoming", response_model=IncomingRead, tags=["artifacts"])
def incoming_folder(settings: SettingsDep) -> IncomingRead:
    return IncomingRead(
        server_path=str(settings.incoming_folder),
        rsync_incoming=settings.rsync_incoming,
        rsync_library=settings.rsync_library,
    )


@router.post(
    "/incoming/import", response_model=ArtifactRead, status_code=status.HTTP_201_CREATED, tags=["artifacts"]
)
def import_incoming(
    payload: IncomingImport,
    request: Request,
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    idempotency_key: Annotated[UUID | None, Header()] = None,
) -> Artifact:
    """Move a file from the incoming folder into the library as a new run.

    An original that the experiment already has, under any name, is not added again. Its run stays as it is.
    The data is read once for its checksum and never copied when both folders share a file system.
    """
    require_visible(session, request.state.principal, Experiment, [payload.experiment_id], write=True)
    fetch_or_404(session, Experiment, payload.experiment_id)
    root = settings.incoming_folder.resolve()
    source = incoming_path(payload.path, root)
    # Refuse a wrong value before a large file is read.
    checked_description(payload.dataset, payload.values)
    key = idempotency_key or uuid4()
    artifact_id = import_record_id(request, key, "incoming")
    # Release the database while a large file is being read.
    session.commit()
    try:
        with file_lock(incoming_lock(storage.staging, source), exclusive=True):
            existing = session.get(Artifact, artifact_id)
            if existing is not None:
                if existing.run.experiment_id != payload.experiment_id or existing.original_filename != source.name:
                    raise HTTPException(status.HTTP_409_CONFLICT, "Import key already belongs to a different file")
                if source.exists():
                    remove_imported(storage, source, root, existing.storage_key)
                return existing
            session.commit()
            require_complete(source, payload)
            if source.is_file() and source.suffix.lower() == ".wiff":
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    f"Put {source.name} and {source.name}.scan in a folder named {source.name}, and import that folder",
                )
            try:
                require_sciex_source(source)
                stored = storage.ingest_path(source, link=True)
            except (OSError, ValueError) as error:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
            same = session.scalar(
                select(Artifact).join(Artifact.run).where(
                    Run.experiment_id == payload.experiment_id,
                    Artifact.sha256 == stored.sha256,
                    Artifact.role == ArtifactRole.SOURCE,
                    Artifact.state == ArtifactState.READY,
                ).order_by(Artifact.created_at)
            )
            if same is not None:
                remove_imported(storage, source, root, same.storage_key)
                return same
            run = create_run(
                RunCreate(
                    experiment_id=payload.experiment_id, name=payload.run_name or default_run_name(source),
                    dataset=payload.dataset, values=payload.values,
                ),
                request,
                session,
                storage,
                key,
            )
            artifact = create_artifact_record(
                session,
                storage=storage,
                run_id=run.id,
                stored=stored,
                filename=source.name,
                role=ArtifactRole.SOURCE,
                artifact_format=payload.format or infer_format(source.name),
                parent_artifact_id=None,
                recipe_id=None,
                artifact_id=artifact_id,
            )
            remove_imported(storage, source, root, stored.key)
            return artifact
    except BlockingIOError as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This file is being imported", headers={"Retry-After": "5"}
        ) from error


def remove_imported(storage: LocalArtifactStorage, source: Path, root: Path, key: str) -> None:
    """Empty the incoming folder. The import is already saved, so a failure here must not fail it."""
    try:
        storage.remove_incoming(source, root, key)
    except OSError:
        logger.warning("Could not remove %s after its import", source, exc_info=True)


def default_run_name(source: Path) -> str:
    name = source.stem if source.suffix.lower() == ".gz" else source.name
    return (Path(name).stem or source.name)[:255]


def incoming_path(raw_path: str, root: Path) -> Path:
    try:
        source = (root / raw_path).resolve(strict=False)
    except (OSError, ValueError) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid path") from error
    if source == root or not source.is_relative_to(root):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Path is outside the incoming folder")
    return source


def incoming_lock(staging: Path, source: Path) -> Path:
    # A fixed set of lock files, so that imports do not leave one behind each.
    return staging / f"incoming-{hashlib.sha256(str(source).encode()).hexdigest()[:2]}.lock"


def require_complete(source: Path, payload: IncomingImport) -> None:
    try:
        files = source_signature(source) if source.exists() else []
    except (OSError, ValueError) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    if not files:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File is not in the incoming folder")
    count, size = len(files), sum(item[1] for item in files)
    if payload.expected_files not in {None, count} or payload.expected_bytes not in {None, size}:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"File has not fully arrived: {count} files with {size} bytes are in the incoming folder",
        )
