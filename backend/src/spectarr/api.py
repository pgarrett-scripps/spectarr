from __future__ import annotations

import hashlib
import json
import secrets
import shutil
import base64
import binascii
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal, TypeVar
from urllib.parse import quote
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response, StreamingResponse
from pydantic import ValidationError
from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, lazyload, selectinload, undefer

from . import __version__
from .artifact_access import ArtifactAccessRead, artifact_access_view
from .auth import read_operation, require_admin, require_visible, visibility
from .config import Settings, get_settings
from .database import get_session
from .library import LibraryMaterializer
from .run_summary import run_metadata, select_run_extraction, summary_basis
from .models import (
    Artifact,
    ArtifactRole,
    ArtifactState,
    AuditLog,
    ConversionRecipe,
    Experiment,
    Instrument,
    Job,
    JobKind,
    JobState,
    ProcessingBatch,
    Project,
    Run,
    RunAnnotation,
    RunSample,
    Sample,
    SdrfDocument,
    SdrfRow,
    SpectrumCatalog,
    SpectrumCatalogEntry,
)
from .schemas import (
    AnnotationCreate,
    AnnotationRead,
    ArtifactRead,
    BulkRunAssignment,
    DerivativeRequest,
    DerivedPurgePreviewRequest,
    DerivedPurgeRequest,
    ExperimentCreate,
    ExperimentRead,
    ExperimentDeletionPreview,
    HealthRead,
    InstrumentCreate,
    InstrumentRead,
    JobCreate,
    JobRead,
    JobUpdate,
    PathImportRequest,
    ProjectCreate,
    ProjectRead,
    ProjectUpdate,
    RecipeCreate,
    RecipeRead,
    RecipeUpdate,
    ProcessingBatchPreview,
    ProcessingBatchRead,
    ProcessingBatchRequest,
    RunCreate,
    RunAssignmentUpdate,
    RunRead,
    SampleCreate,
    SampleRead,
    StorageReclaimRead,
    SpectrumCatalogBatch,
    SpectrumCatalogComplete,
    SpectrumCatalogCreate,
    SpectrumCatalogFail,
    SpectrumQuery,
    SdrfDocumentWrite,
    SdrfValidationRequest,
    SubmissionPreviewRead,
)
from .storage import LocalArtifactStorage, StoredObject
from .spectrum_reader import SpectrumReaderClient, SpectrumReaderError
from .pipeline import schedule_source_pipeline
from .processing import (
    batch_view,
    builtin_profile_for_format,
    cancel_processing_batch,
    create_processing_batch,
    ensure_builtin_profiles,
    preview_batch,
    reconcile_profile_rules,
    retry_processing_batch,
    recipe_snapshot,
)
from .lifecycle import (
    delete_experiment,
    experiment_deletion_preview,
    preview_derived_purge,
    purge_derived_artifacts,
)
from .sdrf import (
    COMMON_TEMPLATES,
    build_submission_zip,
    document_view,
    generate_document,
    parse_sdrf,
    replace_document,
    serialize_sdrf,
    submission_preview,
    validate_document,
)


router = APIRouter()
SessionDep = Annotated[Session, Depends(get_session)]
ModelT = TypeVar("ModelT")


def settings_dependency() -> Settings:
    return get_settings()


SettingsDep = Annotated[Settings, Depends(settings_dependency)]


def get_storage(settings: SettingsDep) -> LocalArtifactStorage:
    return LocalArtifactStorage(
        settings.storage_root,
        settings.library_root,
        settings.library_link_mode,
        settings.library_project_template,
        settings.library_filename_template,
    )


StorageDep = Annotated[LocalArtifactStorage, Depends(get_storage)]


def get_spectrum_reader(settings: SettingsDep) -> SpectrumReaderClient:
    return SpectrumReaderClient(
        settings.spectrum_reader_url,
        settings.worker_token,
        settings.spectrum_reader_timeout_seconds,
    )


SpectrumReaderDep = Annotated[SpectrumReaderClient, Depends(get_spectrum_reader)]


def require_worker_token(
    settings: SettingsDep,
    request: Request,
    x_spectarr_worker_token: Annotated[str | None, Header()] = None,
) -> None:
    principal = getattr(request.state, "principal", None)
    if principal is not None and principal.allows("jobs:write"):
        return
    if settings.worker_token and x_spectarr_worker_token != settings.worker_token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Valid worker token required")


WorkerAuthDep = Annotated[None, Depends(require_worker_token)]


def fetch_or_404(session: Session, model: type[ModelT], object_id: str) -> ModelT:
    instance = session.get(model, object_id)
    if instance is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{model.__name__} not found")
    return instance


def commit_or_conflict(session: Session, instance: ModelT) -> ModelT:
    try:
        session.add(instance)
        session.commit()
        session.refresh(instance)
        return instance
    except IntegrityError as error:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A record with these values already exists") from error


@router.get("/system/health", response_model=HealthRead, tags=["system"])
def system_health(session: SessionDep, storage: StorageDep) -> HealthRead:
    session.execute(text("SELECT 1"))
    storage.check_writable()
    return HealthRead(version=__version__, mcp_public_url=get_settings().mcp_public_url)


@router.get("/storage", tags=["system"])
def storage_locations(request: Request, session: SessionDep, storage: StorageDep) -> list[dict]:
    usage = shutil.disk_usage(storage.root)
    principal = request.state.principal
    is_source = Artifact.role == ArtifactRole.SOURCE
    projects: dict[str | None, dict] = {}
    for project_id, project_name, source, count, size in session.execute(
        select(
            Project.id, Project.name, is_source, func.count(Artifact.id), func.coalesce(func.sum(Artifact.byte_size), 0)
        )
        .select_from(Artifact)
        .join(Run, Run.id == Artifact.run_id)
        .outerjoin(Experiment, Experiment.id == Run.experiment_id)
        .outerjoin(Project, Project.id == Experiment.project_id)
        .where(Artifact.state == ArtifactState.READY, visibility(principal, Artifact))
        .group_by(Project.id, Project.name, is_source)
    ):
        entry = projects.setdefault(
            project_id,
            {"projectId": project_id, "name": project_name, "fileCount": 0, "originalBytes": 0, "generatedBytes": 0},
        )
        entry["fileCount"] += count
        entry["originalBytes" if source else "generatedBytes"] += size
    by_project = sorted(
        projects.values(), key=lambda item: item["originalBytes"] + item["generatedBytes"], reverse=True
    )
    artifact_count = sum(item["fileCount"] for item in by_project)
    logical_bytes = sum(item["originalBytes"] + item["generatedBytes"] for item in by_project)
    return [
        {
            "id": "storage-primary",
            "name": "Primary library",
            "path": str(storage.library),
            "kind": "filesystem",
            "usedBytes": logical_bytes,
            "capacityBytes": usage.total,
            "freeBytes": usage.free,
            "status": "healthy",
            "artifactCount": artifact_count,
            "projects": by_project,
        }
    ]


@router.get("/library", tags=["library"])
def library_status(request: Request, session: SessionDep, storage: StorageDep) -> dict:
    materialized = session.scalar(
        select(func.count(Artifact.id)).where(Artifact.library_path.is_not(None), visibility(request.state.principal, Artifact))
    ) or 0
    total = session.scalar(
        select(func.count(Artifact.id)).where(Artifact.state == ArtifactState.READY, visibility(request.state.principal, Artifact))
    ) or 0
    return {
        "root": str(storage.library),
        "catalog": str(storage.library / "spectarr-library.json"),
        "layout": "project/format/tokenized-filename",
        "link_mode": storage.link_mode,
        "project_template": storage.project_template,
        "filename_template": storage.filename_template,
        "materialized_artifacts": materialized,
        "artifact_count": total,
        "healthy": materialized == total,
    }


@router.post("/library/rebuild", tags=["library"])
def rebuild_library(session: SessionDep, storage: StorageDep) -> dict:
    try:
        result = LibraryMaterializer(storage).rebuild(session)
        session.commit()
    except (OSError, ValueError) as error:
        session.rollback()
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"Library rebuild failed: {error}") from error
    return {**result, "root": str(storage.library), "status": "rebuilt"}


@router.get("/runs/{run_id}/manifest", tags=["library"])
def get_run_manifest(run_id: str, session: SessionDep, storage: StorageDep) -> dict:
    run = fetch_or_404(session, Run, run_id)
    key = LibraryMaterializer(storage).run_manifest_key(run)
    manifest = storage.resolve_library(key)
    if not manifest.is_file():
        raise HTTPException(status.HTTP_409_CONFLICT, "Run manifest is missing. Rebuild the library view")
    return json.loads(manifest.read_text())


@router.get("/projects/{project_id}/manifest", tags=["library"])
def get_project_manifest(project_id: str, session: SessionDep, storage: StorageDep) -> dict:
    project = fetch_or_404(session, Project, project_id)
    key = LibraryMaterializer(storage).project_manifest_key(project)
    manifest = storage.resolve_library(key)
    if not manifest.is_file():
        raise HTTPException(status.HTTP_409_CONFLICT, "Project manifest is missing. Rebuild the library view")
    return json.loads(manifest.read_text())


@router.get("/projects/{project_id}/library", tags=["library"])
def get_project_library(project_id: str, session: SessionDep, storage: StorageDep) -> dict:
    project = fetch_or_404(session, Project, project_id)
    materializer = LibraryMaterializer(storage)
    project_directory = materializer.project_directory(project)
    artifacts = session.scalars(
        select(Artifact)
        .join(Run, Run.id == Artifact.run_id)
        .join(Experiment, Experiment.id == Run.experiment_id)
        .where(Experiment.project_id == project.id, Artifact.library_path.is_not(None), Artifact.library_path != "")
    )
    formats = Counter(materializer.format_directory(artifact) for artifact in artifacts)
    return {
        "project_id": project.id,
        "root": str(storage.resolve_library(project_directory.as_posix())),
        "relative_path": project_directory.as_posix(),
        "manifest": materializer.project_manifest_key(project),
        "formats": {
            format_name: {
                "path": str(storage.resolve_library((project_directory / format_name).as_posix())),
                "relative_path": (project_directory / format_name).as_posix(),
                "artifact_count": count,
            }
            for format_name, count in sorted(formats.items())
        },
    }


@router.get("/overview", tags=["system"])
def overview(request: Request, session: SessionDep, storage: StorageDep) -> dict:
    runs = list(session.scalars(select(Run).options(*run_view_options()).where(visibility(request.state.principal, Run)).order_by(Run.created_at.desc()).limit(8)))
    jobs = list(session.scalars(select(Job).options(joinedload(Job.input_artifact).joinedload(Artifact.run)).where(visibility(request.state.principal, Job)).order_by(Job.created_at.desc()).limit(8)))
    projects = list(session.scalars(select(Project).where(visibility(request.state.principal, Project)).order_by(Project.updated_at.desc()).limit(8)))
    locations = storage_locations(request, session, storage)
    queue_depth = session.scalar(
        select(func.count(Job.id)).where(visibility(request.state.principal, Job), Job.state.in_([JobState.QUEUED, JobState.RUNNING]))
    ) or 0
    active_workers = session.scalar(
        select(func.count(func.distinct(Job.worker_id))).where(
            visibility(request.state.principal, Job),
            Job.state == JobState.RUNNING,
            Job.lease_expires_at > datetime.now(timezone.utc),
        )
    ) or 0
    format_counts = {
        str(format_name): count
        for format_name, count in session.execute(
            select(Artifact.format, func.count(Artifact.id)).where(visibility(request.state.principal, Artifact)).group_by(Artifact.format)
        )
    }
    return {
        "runs": [run_view(run) for run in runs],
        "jobs": [job_view(job) for job in jobs],
        "projects": project_views(session, projects),
        "storage": locations,
        "health": {
            "api": "online",
            "workers": active_workers,
            "queueDepth": queue_depth,
            "version": __version__,
        },
        "stats": {
            "runs": session.scalar(select(func.count(Run.id)).where(visibility(request.state.principal, Run))) or 0,
            "artifacts": session.scalar(select(func.count(Artifact.id)).where(visibility(request.state.principal, Artifact))) or 0,
            "formatCounts": format_counts,
        },
        "attention": {
            "failedJobs": session.scalar(
                select(func.count(Job.id)).where(
                    visibility(request.state.principal, Job), Job.state == JobState.FAILED
                )
            ) or 0,
            "unassignedRuns": session.scalar(
                select(func.count(Run.id)).where(
                    visibility(request.state.principal, Run), Run.assignment_status == "needs_assignment"
                )
            ) or 0,
        },
    }


