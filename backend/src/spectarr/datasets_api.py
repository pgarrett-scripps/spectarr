"""Set what is known about runs, manage the datasets they come from, and export SDRF."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from .api import SessionDep, StorageDep, checked_description, fetch_or_404
from .auth import read_operation, require_visible, visibility
from .config import get_settings
from .database import lock_for_change
from .datasets import PRIDE_ID, file_in_use, read_file, set_dataset, store_file, update_datasets
from .models import Dataset, Run
from .run_values import clean_values, refresh_run, set_values
from .schemas import DatasetChoice, RunSelection, RunValuesWrite
from .sdrf import MAX_SDRF_BYTES, export

router = APIRouter()


def selected_runs(session: SessionDep, request: Request, run_ids: list[str], *, write: bool = False) -> list[Run]:
    ids = list(dict.fromkeys(run_ids))
    runs = list(session.scalars(select(Run).where(Run.id.in_(ids)).options(selectinload(Run.artifacts))))
    if len(runs) != len(ids):
        raise HTTPException(404, "One or more runs were not found")
    require_visible(session, request.state.principal, Run, ids, write=write)
    return runs


@router.patch("/runs/values", tags=["runs"])
def set_run_values(payload: RunValuesWrite, request: Request, session: SessionDep, storage: StorageDep) -> dict:
    """Set the dataset or values of several runs at once. Only what is named here changes."""
    lock_for_change(session)
    runs = selected_runs(session, request, payload.run_ids, write=True)
    dataset, _ = checked_description(payload.dataset, payload.values)
    values = clean_values(payload.values)
    affected = set()
    for run in runs:
        set_values(run, values)
        if payload.dataset is not None and run.dataset != dataset:
            affected |= {run.dataset, dataset}
            set_dataset(session, run, dataset)
        else:
            refresh_run(run)
    update_datasets(session, storage, affected, runs)
    return {"runs": len(runs)}


@router.post("/runs/sdrf", tags=["sdrf"])
@read_operation
def export_sdrf(payload: RunSelection, request: Request, session: SessionDep) -> dict:
    """Write the chosen runs as one SDRF file and check it with the official validator."""
    return export(selected_runs(session, request, payload.run_ids))


def dataset_view(dataset: Dataset, runs: int, described: int) -> dict:
    used = file_in_use(dataset)
    on_pride = PRIDE_ID.fullmatch(dataset.id) is not None
    settings = get_settings()
    return {
        "id": dataset.id,
        "title": dataset.title,
        "url": f"https://www.ebi.ac.uk/pride/archive/projects/{dataset.id}" if on_pride else None,
        "runs": runs,
        "described_runs": described,
        "sdrf_choice": dataset.sdrf_choice,
        "sdrf_file_id": used.id if used else None,
        "sdrf_files": [
            {"id": file.id, "filename": file.filename, "uploaded": file.url is None, "matched_runs": file.matched_runs}
            for file in dataset.sdrf_files
        ],
        "can_look_up": on_pride and settings.remote_imports_enabled and not settings.restore_mode,
        "checked_at": dataset.checked_at,
        "error": dataset.error,
    }


@router.get("/datasets", tags=["datasets"])
def list_datasets(request: Request, session: SessionDep) -> list[dict]:
    """List the datasets of the visible runs."""
    counts = session.execute(
        select(Run.dataset, func.count(Run.id), func.count(Run.published))
        .where(Run.dataset.is_not(None), visibility(request.state.principal, Run))
        .group_by(Run.dataset).order_by(Run.dataset)
    ).all()
    datasets = {item.id: item for item in session.scalars(select(Dataset).options(selectinload(Dataset.sdrf_files)))}
    return [dataset_view(datasets[name], runs, described) for name, runs, described in counts if name in datasets]


def editable_dataset(session: SessionDep, request: Request, dataset_id: str) -> Dataset:
    lock_for_change(session)
    dataset = fetch_or_404(session, Dataset, dataset_id)
    ids = list(session.scalars(select(Run.id).where(Run.dataset == dataset.id)))
    require_visible(session, request.state.principal, Run, ids, write=True)
    return dataset


def changed_view(session: SessionDep, storage: StorageDep, dataset: Dataset) -> dict:
    update_datasets(session, storage, {dataset.id})
    runs, described = session.execute(select(func.count(Run.id), func.count(Run.published)).where(Run.dataset == dataset.id)).one()
    return dataset_view(dataset, runs, described)


@router.patch("/datasets/{dataset_id}", tags=["datasets"])
def choose_sdrf(dataset_id: str, payload: DatasetChoice, request: Request, session: SessionDep, storage: StorageDep) -> dict:
    """Choose which SDRF file describes the runs of a dataset."""
    dataset = editable_dataset(session, request, dataset_id)
    if payload.sdrf not in {"auto", "none", *(file.id for file in dataset.sdrf_files)}:
        raise HTTPException(422, "Choose auto, none, or an SDRF file of this dataset")
    dataset.sdrf_choice = payload.sdrf
    return changed_view(session, storage, dataset)


@router.post("/datasets/{dataset_id}/sdrf", tags=["datasets"])
def upload_sdrf(dataset_id: str, request: Request, session: SessionDep, storage: StorageDep, file: Annotated[UploadFile, File()]) -> dict:
    """Add your own SDRF file to a dataset and use it."""
    dataset = editable_dataset(session, request, dataset_id)
    stored = store_file(dataset, read_file(Path(file.filename or "samples.sdrf.tsv").name, file.file.read(MAX_SDRF_BYTES + 1)), None)
    session.flush()
    dataset.sdrf_choice = stored.id
    return changed_view(session, storage, dataset)


@router.post("/datasets/{dataset_id}/refresh", status_code=202, tags=["datasets"])
def refresh_dataset(dataset_id: str, request: Request, session: SessionDep) -> dict:
    """Ask PRIDE again for the SDRF files of a dataset."""
    dataset = editable_dataset(session, request, dataset_id)
    if not PRIDE_ID.fullmatch(dataset.id):
        raise HTTPException(422, "Only PRIDE datasets can be looked up")
    dataset.checked_at = None
    session.commit()
    return {"id": dataset.id}