@router.post("/projects", response_model=ProjectRead, status_code=status.HTTP_201_CREATED, tags=["projects"])
def create_project(payload: ProjectCreate, session: SessionDep, storage: StorageDep) -> Project:
    project = commit_or_conflict(session, Project(**payload.model_dump()))
    materializer = LibraryMaterializer(storage)
    materializer.write_project_manifest(project)
    materializer.write_catalog(session)
    return project


@router.get("/projects", tags=["projects"])
def list_projects(
    request: Request, session: SessionDep, offset: int = 0, limit: int = Query(100, ge=1, le=500)
) -> list[dict]:
    query = select(Project).where(visibility(request.state.principal, Project)).order_by(Project.name, Project.id)
    projects = list(session.scalars(query.offset(offset).limit(limit)))
    return project_views(session, projects)


@router.get("/projects/{project_id}", response_model=ProjectRead, tags=["projects"])
def get_project(project_id: str, session: SessionDep) -> Project:
    return fetch_or_404(session, Project, project_id)


@router.patch("/projects/{project_id}", response_model=ProjectRead, tags=["projects"])
def update_project(
    project_id: str,
    payload: ProjectUpdate,
    session: SessionDep,
    storage: StorageDep,
) -> Project:
    project = fetch_or_404(session, Project, project_id)
    previous_name = project.name
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(project, key, value)
    materializer = LibraryMaterializer(storage)
    try:
        if project.name != previous_name:
            # Rename and new artifact paths share the rebuild's commit witness.
            session.flush()
            materializer.rebuild(session)
        else:
            session.commit()
            materializer.write_project_manifest(project)
            materializer.write_catalog(session)
    except IntegrityError as error:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Project metadata conflicts with an existing project") from error
    except (OSError, ValueError) as error:
        session.rollback()
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"Project update failed: {error}") from error
    session.refresh(project)
    return project


@router.get("/sdrf/templates", tags=["sdrf"])
def list_sdrf_templates() -> dict:
    return {"specification_version": "v1.1.0", "templates": COMMON_TEMPLATES}


@router.get("/projects/{project_id}/sdrf", tags=["sdrf"])
def get_project_sdrf(project_id: str, session: SessionDep) -> dict:
    project = fetch_or_404(session, Project, project_id)
    if project.sdrf_document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This project does not have an SDRF document")
    return document_view(project.sdrf_document)


@router.put("/projects/{project_id}/sdrf", tags=["sdrf"])
def put_project_sdrf(
    project_id: str,
    payload: SdrfDocumentWrite,
    session: SessionDep,
    storage: StorageDep,
) -> dict:
    project = fetch_or_404(session, Project, project_id)
    document = replace_document(
        session,
        project,
        [column.strip() for column in payload.columns],
        [[str(value) for value in row.values] for row in payload.rows],
        templates=payload.templates,
        source_filename=payload.source_filename,
        synchronize=payload.synchronize,
    )
    LibraryMaterializer(storage).write_project_manifest(project)
    return document_view(document)


@router.post("/projects/{project_id}/sdrf/import", tags=["sdrf"])
def import_project_sdrf(
    project_id: str,
    session: SessionDep,
    storage: StorageDep,
    file: Annotated[UploadFile, File()],
    synchronize: Annotated[bool, Form()] = True,
) -> dict:
    project = fetch_or_404(session, Project, project_id)
    content = file.file.read(50 * 1024 * 1024 + 1)
    columns, rows = parse_sdrf(content)
    document = replace_document(
        session,
        project,
        columns,
        rows,
        source_filename=Path(file.filename or f"{project.name}.sdrf.tsv").name,
        synchronize=synchronize,
    )
    LibraryMaterializer(storage).write_project_manifest(project)
    return document_view(document)


@router.post("/projects/{project_id}/sdrf/generate", tags=["sdrf"])
def generate_project_sdrf(project_id: str, session: SessionDep, storage: StorageDep) -> dict:
    project = fetch_or_404(session, Project, project_id)
    document = generate_document(session, project)
    LibraryMaterializer(storage).write_project_manifest(project)
    return document_view(document)


@router.post("/projects/{project_id}/sdrf/validate", tags=["sdrf"])
def validate_project_sdrf(
    project_id: str,
    payload: SdrfValidationRequest,
    session: SessionDep,
    storage: StorageDep,
) -> dict:
    project = fetch_or_404(session, Project, project_id)
    document = project.sdrf_document
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This project does not have an SDRF document")
    report = validate_document(document, ontology=payload.ontology)
    document.validation_report = report
    document.validation_engine = report["engine"]
    document.status = "valid" if report["valid"] else "invalid"
    session.commit()
    LibraryMaterializer(storage).write_project_manifest(project)
    return report


@router.get("/projects/{project_id}/sdrf/export", tags=["sdrf"])
def export_project_sdrf(project_id: str, session: SessionDep) -> Response:
    project = fetch_or_404(session, Project, project_id)
    document = project.sdrf_document
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This project does not have an SDRF document")
    filename = Path(document.source_filename or f"{project.name}.sdrf.tsv").name
    return Response(
        serialize_sdrf(document.columns, [row.values for row in document.rows]),
        media_type="text/tab-separated-values; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/projects/{project_id}/submission/preview",
    response_model=SubmissionPreviewRead,
    tags=["sdrf"],
)
def preview_submission(project_id: str, session: SessionDep) -> dict:
    return submission_preview(fetch_or_404(session, Project, project_id))


@router.get("/projects/{project_id}/submission/export", tags=["sdrf"])
def export_submission(
    project_id: str,
    session: SessionDep,
    storage: StorageDep,
) -> StreamingResponse:
    project = fetch_or_404(session, Project, project_id)
    package = build_submission_zip(project, storage)
    def content_stream():
        try:
            with package.open("rb") as handle:
                while chunk := handle.read(8 * 1024 * 1024):
                    yield chunk
        finally:
            package.unlink(missing_ok=True)

    encoded_filename = quote(f"{project.name}-repository-submission.zip")
    return StreamingResponse(
        content_stream(),
        media_type="application/zip",
        headers={
            "Content-Disposition": "attachment",
            "X-Spectarr-Filename": encoded_filename,
        },
    )


@router.post(
    "/experiments", response_model=ExperimentRead, status_code=status.HTTP_201_CREATED, tags=["experiments"]
)
def create_experiment(
    payload: ExperimentCreate, session: SessionDep, storage: StorageDep
) -> Experiment:
    project = fetch_or_404(session, Project, payload.project_id)
    experiment = commit_or_conflict(session, Experiment(**payload.model_dump()))
    materializer = LibraryMaterializer(storage)
    materializer.write_project_manifest(project)
    materializer.write_catalog(session)
    return experiment


@router.get("/experiments", response_model=list[ExperimentRead], tags=["experiments"])
def list_experiments(
    request: Request,
    session: SessionDep,
    project_id: str | None = None,
    offset: int = 0,
    limit: int = Query(100, ge=1, le=500),
) -> list[Experiment]:
    query = select(Experiment).where(visibility(request.state.principal, Experiment)).order_by(Experiment.created_at.desc(), Experiment.id)
    if project_id:
        query = query.where(Experiment.project_id == project_id)
    return list(session.scalars(query.offset(offset).limit(limit)))


@router.get("/experiments/{experiment_id}", response_model=ExperimentRead, tags=["experiments"])
def get_experiment(experiment_id: str, session: SessionDep) -> Experiment:
    return fetch_or_404(session, Experiment, experiment_id)


@router.get(
    "/experiments/{experiment_id}/deletion-preview",
    response_model=ExperimentDeletionPreview,
    tags=["experiments"],
)
def preview_experiment_deletion(
    experiment_id: str, request: Request, session: SessionDep
) -> dict:
    require_admin(request)
    experiment = fetch_or_404(session, Experiment, experiment_id)
    return experiment_deletion_preview(session, experiment)


@router.delete("/experiments/{experiment_id}", tags=["experiments"])
def remove_experiment(
    experiment_id: str,
    request: Request,
    session: SessionDep,
    storage: StorageDep,
    confirmation: str = Query(min_length=1, max_length=255),
) -> dict:
    principal = require_admin(request)
    experiment = fetch_or_404(session, Experiment, experiment_id)
    return delete_experiment(
        session,
        storage,
        experiment,
        confirmation,
        principal.actor_type,
        principal.actor_id,
    )


@router.post(
    "/storage/reclaim/preview",
    response_model=StorageReclaimRead,
    tags=["storage"],
)
def preview_storage_reclaim(
    payload: DerivedPurgePreviewRequest, request: Request, session: SessionDep
) -> dict:
    require_visible(session, request.state.principal, {"project": Project, "experiments": Experiment, "runs": Run}[payload.scope_type], payload.scope_ids, write=True)
    return preview_derived_purge(session, payload)


@router.post(
    "/storage/reclaim",
    response_model=StorageReclaimRead,
    tags=["storage"],
)
def reclaim_storage(
    payload: DerivedPurgeRequest,
    request: Request,
    session: SessionDep,
    storage: StorageDep,
) -> dict:
    principal = request.state.principal
    require_visible(session, principal, {"project": Project, "experiments": Experiment, "runs": Run}[payload.scope_type], payload.scope_ids, write=True)
    return purge_derived_artifacts(
        session,
        storage,
        payload,
        principal.actor_type,
        principal.actor_id,
    )


@router.post("/samples", response_model=SampleRead, status_code=status.HTTP_201_CREATED, tags=["samples"])
def create_sample(payload: SampleCreate, session: SessionDep) -> Sample:
    fetch_or_404(session, Experiment, payload.experiment_id)
    return commit_or_conflict(session, Sample(**payload.model_dump()))


@router.get("/samples", response_model=list[SampleRead], tags=["samples"])
def list_samples(
    request: Request,
    session: SessionDep,
    experiment_id: str | None = None,
    offset: int = 0,
    limit: int = Query(100, ge=1, le=500),
) -> list[Sample]:
    query = select(Sample).where(visibility(request.state.principal, Sample)).order_by(Sample.created_at.desc(), Sample.id)
    if experiment_id:
        query = query.where(Sample.experiment_id == experiment_id)
    return list(session.scalars(query.offset(offset).limit(limit)))


@router.get("/samples/{sample_id}", response_model=SampleRead, tags=["samples"])
def get_sample(sample_id: str, session: SessionDep) -> Sample:
    return fetch_or_404(session, Sample, sample_id)


@router.post(
    "/instruments", response_model=InstrumentRead, status_code=status.HTTP_201_CREATED, tags=["instruments"]
)
def create_instrument(payload: InstrumentCreate, session: SessionDep) -> Instrument:
    return commit_or_conflict(session, Instrument(**payload.model_dump()))


@router.get("/instruments", response_model=list[InstrumentRead], tags=["instruments"])
def list_instruments(session: SessionDep) -> list[Instrument]:
    return list(session.scalars(select(Instrument).order_by(Instrument.name)))


@router.get("/instruments/{instrument_id}", response_model=InstrumentRead, tags=["instruments"])
def get_instrument(instrument_id: str, session: SessionDep) -> Instrument:
    return fetch_or_404(session, Instrument, instrument_id)


@router.post("/runs", response_model=RunRead, status_code=status.HTTP_201_CREATED, tags=["runs"])
def create_run(
    payload: RunCreate,
    request: Request,
    session: SessionDep,
    storage: StorageDep,
    idempotency_key: Annotated[UUID | None, Header()] = None,
) -> Run:
    require_visible(session, request.state.principal, Experiment, [payload.experiment_id], write=True)
    experiment = fetch_or_404(session, Experiment, payload.experiment_id)
    if payload.sample_id:
        sample = fetch_or_404(session, Sample, payload.sample_id)
        if sample.experiment_id != payload.experiment_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Sample belongs to a different experiment")
    linked_samples: list[tuple[Sample, object]] = []
    for item in payload.samples:
        sample = fetch_or_404(session, Sample, item.sample_id)
        if sample.experiment.project_id != experiment.project_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Run samples must belong to the same project")
        linked_samples.append((sample, item))
    if payload.instrument_id:
        fetch_or_404(session, Instrument, payload.instrument_id)
    values = payload.model_dump(exclude={"samples"})
    if linked_samples and not values.get("sample_id"):
        values["sample_id"] = linked_samples[0][0].id
    run_id = import_record_id(request, idempotency_key, "run")
    run = session.get(Run, run_id) if run_id else None
    if run is not None:
        validate_run_retry(run, payload, values)
        write_created_run_manifests(session, storage, run)
        return run
    run = Run(**values, **({"id": run_id} if run_id else {}))
    session.add(run)
    if payload.sample_id:
        session.add(RunSample(run=run, sample_id=payload.sample_id, position=0))
    else:
        for position, (sample, item) in enumerate(linked_samples):
            session.add(
                RunSample(
                    run=run,
                    sample=sample,
                    position=position,
                    label=item.label,
                    role=item.role,
                    metadata_json=item.metadata_json,
                )
            )
    try:
        session.commit()
    except IntegrityError as error:
        session.rollback()
        existing = session.get(Run, run_id) if run_id else None
        if existing is not None:
            validate_run_retry(existing, payload, values)
            write_created_run_manifests(session, storage, existing)
            return existing
        raise HTTPException(status.HTTP_409_CONFLICT, "Run or sample relationship already exists") from error
    session.refresh(run)
    write_created_run_manifests(session, storage, run)
    return run


def import_record_id(request: Request, key: UUID | None, kind: str) -> str | None:
    if key is None:
        return None
    principal = request.state.principal
    return str(uuid5(NAMESPACE_URL, f"spectarr:{kind}:{principal.actor_type}:{principal.actor_id}:{key}"))


def validate_run_retry(run: Run, payload: RunCreate, values: dict) -> None:
    for key, value in values.items():
        actual = getattr(run, key)
        if key == "metadata_json":
            actual = {name: actual.get(name) for name in value}
        if isinstance(value, datetime) and isinstance(actual, datetime):
            actual = actual.replace(tzinfo=None)
            value = value.replace(tzinfo=None)
        if actual != value:
            raise HTTPException(status.HTTP_409_CONFLICT, "Import key already belongs to a different run request")
    if payload.samples:
        actual_samples = [
            {key: getattr(link, key) for key in item.model_dump()}
            for link, item in zip(run.sample_links, payload.samples)
        ]
        if len(run.sample_links) != len(payload.samples) or actual_samples != [item.model_dump() for item in payload.samples]:
            raise HTTPException(status.HTTP_409_CONFLICT, "Import key already belongs to different sample assignments")


def write_created_run_manifests(session: Session, storage: LocalArtifactStorage, run: Run) -> None:
    materializer = LibraryMaterializer(storage)
    materializer.write_run_manifest(run)
    materializer.write_project_manifest(run.experiment.project)
    materializer.write_catalog(session)


@router.get("/runs", tags=["runs"])
def list_runs(
    request: Request,
    session: SessionDep,
    project_id: str | None = None,
    experiment_id: str | None = None,
    sample_id: str | None = None,
    query: str | None = None,
    assignment_status: str | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    page: bool = False,
) -> list[dict] | dict:
    statement = select(Run).where(visibility(request.state.principal, Run))
    if project_id:
        statement = statement.where(Run.experiment.has(project_id=project_id))
    if sample_id:
        statement = statement.where(or_(Run.sample_id == sample_id, Run.sample_links.any(sample_id=sample_id)))
    if query and query.strip():
        term = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{term}%"
        def matches(column):
            return column.ilike(pattern, escape="\\")
        statement = statement.where(or_(
            Run.id == query.strip(),
            matches(Run.name),
            Run.experiment.has(matches(Experiment.name)),
            Run.experiment.has(Experiment.project.has(matches(Project.name))),
            Run.sample.has(matches(Sample.name)),
            Run.sample_links.any(RunSample.sample.has(matches(Sample.name))),
            Run.instrument.has(matches(Instrument.name)),
            Run.artifacts.any(or_(
                matches(Artifact.original_filename),
                matches(Artifact.library_path),
                Artifact.id == query.strip(),
                Artifact.sha256 == query.strip().lower().removeprefix("sha256:"),
            )),
        ))
    if assignment_status:
        statement = statement.where(Run.assignment_status == assignment_status)
    counts = {}
    if page:
        counts = dict(session.execute(
            select(Run.experiment_id, func.count(Run.id))
            .where(Run.id.in_(statement.with_only_columns(Run.id)))
            .group_by(Run.experiment_id)
        ).all())
    if experiment_id:
        statement = statement.where(Run.experiment_id == experiment_id)
    total = session.scalar(select(func.count()).select_from(statement.subquery())) if page else None
    rows = [run_view(run) for run in session.scalars(
        statement.options(*run_view_options()).order_by(Run.created_at.desc(), Run.id).offset(offset).limit(limit)
    )]
    if page:
        return {"items": rows, "total": total, "next_offset": offset + len(rows) if offset + len(rows) < total else None, "experiment_counts": counts}
    return rows


@router.get("/inbox", tags=["runs"])
def list_inbox(request: Request, session: SessionDep) -> list[dict]:
    statement = select(Run).where(
        Run.assignment_status == "needs_assignment", visibility(request.state.principal, Run)
    ).options(*run_view_options()).order_by(Run.created_at.desc(), Run.id)
    return [run_view(run) for run in session.scalars(statement)]


@router.post("/runs/bulk-assignment", tags=["runs"])
def bulk_assign_runs(
    payload: BulkRunAssignment,
    request: Request,
    session: SessionDep,
    storage: StorageDep,
) -> list[dict]:
    if len(set(payload.run_ids)) != len(payload.run_ids):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "run_ids must be unique")
    runs = list(session.scalars(select(Run).where(Run.id.in_(payload.run_ids))))
    if len(runs) != len(payload.run_ids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "One or more runs were not found")
    assigned = assign_runs(session, storage, request, runs, payload.experiment_id, payload.sample_id)
    return [run_view(run) for run in assigned]


@router.patch("/runs/{run_id}/assignment", tags=["runs"])
def assign_run(
    run_id: str,
    payload: RunAssignmentUpdate,
    request: Request,
    session: SessionDep,
    storage: StorageDep,
) -> dict:
    run = fetch_or_404(session, Run, run_id)
    return run_view(assign_runs(session, storage, request, [run], payload.experiment_id, payload.sample_id)[0], full=True)


@router.get("/runs/{run_id}", tags=["runs"])
def get_run(run_id: str, session: SessionDep) -> dict:
    return run_view(fetch_or_404(session, Run, run_id), full=True)


@router.post("/recipes", response_model=RecipeRead, status_code=status.HTTP_201_CREATED, tags=["processing"])
def create_recipe(payload: RecipeCreate, session: SessionDep) -> ConversionRecipe:
    values = payload.model_dump()
    values["parameters"] = payload.parameters.model_dump(exclude_none=True)
    return commit_or_conflict(session, ConversionRecipe(**values))


@router.get("/recipes", response_model=list[RecipeRead], tags=["processing"])
def list_recipes(session: SessionDep, enabled: bool | None = None) -> list[ConversionRecipe]:
    ensure_builtin_profiles(session)
    query = select(ConversionRecipe).order_by(ConversionRecipe.name)
    if enabled is not None:
        query = query.where(ConversionRecipe.enabled == enabled)
    return list(session.scalars(query))


@router.get("/recipes/{recipe_id}", response_model=RecipeRead, tags=["processing"])
def get_recipe(recipe_id: str, session: SessionDep) -> ConversionRecipe:
    return fetch_or_404(session, ConversionRecipe, recipe_id)


@router.patch("/recipes/{recipe_id}", response_model=RecipeRead, tags=["processing"])
def update_recipe(
    recipe_id: str,
    payload: RecipeUpdate,
    request: Request,
    session: SessionDep,
) -> ConversionRecipe:
    principal = request.state.principal
    if not principal.allows("jobs:write"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Processing profile changes require jobs:write")
    recipe = fetch_or_404(session, ConversionRecipe, recipe_id)
    values = payload.model_dump(exclude_unset=True)
    if recipe.system and values.get("name") and values["name"] != recipe.name:
        raise HTTPException(status.HTTP_409_CONFLICT, "Built-in profile names cannot be changed")
    if "parameters" in values and payload.parameters is not None:
        values["parameters"] = payload.parameters.model_dump(exclude_none=True)
    merged_definition = {
        name: values.get(name, getattr(recipe, name))
        for name in RecipeCreate.model_fields
    }
    if payload.parameters is not None:
        merged_definition["parameters"] = payload.parameters
    try:
        validated = RecipeCreate.model_validate(merged_definition)
    except ValidationError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            error.errors(include_context=False, include_input=False),
        ) from error
    if payload.parameters is not None:
        values["parameters"] = validated.parameters.model_dump(exclude_none=True)
    changed_definition = any(
        key in values and values[key] != getattr(recipe, key)
        for key in {"output_format", "parameters"}
    )
    for key, value in values.items():
        setattr(recipe, key, value)
    if changed_definition:
        recipe.revision += 1
    session.commit()
    session.refresh(recipe)
    if changed_definition or values.get("enabled") is True:
        reconcile_profile_rules(session, recipe.id)
    return recipe


@router.post(
    "/processing-batches/preview",
    response_model=ProcessingBatchPreview,
    tags=["processing"],
)
def preview_processing_batch(
    payload: ProcessingBatchRequest,
    request: Request,
    session: SessionDep,
) -> dict:
    if not request.state.principal.allows("jobs:write"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Batch processing requires jobs:write")
    require_visible(session, request.state.principal, {"project": Project, "experiments": Experiment, "runs": Run}[payload.scope_type], payload.scope_ids, write=True)
    return preview_batch(session, payload)


@router.post(
    "/processing-batches",
    response_model=ProcessingBatchRead,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["processing"],
)
def queue_processing_batch(
    payload: ProcessingBatchRequest,
    request: Request,
    session: SessionDep,
) -> dict:
    principal = request.state.principal
    if not principal.allows("jobs:write"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Batch processing requires jobs:write")
    require_visible(session, request.state.principal, {"project": Project, "experiments": Experiment, "runs": Run}[payload.scope_type], payload.scope_ids, write=True)
    batch = create_processing_batch(session, payload, principal.user_id or principal.actor_id)
    return batch_view(batch)


@router.get("/processing-batches", response_model=list[ProcessingBatchRead], tags=["processing"])
def list_processing_batches(
    request: Request,
    session: SessionDep,
    offset: int = 0,
    limit: int = Query(50, ge=1, le=200),
) -> list[dict]:
    batches = session.scalars(
        select(ProcessingBatch).where(visibility(request.state.principal, ProcessingBatch)).order_by(ProcessingBatch.created_at.desc(), ProcessingBatch.id).offset(offset).limit(limit)
    )
    return [batch_view(batch, include_items=False) for batch in batches]


@router.get(
    "/processing-batches/{batch_id}",
    response_model=ProcessingBatchRead,
    tags=["processing"],
)
def get_processing_batch(batch_id: str, session: SessionDep) -> dict:
    return batch_view(fetch_or_404(session, ProcessingBatch, batch_id))


@router.post(
    "/processing-batches/{batch_id}/retry",
    response_model=ProcessingBatchRead,
    tags=["processing"],
)
def retry_batch(batch_id: str, request: Request, session: SessionDep) -> dict:
    if not request.state.principal.allows("jobs:write"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Batch retry requires jobs:write")
    batch = retry_processing_batch(session, fetch_or_404(session, ProcessingBatch, batch_id))
    return batch_view(batch)


@router.post(
    "/processing-batches/{batch_id}/cancel",
    response_model=ProcessingBatchRead,
    tags=["processing"],
)
def cancel_batch(batch_id: str, request: Request, session: SessionDep) -> dict:
    if not request.state.principal.allows("jobs:write"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Batch cancellation requires jobs:write")
    batch = cancel_processing_batch(session, fetch_or_404(session, ProcessingBatch, batch_id))
    return batch_view(batch)


@router.get("/runs/{run_id}/artifacts", response_model=list[ArtifactRead], tags=["artifacts"])
def list_run_artifacts(run_id: str, session: SessionDep) -> list[Artifact]:
    fetch_or_404(session, Run, run_id)
    return list(session.scalars(
        select(Artifact)
        .options(undefer(Artifact.metadata_json))
        .where(Artifact.run_id == run_id)
        .order_by(Artifact.created_at)
    ))


@router.get("/artifacts", response_model=list[ArtifactRead], tags=["artifacts"])
def list_artifacts(
    request: Request,
    session: SessionDep,
    run_id: str | None = None,
    role: ArtifactRole | None = None,
    format: str | None = None,
    updated_after: datetime | None = None,
    offset: int = 0,
    limit: int = Query(100, ge=1, le=500),
) -> list[Artifact]:
    query = (
        select(Artifact)
        .options(undefer(Artifact.metadata_json))
        .where(visibility(request.state.principal, Artifact))
        .order_by(Artifact.updated_at, Artifact.id)
    )
    if run_id:
        query = query.where(Artifact.run_id == run_id)
    if role:
        query = query.where(Artifact.role == role)
    if format:
        query = query.where(func.lower(Artifact.format) == format.lower())
    if updated_after:
        query = query.where(Artifact.updated_at > updated_after)
    return list(session.scalars(query.offset(offset).limit(limit)))


@router.get("/artifacts/{artifact_id}", response_model=ArtifactRead, tags=["artifacts"])
def get_artifact(artifact_id: str, session: SessionDep) -> Artifact:
    return fetch_or_404(session, Artifact, artifact_id)


def _active_spectrum_catalog(session: Session, artifact_id: str) -> SpectrumCatalog | None:
    return session.scalar(
        select(SpectrumCatalog)
        .where(
            SpectrumCatalog.artifact_id == artifact_id,
            SpectrumCatalog.status == "ready",
        )
        .order_by(SpectrumCatalog.created_at.desc())
    )


SPECTRUM_DELETE_BATCH = 1000


def _delete_spectrum_entries(session: Session, catalog_id: str) -> None:
    """Delete rows in small transactions. SQLite allows one writer, so one long delete blocks every other write."""
    while True:
        entry_ids = list(
            session.scalars(
                select(SpectrumCatalogEntry.id)
                .where(SpectrumCatalogEntry.catalog_id == catalog_id)
                .limit(SPECTRUM_DELETE_BATCH)
            )
        )
        if not entry_ids:
            return
        session.execute(
            delete(SpectrumCatalogEntry)
            .where(SpectrumCatalogEntry.id.in_(entry_ids))
            .execution_options(synchronize_session=False)
        )
        session.commit()
        if len(entry_ids) == SPECTRUM_DELETE_BATCH:
            time.sleep(0.05)  # Let a waiting writer in.


def _delete_unused_spectrum_catalogs(session: Session, artifact_id: str) -> None:
    unused = list(
        session.scalars(
            select(SpectrumCatalog.id).where(
                SpectrumCatalog.artifact_id == artifact_id,
                SpectrumCatalog.status.in_(["building", "failed"]),
            )
        )
    )
    for catalog_id in unused:
        _delete_spectrum_entries(session, catalog_id)
        session.execute(delete(SpectrumCatalog).where(SpectrumCatalog.id == catalog_id))
        session.commit()


def _spectrum_catalog_view(catalog: SpectrumCatalog) -> dict:
    return {
        "id": catalog.id,
        "artifact_id": catalog.artifact_id,
        "schema_version": catalog.schema_version,
        "status": catalog.status,
        "extractor": catalog.extractor,
        "extractor_version": catalog.extractor_version,
        "source_sha256": catalog.source_sha256,
        "spectrum_count": catalog.spectrum_count,
        "error": catalog.error,
        "created_at": catalog.created_at.isoformat(),
        "updated_at": catalog.updated_at.isoformat(),
    }


def _spectrum_entry_view(entry: SpectrumCatalogEntry) -> dict:
    return {
        "id": entry.id,
        "index": entry.ms_level_index,
        "ordinal": entry.ordinal,
        "native_id": entry.native_id,
        "scan_number": entry.scan_number,
        "ms_level": entry.ms_level,
        "rt": entry.retention_time_seconds,
        "precursor_mz": entry.precursor_mz,
        "precursor_charge": entry.precursor_charge,
        "neutral_mass": entry.neutral_mass,
        "isolation_lower_mz": entry.isolation_lower_mz,
        "isolation_upper_mz": entry.isolation_upper_mz,
        "peak_count": entry.peak_count,
        "total_ion_current": entry.total_ion_current,
        "base_peak_mz": entry.base_peak_mz,
        "base_peak_intensity": entry.base_peak_intensity,
        "mz_min": entry.mz_min,
        "mz_max": entry.mz_max,
        "polarity": entry.polarity,
        "representation": entry.representation,
        "collision_energy": entry.collision_energy,
        "activation_type": entry.activation_type,
        "ion_mobility": entry.ion_mobility,
        "ion_mobility_unit": entry.ion_mobility_unit,
    }


def _encode_spectrum_cursor(sort: str, direction: str, value: object, row_id: str) -> str:
    encoded = json.dumps(
        {"sort": sort, "direction": direction, "value": value, "id": row_id},
        separators=(",", ":"),
    ).encode()
    return base64.urlsafe_b64encode(encoded).decode().rstrip("=")


def _decode_spectrum_cursor(cursor: str, sort: str, direction: str) -> dict:
    try:
        padding = "=" * (-len(cursor) % 4)
        value = json.loads(base64.urlsafe_b64decode(cursor + padding))
        if not isinstance(value, dict):
            raise ValueError
        cursor_value = value.get("value")
        if (
            value.get("sort") != sort
            or value.get("direction") != direction
            or not isinstance(value.get("id"), str)
            or (
                cursor_value is not None
                and (isinstance(cursor_value, bool) or not isinstance(cursor_value, (int, float)))
            )
        ):
            raise ValueError
        return value
    except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError, binascii.Error) as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Spectrum query cursor is invalid for this sort",
        ) from error


@router.post(
    "/artifacts/{artifact_id}/spectrum-catalogs",
    status_code=status.HTTP_201_CREATED,
    tags=["spectra"],
)
def begin_spectrum_catalog(
    artifact_id: str,
    payload: SpectrumCatalogCreate,
    session: SessionDep,
    _worker_auth: WorkerAuthDep,
) -> dict:
    artifact = fetch_or_404(session, Artifact, artifact_id)
    _delete_unused_spectrum_catalogs(session, artifact_id)
    catalog = SpectrumCatalog(
        artifact_id=artifact_id,
        extractor=payload.extractor,
        extractor_version=payload.extractor_version,
        schema_version=payload.schema_version,
        source_sha256=artifact.sha256,
    )
    session.add(catalog)
    session.commit()
    session.refresh(catalog)
    return _spectrum_catalog_view(catalog)


@router.post(
    "/artifacts/{artifact_id}/spectrum-catalogs/{catalog_id}/entries",
    status_code=status.HTTP_202_ACCEPTED,
    tags=["spectra"],
)
def append_spectrum_catalog_entries(
    artifact_id: str,
    catalog_id: str,
    payload: SpectrumCatalogBatch,
    session: SessionDep,
    _worker_auth: WorkerAuthDep,
) -> dict:
    catalog = fetch_or_404(session, SpectrumCatalog, catalog_id)
    if catalog.artifact_id != artifact_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "SpectrumCatalog not found")
    if catalog.status != "building":
        raise HTTPException(status.HTTP_409_CONFLICT, "Spectrum catalog is not accepting rows")
    session.add_all(
        [
            SpectrumCatalogEntry(catalog_id=catalog.id, **entry.model_dump())
            for entry in payload.entries
        ]
    )
    try:
        session.commit()
    except IntegrityError as error:
        session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Spectrum catalog rows overlap an existing batch",
        ) from error
    return {"catalog_id": catalog.id, "accepted": len(payload.entries)}


@router.post(
    "/artifacts/{artifact_id}/spectrum-catalogs/{catalog_id}/complete",
    tags=["spectra"],
)
def complete_spectrum_catalog(
    artifact_id: str,
    catalog_id: str,
    payload: SpectrumCatalogComplete,
    session: SessionDep,
    _worker_auth: WorkerAuthDep,
) -> dict:
    catalog = fetch_or_404(session, SpectrumCatalog, catalog_id)
    if catalog.artifact_id != artifact_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "SpectrumCatalog not found")
    if catalog.status != "building":
        raise HTTPException(status.HTTP_409_CONFLICT, "Spectrum catalog is not building")
    actual_count = session.scalar(
        select(func.count(SpectrumCatalogEntry.id)).where(
            SpectrumCatalogEntry.catalog_id == catalog.id
        )
    ) or 0
    if actual_count != payload.spectrum_count:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Spectrum catalog contains {actual_count} rows, expected {payload.spectrum_count}",
        )
    session.execute(
        update(SpectrumCatalog)
        .where(
            SpectrumCatalog.artifact_id == artifact_id,
            SpectrumCatalog.status == "ready",
            SpectrumCatalog.id != catalog.id,
        )
        .values(status="failed", error="Replaced by a newer index")
    )
    catalog.status = "ready"
    catalog.spectrum_count = actual_count
    session.commit()
    _delete_unused_spectrum_catalogs(session, artifact_id)
    session.refresh(catalog)
    return _spectrum_catalog_view(catalog)


@router.post(
    "/artifacts/{artifact_id}/spectrum-catalogs/{catalog_id}/fail",
    tags=["spectra"],
)
def fail_spectrum_catalog(
    artifact_id: str,
    catalog_id: str,
    payload: SpectrumCatalogFail,
    session: SessionDep,
    _worker_auth: WorkerAuthDep,
) -> dict:
    catalog = fetch_or_404(session, SpectrumCatalog, catalog_id)
    if catalog.artifact_id != artifact_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "SpectrumCatalog not found")
    if catalog.status != "building":
        raise HTTPException(status.HTTP_409_CONFLICT, "Spectrum catalog is not building")
    catalog.status = "failed"
    catalog.error = payload.error
    catalog.spectrum_count = 0
    session.commit()
    _delete_spectrum_entries(session, catalog.id)
    session.refresh(catalog)
    return _spectrum_catalog_view(catalog)


@router.get("/artifacts/{artifact_id}/spectrum-catalog", tags=["spectra"])
def spectrum_catalog_status(artifact_id: str, session: SessionDep) -> dict:
    fetch_or_404(session, Artifact, artifact_id)
    catalog = _active_spectrum_catalog(session, artifact_id)
    if catalog:
        return _spectrum_catalog_view(catalog)
    latest = session.scalar(
        select(SpectrumCatalog)
        .where(
            SpectrumCatalog.artifact_id == artifact_id,
            SpectrumCatalog.status.in_(["building", "failed"]),
        )
        .order_by(SpectrumCatalog.created_at.desc())
    )
    return (
        _spectrum_catalog_view(latest)
        if latest
        else {"artifact_id": artifact_id, "status": "unavailable", "spectrum_count": 0}
    )


@router.post("/artifacts/{artifact_id}/spectra/query", tags=["spectra"])
@read_operation
def query_artifact_spectra(
    artifact_id: str,
    payload: SpectrumQuery,
    session: SessionDep,
) -> dict:
    fetch_or_404(session, Artifact, artifact_id)
    catalog = _active_spectrum_catalog(session, artifact_id)
    if catalog is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "A persistent spectrum catalog is not available for this artifact",
        )
    filters = [SpectrumCatalogEntry.catalog_id == catalog.id]
    if payload.ms_levels:
        filters.append(SpectrumCatalogEntry.ms_level.in_(payload.ms_levels))
    if payload.charges:
        filters.append(SpectrumCatalogEntry.precursor_charge.in_(payload.charges))
    if payload.polarities:
        filters.append(SpectrumCatalogEntry.polarity.in_(payload.polarities))
    if payload.representations:
        filters.append(SpectrumCatalogEntry.representation.in_(payload.representations))
    if payload.native_id:
        filters.append(SpectrumCatalogEntry.native_id.ilike(f"%{payload.native_id}%"))
    range_fields = {
        "scan_number": SpectrumCatalogEntry.scan_number,
        "retention_time": SpectrumCatalogEntry.retention_time_seconds,
        "precursor_mz": SpectrumCatalogEntry.precursor_mz,
        "neutral_mass": SpectrumCatalogEntry.neutral_mass,
        "peak_count": SpectrumCatalogEntry.peak_count,
        "total_ion_current": SpectrumCatalogEntry.total_ion_current,
        "base_peak_mz": SpectrumCatalogEntry.base_peak_mz,
    }
    for name, column in range_fields.items():
        minimum = getattr(payload, f"{name}_min")
        maximum = getattr(payload, f"{name}_max")
        if minimum is not None:
            filters.append(column >= minimum)
        if maximum is not None:
            filters.append(column <= maximum)
    total = session.scalar(
        select(func.count(SpectrumCatalogEntry.id)).where(*filters)
    ) or 0
    sort_column = getattr(SpectrumCatalogEntry, payload.sort)
    if payload.cursor:
        cursor = _decode_spectrum_cursor(payload.cursor, payload.sort, payload.direction)
        value = cursor["value"]
        row_id = cursor["id"]
        if value is None:
            filters.append(
                and_(sort_column.is_(None), SpectrumCatalogEntry.id > row_id)
            )
        else:
            comparison = sort_column > value if payload.direction == "asc" else sort_column < value
            filters.append(
                or_(
                    comparison,
                    and_(sort_column == value, SpectrumCatalogEntry.id > row_id),
                    sort_column.is_(None),
                )
            )
    ordering = (
        sort_column.asc().nullslast()
        if payload.direction == "asc"
        else sort_column.desc().nullslast()
    )
    entries = list(
        session.scalars(
            select(SpectrumCatalogEntry)
            .where(*filters)
            .order_by(ordering, SpectrumCatalogEntry.id.asc())
            .limit(payload.limit + 1)
        )
    )
    has_more = len(entries) > payload.limit
    page = entries[: payload.limit]
    next_cursor = (
        _encode_spectrum_cursor(
            payload.sort,
            payload.direction,
            getattr(page[-1], payload.sort),
            page[-1].id,
        )
        if has_more and page
        else None
    )
    return {
        "schema": "spectarr.spectrum-catalog",
        "schema_version": 2,
        "strategy": "persistent",
        "catalog": _spectrum_catalog_view(catalog),
        "total": total,
        "limit": payload.limit,
        "next_cursor": next_cursor,
        "items": [_spectrum_entry_view(entry) for entry in page],
    }


@router.get("/artifacts/{artifact_id}/spectra/{entry_id}", tags=["spectra"])
async def get_catalog_spectrum(
    artifact_id: str,
    entry_id: str,
    session: SessionDep,
    storage: StorageDep,
    spectrum_reader: SpectrumReaderDep,
) -> dict:
    entry = session.scalar(
        select(SpectrumCatalogEntry)
        .join(SpectrumCatalog, SpectrumCatalogEntry.catalog_id == SpectrumCatalog.id)
        .where(
            SpectrumCatalogEntry.id == entry_id,
            SpectrumCatalog.artifact_id == artifact_id,
            SpectrumCatalog.status == "ready",
        )
    )
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Spectrum catalog entry not found")
    payload = await get_artifact_spectrum(
        artifact_id,
        session,
        storage,
        spectrum_reader,
        ms_level=entry.ms_level,
        index=None if entry.native_id else entry.ms_level_index,
        scan_number=None,
        native_id=entry.native_id,
    )
    metadata = payload.get("metadata")
    if isinstance(metadata, dict):
        catalog_metadata = {
            "ms_level": entry.ms_level,
            "native_id": entry.native_id,
            "scan_number": entry.scan_number,
            "rt": entry.retention_time_seconds,
        }
        payload = {
            **payload,
            "metadata": {
                **metadata,
                **{
                    key: value
                    for key, value in catalog_metadata.items()
                    if value is not None
                },
            },
        }
    return payload


@router.get("/artifacts/{artifact_id}/spectra", tags=["spectra"])
async def browse_artifact_spectra(
    artifact_id: str,
    session: SessionDep,
    storage: StorageDep,
    spectrum_reader: SpectrumReaderDep,
    ms_level: int = Query(1, ge=1, le=2),
    offset: int = Query(0, ge=0, le=10_000_000),
    limit: int = Query(25, ge=1, le=100),
    rt_seconds: float | None = Query(None, ge=0),
    scan_number: int | None = Query(None, ge=0),
    native_id: str | None = Query(None, min_length=1, max_length=2048),
    precursor_mz: float | None = Query(None, ge=0),
) -> dict:
    artifact = fetch_or_404(session, Artifact, artifact_id)
    if artifact.state == ArtifactState.MISSING:
        raise HTTPException(
            status.HTTP_410_GONE,
            "Artifact content was purged and can be regenerated",
        )
    if not artifact.library_path:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Artifact has not been materialized in the library",
        )
    finders = [
        rt_seconds is not None,
        scan_number is not None,
        native_id is not None,
        precursor_mz is not None,
    ]
    if sum(finders) > 1:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Choose only one spectrum catalog search",
        )
    source = storage.resolve_library(artifact.library_path)
    if not source.exists():
        raise HTTPException(
            status.HTTP_410_GONE, "Artifact library content is missing"
        )
    if not source.is_relative_to(storage.root):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Spectrum reader requires the library to be located inside the shared storage root",
        )
    payload = {
        "relative_path": source.relative_to(storage.root).as_posix(),
        "ms_level": ms_level,
        "offset": offset,
        "limit": limit,
        "rt_seconds": rt_seconds,
        "scan_number": scan_number,
        "native_id": native_id,
        "precursor_mz": precursor_mz,
        "source_format": artifact.format,
    }
    try:
        return await spectrum_reader.catalog(payload)
    except SpectrumReaderError as error:
        mapped_status = (
            error.status
            if error.status in {400, 403, 404, 409, 422, 502, 503, 504}
            else 502
        )
        raise HTTPException(mapped_status, str(error)) from error


@router.get("/artifacts/{artifact_id}/spectrum", tags=["spectra"])
async def get_artifact_spectrum(
    artifact_id: str,
    session: SessionDep,
    storage: StorageDep,
    spectrum_reader: SpectrumReaderDep,
    ms_level: int = Query(1, ge=1, le=2),
    index: int | None = Query(None, ge=0, le=10_000_000),
    scan_number: int | None = Query(None, ge=0),
    native_id: str | None = Query(None, min_length=1, max_length=2048),
) -> dict:
    artifact = fetch_or_404(session, Artifact, artifact_id)
    if artifact.state == ArtifactState.MISSING:
        raise HTTPException(status.HTTP_410_GONE, "Artifact content was purged and can be regenerated")
    if not artifact.library_path:
        raise HTTPException(status.HTTP_409_CONFLICT, "Artifact has not been materialized in the library")
    selectors = [index is not None, scan_number is not None, native_id is not None]
    if sum(selectors) > 1:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Choose only one of index, scan_number, or native_id",
        )
    if not any(selectors):
        index = 0
    source = storage.resolve_library(artifact.library_path)
    if not source.exists():
        raise HTTPException(status.HTTP_410_GONE, "Artifact library content is missing")
    if not source.is_relative_to(storage.root):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Spectrum reader requires the library to be located inside the shared storage root",
        )
    payload = {
        "relative_path": source.relative_to(storage.root).as_posix(),
        "ms_level": ms_level,
        "index": index,
        "scan_number": scan_number,
        "native_id": native_id,
        "source_format": artifact.format,
    }
    try:
        return await spectrum_reader.read(payload)
    except SpectrumReaderError as error:
        mapped_status = error.status if error.status in {400, 403, 404, 409, 422, 502, 503, 504} else 502
        raise HTTPException(mapped_status, str(error)) from error


@router.get("/artifacts/{artifact_id}/download", tags=["artifacts"])
def download_artifact(artifact_id: str, session: SessionDep, storage: StorageDep):
    artifact = fetch_or_404(session, Artifact, artifact_id)
    if artifact.state == ArtifactState.MISSING:
        raise HTTPException(status.HTTP_410_GONE, "Artifact content was purged and can be regenerated")
    path = storage.resolve(artifact.storage_key)
    if not path.exists():
        raise HTTPException(status.HTTP_410_GONE, "Artifact content is missing")
    if path.is_dir():
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Directory bundles must be accessed through their managed storage location",
        )
    def content_stream():
        with path.open("rb") as handle:
            while chunk := handle.read(8 * 1024 * 1024):
                yield chunk

    encoded_filename = quote(artifact.original_filename)
    return StreamingResponse(
        content_stream(),
        media_type="application/octet-stream",
        headers={"Content-Disposition": "attachment", "X-Spectarr-Filename": encoded_filename},
    )


@router.get("/artifacts/{artifact_id}/location", tags=["artifacts"])
def artifact_location(
    artifact_id: str,
    session: SessionDep,
    storage: StorageDep,
    _worker_auth: WorkerAuthDep,
) -> dict:
    artifact = fetch_or_404(session, Artifact, artifact_id)
    if artifact.state == ArtifactState.MISSING:
        raise HTTPException(status.HTTP_410_GONE, "Artifact content was purged and can be regenerated")
    if not artifact.library_path:
        raise HTTPException(status.HTTP_409_CONFLICT, "Artifact has not been materialized in the library")
    path = storage.resolve_library(artifact.library_path)
    if not path.exists():
        raise HTTPException(status.HTTP_410_GONE, "Artifact library content is missing")
    return {
        "artifact_id": artifact.id,
        "path": str(path),
        "relative_path": path.relative_to(storage.root).as_posix()
        if path.is_relative_to(storage.root)
        else artifact.library_path,
        "library_path": artifact.library_path,
        "filename": artifact.original_filename,
        "is_bundle": path.is_dir(),
        "sha256": artifact.sha256,
    }


@router.get("/artifacts/{artifact_id}/access", response_model=ArtifactAccessRead, tags=["artifacts"])
def artifact_access(artifact_id: str, session: SessionDep, storage: StorageDep) -> ArtifactAccessRead:
    """Resolve file access with the caller's normal project read permissions."""
    return artifact_access_view(fetch_or_404(session, Artifact, artifact_id), storage)


@router.post(
    "/runs/{run_id}/artifacts/upload",
    response_model=ArtifactRead,
    status_code=status.HTTP_201_CREATED,
    tags=["artifacts"],
)
def upload_artifact(
    run_id: str,
    request: Request,
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    file: Annotated[UploadFile, File()],
    role: Annotated[ArtifactRole, Form()] = ArtifactRole.SOURCE,
    format: Annotated[str | None, Form()] = None,
    parent_artifact_id: Annotated[str | None, Form()] = None,
    recipe_id: Annotated[str | None, Form()] = None,
    recipe_fingerprint_value: Annotated[str | None, Form(alias="recipe_fingerprint")] = None,
    expected_sha256: Annotated[str | None, Form()] = None,
    metadata_json_value: Annotated[str | None, Form(alias="metadata_json")] = None,
    x_spectarr_worker_token: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[UUID | None, Header()] = None,
) -> Artifact:
    fetch_or_404(session, Run, run_id)
    if role == ArtifactRole.DERIVED:
        require_worker_token(settings, request, x_spectarr_worker_token)
    if file.size is not None and file.size > settings.max_upload_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Upload exceeds configured size limit")
    validate_derivation_links(session, run_id, parent_artifact_id, recipe_id)
    stored = storage.ingest_stream(file.file)
    if expected_sha256 and not secrets.compare_digest(stored.sha256, expected_sha256.lower()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Uploaded artifact checksum does not match")
    try:
        metadata_json = json.loads(metadata_json_value) if metadata_json_value else {}
    except json.JSONDecodeError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "metadata_json must be valid JSON") from error
    if not isinstance(metadata_json, dict):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "metadata_json must be an object")
    return create_artifact_record(
        session,
        storage=storage,
        run_id=run_id,
        stored=stored,
        filename=file.filename or "unnamed",
        role=role,
        artifact_format=format or infer_format(file.filename or ""),
        parent_artifact_id=parent_artifact_id,
        recipe_id=recipe_id,
        recipe_fingerprint=recipe_fingerprint_value,
        metadata_json=metadata_json,
        artifact_id=import_record_id(request, idempotency_key, f"source:{run_id}"),
    )


@router.post(
    "/runs/{run_id}/artifacts/import",
    response_model=ArtifactRead,
    status_code=status.HTTP_201_CREATED,
    tags=["artifacts"],
)
def import_artifact(
    run_id: str,
    payload: PathImportRequest,
    request: Request,
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    idempotency_key: Annotated[UUID | None, Header()] = None,
) -> Artifact:
    fetch_or_404(session, Run, run_id)
    source = require_allowed_import_path(payload.source_path, settings)
    validate_derivation_links(session, run_id, payload.parent_artifact_id, payload.recipe_id)
    try:
        stored = storage.ingest_path(source)
    except (OSError, ValueError) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    return create_artifact_record(
        session,
        storage=storage,
        run_id=run_id,
        stored=stored,
        filename=source.name,
        role=payload.role,
        artifact_format=payload.format or infer_format(source.name),
        parent_artifact_id=payload.parent_artifact_id,
        recipe_id=payload.recipe_id,
        recipe_fingerprint=payload.recipe_fingerprint,
        metadata_json=payload.metadata_json,
        artifact_id=import_record_id(request, idempotency_key, f"source:{run_id}"),
    )


@router.post(
    "/runs/{run_id}/derivatives",
    response_model=JobRead,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["processing"],
)
def request_derivative(run_id: str, payload: DerivativeRequest, session: SessionDep) -> Job:
    fetch_or_404(session, Run, run_id)
    artifact = (
        fetch_or_404(session, Artifact, payload.input_artifact_id)
        if payload.input_artifact_id
        else session.scalar(
            select(Artifact)
            .where(
                Artifact.run_id == run_id,
                Artifact.role == ArtifactRole.SOURCE,
                Artifact.state == ArtifactState.READY,
            )
            .order_by(Artifact.created_at.desc())
        )
    )
    if artifact is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Run has no ready source artifact")
    if artifact.state != ArtifactState.READY:
        raise HTTPException(status.HTTP_409_CONFLICT, "Input artifact is not ready")
    if artifact.run_id != run_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Input artifact belongs to a different run")
    recipe = fetch_or_404(session, ConversionRecipe, payload.recipe_id) if payload.recipe_id else None
    if recipe is None and payload.format:
        recipe = builtin_profile_for_format(session, payload.format)
        recipe = recipe or session.scalar(
            select(ConversionRecipe).where(ConversionRecipe.name == f"default-{payload.format.lower()}")
        )
        if recipe is None:
            recipe = commit_or_conflict(
                session,
                ConversionRecipe(
                    name=f"default-{payload.format.lower()}",
                    description=f"Default {payload.format} conversion profile.",
                    converter="rawbridge",
                    output_format=payload.format,
                    parameters={
                        "filters": [],
                        "mz_precision": 64,
                        "intensity_precision": 32,
                        "compression": "zlib",
                        "indexed": True,
                    },
                ),
            )
    if recipe is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "A valid recipe is required")
    if not recipe.enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Conversion recipe is disabled")
    fingerprint = recipe_fingerprint(artifact.sha256, recipe, payload.parameters)
    existing_artifact = session.scalar(
        select(Artifact).where(
            Artifact.run_id == run_id,
            Artifact.recipe_fingerprint == fingerprint,
            Artifact.state == ArtifactState.READY,
        )
    )
    if existing_artifact:
        return commit_or_conflict(
            session,
            Job(
                kind="convert",
                state=JobState.SUCCEEDED,
                input_artifact_id=artifact.id,
                output_artifact_id=existing_artifact.id,
                recipe_id=recipe.id,
                progress=1.0,
                parameters={
                    "recipe_fingerprint": fingerprint,
                    "recipe_revision": recipe.revision,
                    "recipe_snapshot": recipe_snapshot(recipe),
                    **payload.parameters,
                },
                finished_at=datetime.now(timezone.utc),
            ),
        )
    existing_job = session.scalar(
        select(Job).where(
            Job.state.in_([JobState.QUEUED, JobState.RUNNING]),
            Job.input_artifact_id == artifact.id,
            Job.recipe_id == recipe.id,
        )
    )
    if existing_job and existing_job.parameters.get("recipe_fingerprint") == fingerprint:
        return existing_job
    return commit_or_conflict(
        session,
        Job(
            kind="convert",
            input_artifact_id=artifact.id,
            recipe_id=recipe.id,
            parameters={
                "recipe_fingerprint": fingerprint,
                "recipe_revision": recipe.revision,
                "recipe_snapshot": recipe_snapshot(recipe),
                **payload.parameters,
            },
        ),
    )


@router.post("/jobs", response_model=JobRead, status_code=status.HTTP_201_CREATED, tags=["jobs"])
def create_job(payload: JobCreate, session: SessionDep) -> Job:
    if payload.input_artifact_id:
        fetch_or_404(session, Artifact, payload.input_artifact_id)
    if payload.recipe_id:
        fetch_or_404(session, ConversionRecipe, payload.recipe_id)
    return commit_or_conflict(session, Job(**payload.model_dump()))


JOB_GROUPS = {
    "active": (JobState.QUEUED, JobState.RUNNING),
    "failed": (JobState.FAILED,),
    "finished": (JobState.SUCCEEDED, JobState.CANCELLED),
}


def requeue_job(job: Job) -> None:
    job.state = JobState.QUEUED
    job.error = None
    job.progress = 0
    job.started_at = None
    job.finished_at = None
    job.worker_id = None
    job.lease_expires_at = None
    # A person asking again gets a fresh set of attempts.
    if job.attempts >= job.max_attempts:
        job.attempts = 0


@router.get("/jobs", tags=["jobs"])
def list_jobs(
    request: Request,
    session: SessionDep,
    state: JobState | None = None,
    kind: str | None = None,
    claimable: bool = False,
    group: Literal["active", "failed", "finished"] | None = None,
    search: str | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    page: bool = False,
) -> list[dict] | dict:
    query = (
        select(Job)
        .options(
            joinedload(Job.input_artifact).joinedload(Artifact.run).joinedload(Run.experiment),
            joinedload(Job.recipe),
        )
        .where(visibility(request.state.principal, Job))
        .order_by(Job.created_at.desc(), Job.id)
    )
    if claimable:
        now = datetime.now(timezone.utc)
        query = query.where(
            Job.attempts < Job.max_attempts,
            or_(
                Job.state == JobState.QUEUED,
                and_(Job.state == JobState.RUNNING, Job.lease_expires_at < now),
            ),
        )
    elif state:
        query = query.where(Job.state == state)
    if kind:
        query = query.where(Job.kind == kind)
    if search and search.strip():
        query = query.where(
            Job.input_artifact.has(
                Artifact.run.has(Run.name.icontains(search.strip(), autoescape=True))
            )
        )
    if not page:
        if group:
            query = query.where(Job.state.in_(JOB_GROUPS[group]))
        return [job_view(job) for job in session.scalars(query.offset(offset).limit(limit))]
    # Counts cover every group, so the page can label its filters.
    matching = query.with_only_columns(Job.state, func.count(Job.id)).options(lazyload("*")).order_by(None)
    states = {str(state): count for state, count in session.execute(matching.group_by(Job.state))}
    counts = {name: sum(states.get(state.value, 0) for state in members) for name, members in JOB_GROUPS.items()}
    if group:
        query = query.where(Job.state.in_(JOB_GROUPS[group]))
        if group == "active":
            # The running job is what people look for first.
            query = query.order_by(None).order_by((Job.state != JobState.RUNNING), Job.created_at, Job.id)
    total = counts[group] if group else sum(counts.values())
    rows = [job_view(job) for job in session.scalars(query.offset(offset).limit(limit))]
    following = offset + len(rows)
    return {
        "items": rows,
        "total": total,
        "next_offset": following if following < total else None,
        "counts": {**counts, "running": states.get(JobState.RUNNING.value, 0)},
    }


@router.post("/jobs/retry-failed", tags=["jobs"])
def retry_failed_jobs(request: Request, session: SessionDep) -> dict:
    jobs = list(session.scalars(
        select(Job).where(Job.state == JobState.FAILED, visibility(request.state.principal, Job, write=True))
    ))
    for job in jobs:
        requeue_job(job)
    session.commit()
    return {"count": len(jobs)}


@router.post("/jobs/cancel-queued", tags=["jobs"])
def cancel_queued_jobs(request: Request, session: SessionDep) -> dict:
    cancelled = session.scalars(
        update(Job)
        .where(Job.state == JobState.QUEUED, visibility(request.state.principal, Job, write=True))
        .values(state=JobState.CANCELLED, finished_at=datetime.now(timezone.utc), lease_expires_at=None)
        .returning(Job.id)
        .execution_options(synchronize_session=False)
    ).all()
    session.commit()
    return {"count": len(cancelled)}


@router.get("/jobs/{job_id}", response_model=JobRead, tags=["jobs"])
def get_job(job_id: str, session: SessionDep) -> Job:
    return fetch_or_404(session, Job, job_id)


@router.post("/jobs/{job_id}/claim", response_model=JobRead, tags=["jobs"])
def claim_job(
    job_id: str,
    session: SessionDep,
    settings: SettingsDep,
    _worker_auth: WorkerAuthDep,
    x_spectarr_worker_id: Annotated[str | None, Header()] = None,
) -> Job:
    now = datetime.now(timezone.utc)
    lease_expires_at = now + timedelta(seconds=max(30, settings.job_lease_seconds))
    result = session.execute(
        update(Job)
        .where(
            Job.id == job_id,
            Job.attempts < Job.max_attempts,
            or_(
                Job.state == JobState.QUEUED,
                and_(Job.state == JobState.RUNNING, Job.lease_expires_at < now),
            ),
        )
        .values(
            state=JobState.RUNNING,
            attempts=Job.attempts + 1,
            started_at=now,
            worker_id=x_spectarr_worker_id or "anonymous-worker",
            lease_expires_at=lease_expires_at,
        )
    )
    if result.rowcount != 1:
        session.rollback()
        fetch_or_404(session, Job, job_id)
        raise HTTPException(status.HTTP_409_CONFLICT, "Job is not claimable")
    session.commit()
    return fetch_or_404(session, Job, job_id)


@router.post("/jobs/{job_id}/heartbeat", response_model=JobRead, tags=["jobs"])
def heartbeat_job(
    job_id: str,
    session: SessionDep,
    settings: SettingsDep,
    _worker_auth: WorkerAuthDep,
    x_spectarr_worker_id: Annotated[str | None, Header()] = None,
) -> Job:
    job = fetch_or_404(session, Job, job_id)
    worker_id = x_spectarr_worker_id or "anonymous-worker"
    if job.state != JobState.RUNNING or job.worker_id != worker_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Job is not leased to this worker")
    job.lease_expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(30, settings.job_lease_seconds))
    session.commit()
    session.refresh(job)
    return job


@router.patch("/jobs/{job_id}", response_model=JobRead, tags=["jobs"])
def update_job(
    job_id: str,
    payload: JobUpdate,
    session: SessionDep,
    _worker_auth: WorkerAuthDep,
    x_spectarr_worker_id: Annotated[str | None, Header()] = None,
) -> Job:
    job = fetch_or_404(session, Job, job_id)
    worker_id = x_spectarr_worker_id or "anonymous-worker"
    leased = job.state == JobState.RUNNING and job.worker_id == worker_id
    # A worker may still be reporting on an attempt that was cancelled or put back in the queue.
    if not leased and (job.state == JobState.RUNNING or job.attempts):
        raise HTTPException(status.HTTP_409_CONFLICT, "Job is not leased to this worker")
    values = payload.model_dump(exclude_unset=True)
    if (
        payload.state == JobState.SUCCEEDED
        and job.kind in {"convert", JobKind.CONVERT}
        and not payload.output_artifact_id
        and not job.output_artifact_id
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "A conversion job requires an output artifact")
    if payload.output_artifact_id:
        output = fetch_or_404(session, Artifact, payload.output_artifact_id)
        if job.input_artifact and output.run_id != job.input_artifact.run_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Output artifact belongs to a different run")
    for key, value in values.items():
        setattr(job, key, value)
    now = datetime.now(timezone.utc)
    if payload.state == JobState.RUNNING and job.started_at is None:
        job.started_at = now
    if payload.state in {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED}:
        job.finished_at = now
        job.lease_expires_at = None
        if payload.state == JobState.SUCCEEDED:
            job.progress = 1.0
    session.commit()
    session.refresh(job)
    return job


@router.post("/jobs/{job_id}/cancel", response_model=JobRead, tags=["jobs"])
def cancel_queued_job(job_id: str, session: SessionDep) -> Job:
    job = fetch_or_404(session, Job, job_id)
    if job.state == JobState.CANCELLED:
        return job
    cancelled = session.scalar(
        update(Job)
        .where(Job.id == job_id, Job.state == JobState.QUEUED)
        .values(state=JobState.CANCELLED, finished_at=datetime.now(timezone.utc), lease_expires_at=None)
        .returning(Job.id)
    )
    if cancelled is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only queued jobs can be cancelled here. Refresh to see its current state.")
    session.commit()
    session.refresh(job)
    return job


@router.post("/jobs/{job_id}/retry", response_model=JobRead, tags=["jobs"])
def retry_job(job_id: str, session: SessionDep) -> Job:
    job = fetch_or_404(session, Job, job_id)
    if job.state not in {JobState.FAILED, JobState.CANCELLED}:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only failed or cancelled jobs can be retried")
    requeue_job(job)
    session.commit()
    session.refresh(job)
    return job


@router.post(
    "/runs/{run_id}/annotations",
    response_model=AnnotationRead,
    status_code=status.HTTP_201_CREATED,
    tags=["runs"],
)
def create_annotation(run_id: str, payload: AnnotationCreate, session: SessionDep) -> RunAnnotation:
    fetch_or_404(session, Run, run_id)
    return commit_or_conflict(session, RunAnnotation(run_id=run_id, **payload.model_dump()))


@router.get("/runs/{run_id}/annotations", response_model=list[AnnotationRead], tags=["runs"])
def list_annotations(run_id: str, session: SessionDep) -> list[RunAnnotation]:
    fetch_or_404(session, Run, run_id)
    return list(
        session.scalars(
            select(RunAnnotation).where(RunAnnotation.run_id == run_id).order_by(RunAnnotation.created_at)
        )
    )


def create_artifact_record(
    session: Session,
    *,
    storage: LocalArtifactStorage,
    run_id: str,
    stored: StoredObject,
    filename: str,
    role: ArtifactRole,
    artifact_format: str,
    parent_artifact_id: str | None,
    recipe_id: str | None,
    recipe_fingerprint: str | None = None,
    metadata_json: dict | None = None,
    artifact_id: str | None = None,
) -> Artifact:
    artifact = Artifact(
        run_id=run_id,
        parent_artifact_id=parent_artifact_id,
        recipe_id=recipe_id,
        role=role,
        state=ArtifactState.READY,
        format=artifact_format,
        original_filename=filename,
        storage_key=stored.key,
        byte_size=stored.byte_size,
        sha256=stored.sha256,
        bundle_manifest=stored.manifest,
        recipe_fingerprint=recipe_fingerprint,
        metadata_json=metadata_json or {},
        immutable=True,
        **({"id": artifact_id} if artifact_id else {}),
    )
    if artifact_id and (existing := session.get(Artifact, artifact_id)):
        return recover_import_artifact(session, storage, existing, artifact)
    try:
        session.add(artifact)
        session.flush()
        materializer = LibraryMaterializer(storage)
        materializer.materialize_artifact(artifact)
        materializer.write_catalog(session)
        session.commit()
        session.refresh(artifact)
    except IntegrityError as error:
        session.rollback()
        if artifact_id and (existing := session.get(Artifact, artifact_id)):
            return recover_import_artifact(session, storage, existing, artifact)
        raise HTTPException(status.HTTP_409_CONFLICT, "A record with these values already exists") from error
    schedule_source_pipeline(session, artifact)
    session.refresh(artifact)
    return artifact


def recover_import_artifact(
    session: Session, storage: LocalArtifactStorage, existing: Artifact, requested: Artifact
) -> Artifact:
    fields = (
        "run_id", "role", "format", "original_filename", "sha256", "byte_size", "state",
        "parent_artifact_id", "recipe_id", "recipe_fingerprint",
    )
    if any(getattr(existing, key) != getattr(requested, key) for key in fields):
        raise HTTPException(status.HTTP_409_CONFLICT, "Import key already belongs to a different artifact")
    if any(existing.metadata_json.get(key) != value for key, value in requested.metadata_json.items()):
        raise HTTPException(status.HTTP_409_CONFLICT, "Import key already belongs to different artifact metadata")
    LibraryMaterializer(storage).materialize_artifact(existing)
    schedule_source_pipeline(session, existing)
    session.refresh(existing)
    return existing


def validate_derivation_links(
    session: Session, run_id: str, parent_artifact_id: str | None, recipe_id: str | None
) -> None:
    if parent_artifact_id:
        parent = fetch_or_404(session, Artifact, parent_artifact_id)
        if parent.run_id != run_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Parent artifact belongs to a different run")
    if recipe_id:
        fetch_or_404(session, ConversionRecipe, recipe_id)


def require_allowed_import_path(raw_path: str, settings: Settings) -> Path:
    try:
        source = Path(raw_path).expanduser().resolve(strict=True)
    except OSError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Import source does not exist") from error
    roots = [root.expanduser().resolve(strict=False) for root in settings.import_roots]
    if not roots or not any(source.is_relative_to(root) for root in roots):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Import source is outside configured import roots")
    return source


def infer_format(filename: str) -> str:
    lower = filename.lower()
    known_suffixes = {
        ".mzml.gz": "mzML",
        ".mzml": "mzML",
        ".mzxml": "mzXML",
        ".mgf.gz": "MGF",
        ".mgf": "MGF",
        ".ms2.gz": "MS2",
        ".ms2": "MS2",
        ".msp.gz": "MSP",
        ".msp": "MSP",
        ".wiff": "WIFF",
        ".raw": "RAW",
        ".d": "vendor_directory",
    }
    for suffix, format_name in known_suffixes.items():
        if lower.endswith(suffix):
            return format_name
    return "unknown"


def recipe_fingerprint(source_sha256: str, recipe: ConversionRecipe, overrides: dict) -> str:
    payload = {
        "source_sha256": source_sha256,
        "converter": recipe.converter,
        "converter_version": recipe.converter_version,
        "output_format": recipe.output_format,
        "parameters": recipe.parameters,
        "overrides": overrides,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(canonical).hexdigest()


def artifact_view(artifact: Artifact) -> dict:
    status_name = {
        ArtifactState.READY: "verified",
        ArtifactState.STAGING: "generating",
        ArtifactState.VALIDATING: "generating",
        ArtifactState.FAILED: "failed",
        ArtifactState.QUARANTINED: "failed",
        ArtifactState.MISSING: "purged",
        "ready": "verified",
        "staging": "generating",
        "validating": "generating",
        "failed": "failed",
        "quarantined": "failed",
        "missing": "purged",
    }.get(artifact.state, "failed")
    return {
        "id": artifact.id,
        "name": artifact.original_filename,
        "format": dashboard_format(artifact.format),
        "role": artifact.role,
        "sizeBytes": artifact.byte_size,
        "checksum": f"sha256:{artifact.sha256}",
        "status": status_name,
        "libraryPath": artifact.library_path,
        "materializationMode": artifact.materialization_mode,
        "isDirectory": artifact.bundle_manifest is not None,
    }


def run_view_options() -> tuple:
    return (
        joinedload(Run.experiment).joinedload(Experiment.project),
        joinedload(Run.sample),
        joinedload(Run.instrument),
        selectinload(Run.sample_links).joinedload(RunSample.sample),
        selectinload(Run.artifacts).selectinload(Artifact.extraction_results),
        selectinload(Run.artifacts).selectinload(Artifact.jobs_as_input),
    )


def run_view(run: Run, *, full: bool = False) -> dict:
    """Describe a run. Only a single-run view includes the full extraction payload."""
    artifacts = list(run.artifacts)
    source = next(
        (
            artifact
            for artifact in artifacts
            if artifact.role == ArtifactRole.SOURCE and artifact.state == ArtifactState.READY
        ),
        None,
    )
    latest_extraction, selection_reason = select_run_extraction(run)
    latest_jobs: dict[tuple[str, str, str | None], Job] = {}
    for artifact in artifacts:
        for job in artifact.jobs_as_input:
            key = (artifact.id, str(job.kind), job.recipe_id)
            previous = latest_jobs.get(key)
            if previous is None or job.updated_at > previous.updated_at:
                latest_jobs[key] = job
    active_jobs = [
        job
        for job in latest_jobs.values()
        if job.state in {JobState.QUEUED, JobState.RUNNING, "queued", "running"}
    ]
    failed_jobs = [
        job for job in latest_jobs.values() if job.state in {JobState.FAILED, "failed"}
    ]
    if active_jobs:
        run_status = "processing"
    elif failed_jobs and latest_extraction is None:
        run_status = "failed"
    elif failed_jobs:
        run_status = "warning"
    else:
        run_status = "ready" if source else "warning"
    metadata = run_metadata(run, latest_extraction)
    sample_links = [
        {
            "id": link.id,
            "sample_id": link.sample_id,
            "sample_name": link.sample.name,
            "position": link.position,
            "label": link.label,
            "role": link.role,
            "metadata_json": link.metadata_json,
        }
        for link in run.sample_links
    ]
    if not sample_links and run.sample:
        sample_links = [
            {
                "id": None,
                "sample_id": run.sample.id,
                "sample_name": run.sample.name,
                "position": 0,
                "label": "label free sample",
                "role": "analyte",
                "metadata_json": {},
            }
        ]
    return {
        "id": run.id,
        "name": run.name,
        "experiment_id": run.experiment_id,
        "projectId": run.experiment.project_id,
        "sample_id": run.sample_id,
        "sample_links": sample_links,
        "instrument_id": run.instrument_id,
        "source_class": run.source_class,
        "metadata_json": metadata,
        "assignment_status": run.assignment_status,
        "created_at": run.created_at,
        "updated_at": run.updated_at,
        "projectName": run.experiment.project.name,
        "experimentName": run.experiment.name,
        "sampleName": ", ".join(link["sample_name"] for link in sample_links) or "Unassigned",
        "instrument": run.instrument.name if run.instrument else "Unknown",
        "acquiredAt": run.acquired_at.isoformat() if run.acquired_at else None,
        "importedAt": run.created_at.isoformat(),
        "status": run_status,
        "sourceFormat": dashboard_format(source.format) if source else "RAW",
        "sizeBytes": sum(
            artifact.byte_size for artifact in artifacts if artifact.state == ArtifactState.READY
        ),
        "spectraCount": metadata.get("spectra_count"),
        "ms2Count": metadata.get("ms2_count"),
        "durationMinutes": metadata.get("duration_minutes"),
        "artifacts": [artifact_view(artifact) for artifact in artifacts],
        "processing_jobs": [
            {
                "id": job.id,
                "kind": job.kind,
                "state": job.state,
                "progress": job.progress,
                "input_artifact_id": job.input_artifact_id,
                "output_format": (job.parameters.get("recipe_snapshot") or {}).get("output_format"),
                "detail": job.error or job.parameters.get("detail", ""),
                "created_at": job.created_at,
            }
            for job in sorted(latest_jobs.values(), key=lambda row: row.created_at, reverse=True)
        ],
        "summary_basis": summary_basis(latest_extraction, selection_reason),
        "latest_extraction": (
            {
                "id": latest_extraction.id,
                "artifact_id": latest_extraction.artifact_id,
                "artifact_name": latest_extraction.artifact.original_filename,
                "selection_reason": selection_reason,
                "schema_version": latest_extraction.schema_version,
                "extractor": latest_extraction.extractor,
                "extractor_version": latest_extraction.extractor_version,
                "result_type": latest_extraction.result_type,
                "payload": latest_extraction.payload if full else latest_extraction.summary,
                "warnings": latest_extraction.warnings,
                "created_at": latest_extraction.created_at.isoformat(),
                "updated_at": latest_extraction.updated_at.isoformat(),
            }
            if latest_extraction
            else None
        ),
    }


def project_views(session: Session, projects: list[Project]) -> list[dict]:
    if not projects:
        return []
    project_ids = [project.id for project in projects]
    run_counts = dict(session.execute(
        select(Experiment.project_id, func.count(Run.id))
        .join(Run, Run.experiment_id == Experiment.id)
        .where(Experiment.project_id.in_(project_ids))
        .group_by(Experiment.project_id)
    ).all())
    sizes = dict(session.execute(
        select(Experiment.project_id, func.sum(Artifact.byte_size))
        .join(Run, Run.experiment_id == Experiment.id)
        .join(Artifact, Artifact.run_id == Run.id)
        .where(Experiment.project_id.in_(project_ids), Artifact.state == ArtifactState.READY)
        .group_by(Experiment.project_id)
    ).all())
    documents = {
        row.project_id: {
            "status": row.status,
            "revision": row.revision,
            "row_count": row.row_count,
            "source_filename": row.source_filename,
        }
        for row in session.execute(
            select(
                SdrfDocument.project_id, SdrfDocument.status, SdrfDocument.revision,
                SdrfDocument.source_filename, func.count(SdrfRow.id).label("row_count"),
            )
            .outerjoin(SdrfRow, SdrfRow.document_id == SdrfDocument.id)
            .where(SdrfDocument.project_id.in_(project_ids))
            .group_by(
                SdrfDocument.project_id, SdrfDocument.status, SdrfDocument.revision,
                SdrfDocument.source_filename,
            )
        )
    }
    return [
        {
            "id": project.id,
            "name": project.name,
            "description": project.description,
            "system_key": project.system_key,
            "metadata_json": project.metadata_json,
            "sdrf": documents.get(project.id),
            "created_at": project.created_at,
            "updated_at": project.updated_at,
            "runCount": run_counts.get(project.id, 0),
            "sizeBytes": sizes.get(project.id, 0),
            "updatedAt": project.updated_at.isoformat(),
        }
        for project in projects
    ]


def assign_runs(
    session: Session,
    storage: LocalArtifactStorage,
    request: Request,
    runs: list[Run],
    experiment_id: str,
    sample_id: str | None,
) -> list[Run]:
    principal = request.state.principal
    if principal.user_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "A user credential is required to assign runs")
    require_visible(session, principal, Experiment, [experiment_id], write=True)
    require_visible(session, principal, Run, [run.id for run in runs], write=True)
    destination = fetch_or_404(session, Experiment, experiment_id)
    if destination.project.system_key:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Runs cannot be assigned to a system inbox")
    sample = fetch_or_404(session, Sample, sample_id) if sample_id else None
    if sample and sample.experiment_id != destination.id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Sample belongs to a different experiment")

    materializer = LibraryMaterializer(storage)
    old_projects: set[Project] = set()
    old_paths: list[str] = []
    new_paths: list[str] = []
    old_manifests: list[str] = []
    try:
        for run in runs:
            old_project = run.experiment.project
            old_projects.add(old_project)
            old_manifests.append(materializer.run_manifest_key(run))
            previous_experiment_id = run.experiment_id
            previous_project_id = old_project.id
            for artifact in run.artifacts:
                if artifact.library_path:
                    old_paths.append(artifact.library_path)
                artifact.library_path = None
                artifact.materialization_mode = None
            run.experiment = destination
            run.sample = sample
            run.sample_links.clear()
            if sample:
                run.sample_links.append(RunSample(sample=sample, position=0))
            run.assignment_status = "assigned"
            session.flush()
            for artifact in run.artifacts:
                new_paths.append(materializer.materialize_artifact(artifact))
            session.add(
                AuditLog(
                    actor_type=principal.actor_type,
                    actor_id=principal.actor_id,
                    action="run.assigned",
                    resource_type="run",
                    resource_id=run.id,
                    project_id=destination.project_id,
                    details={
                        "from_project_id": previous_project_id,
                        "from_experiment_id": previous_experiment_id,
                        "to_project_id": destination.project_id,
                        "to_experiment_id": destination.id,
                        "sample_id": sample.id if sample else None,
                    },
                    request_id=request.headers.get("X-Request-ID"),
                )
            )
        session.commit()
    except Exception:
        session.rollback()
        for path in new_paths:
            storage.remove_library_key(path)
        for project in old_projects | {destination.project}:
            materializer.write_project_manifest(project)
        materializer.write_catalog(session)
        raise

    for path in old_paths:
        if path not in new_paths:
            storage.remove_library_key(path)
    for manifest in old_manifests:
        current_manifests = {materializer.run_manifest_key(run) for run in runs}
        if manifest not in current_manifests:
            storage.remove_library_key(manifest)
    for run in runs:
        session.refresh(run)
        materializer.write_run_manifest(run)
        for artifact in run.artifacts:
            if artifact.role == ArtifactRole.SOURCE and artifact.state == ArtifactState.READY:
                schedule_source_pipeline(session, artifact)
    for project in old_projects | {destination.project}:
        materializer.write_project_manifest(project)
    materializer.write_catalog(session)
    return runs


def job_view(job: Job) -> dict:
    state = job.state.value if isinstance(job.state, JobState) else str(job.state)
    frontend_state = "complete" if state == "succeeded" else state
    run = job.input_artifact.run if job.input_artifact else None
    return {
        "id": job.id,
        "run_id": run.id if run else None,
        "project_id": run.experiment.project_id if run and run.experiment else None,
        "output_format": job.recipe.output_format if job.recipe else job.parameters.get("output_format"),
        "kind": job.kind,
        "state": job.state,
        "status": frontend_state,
        "input_artifact_id": job.input_artifact_id,
        "output_artifact_id": job.output_artifact_id,
        "recipe_id": job.recipe_id,
        "runName": run.name if run else "System",
        "progress": round(job.progress * 100),
        "detail": job.error or job.parameters.get("detail", job.kind),
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "parameters": job.parameters,
        "error": job.error,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        "createdAt": job.created_at.isoformat(),
    }


def dashboard_format(format_name: str) -> str:
    normalized = format_name.lower()
    return {
        "raw": "RAW",
        "wiff": "RAW",
        "vendor_directory": "RAW",
        "mzml": "mzML",
        "mzxml": "mzXML",
        "mgf": "MGF",
        "ms2": "MS2",
        "msp": "MSP",
        "parquet": "Parquet",
    }.get(normalized, format_name)
