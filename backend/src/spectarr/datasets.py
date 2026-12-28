"""Datasets that runs come from, and the SDRF files that describe them.

A dataset is where data was published. Projects and experiments are folders, so one dataset can be in several.
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import timedelta
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

import httpx
from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from . import pride
from .database import SessionLocal
from .library import LibraryMaterializer
from .locking import maintenance_lock
from .models import ArtifactRole, Dataset, Run, SdrfFile, utcnow
from .run_values import FILE_COLUMN, refresh_run
from .sdrf import parse_sdrf
from .storage import LocalArtifactStorage

logger = logging.getLogger(__name__)
PRIDE_ID = re.compile(r"PXD\d{6,9}")
DATASET_ID = re.compile(r"[A-Za-z0-9][\w.-]{0,99}")
MAX_SDRF_BYTES = 20 * 1024 * 1024
RETRY_AFTER = timedelta(minutes=10)


def clean_id(value: str) -> str | None:
    text = value.strip()
    if not text:
        return None
    if not DATASET_ID.fullmatch(text):
        raise ValueError("A dataset ID has letters, digits, dots, dashes and underscores, for example PXD000001")
    return text.upper() if re.fullmatch(r"(PXD|JPST|MSV|IPX)\d+", text, re.I) else text


def set_dataset(session: Session, run: Run, dataset_id: str | None) -> None:
    if dataset_id and session.get(Dataset, dataset_id) is None:
        session.add(Dataset(id=dataset_id))
        session.flush()
    run.dataset = dataset_id
    if dataset_id is None:
        run.published = None
    refresh_run(run)


def file_name(value: str) -> str:
    name = PurePosixPath(value.replace("\\", "/")).name.casefold()
    return re.sub(r"\.(gz|zip|tar)$", "", name)


def rows_by_file(file: SdrfFile) -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    """Index the rows by file name, and by file name without its ending."""
    position = file.columns.index(FILE_COLUMN)
    names, stems = defaultdict(list), defaultdict(list)
    for index, row in enumerate(file.rows):
        name = file_name(row[position])
        names[name].append(index)
        stems[PurePosixPath(name).stem].append(index)
    return names, stems


def match_run(run: Run, names: dict[str, list[int]], stems: dict[str, list[int]]) -> list[int]:
    for artifact in run.artifacts:
        if artifact.role == ArtifactRole.SOURCE:
            name = file_name(artifact.original_filename)
            # A converted file has the same name with another ending.
            if found := names.get(name) or stems.get(PurePosixPath(name).stem):
                return found
    return []


def apply_dataset(session: Session, dataset_id: str) -> list[Run]:
    """Give each run of a dataset its rows from the SDRF file in use. Returns the runs that changed."""
    dataset = session.get(Dataset, dataset_id)
    if dataset is None:
        return []
    session.flush()
    runs = list(session.scalars(
        select(Run).where(Run.dataset == dataset_id).options(selectinload(Run.artifacts)).order_by(Run.id)
        .execution_options(populate_existing=True)
    ))
    matches: dict[str, dict[str, list[int]]] = {}
    for file in dataset.sdrf_files:
        names, stems = rows_by_file(file)
        matches[file.id] = {run.id: found for run in runs if (found := match_run(run, names, stems))}
        file.matched_runs = len(matches[file.id])
    used = file_in_use(dataset)
    changed = []
    for run in runs:
        rows = [used.rows[index] for index in matches[used.id].get(run.id, [])] if used else []
        published = {"file": used.filename, "columns": used.columns, "rows": rows} if used and rows else None
        if run.published != published:
            run.published = published
            refresh_run(run)
            changed.append(run)
    return changed


def file_in_use(dataset: Dataset) -> SdrfFile | None:
    """Return the chosen file, or else the one that describes most runs."""
    files = {file.id: file for file in dataset.sdrf_files}
    if dataset.sdrf_choice != "auto":
        return files.get(dataset.sdrf_choice)
    best = max(files.values(), key=lambda file: (file.matched_runs, len(file.columns), file.filename), default=None)
    return best if best and best.matched_runs else None


def update_datasets(session: Session, storage: LocalArtifactStorage, dataset_ids: set[str | None], runs: list[Run] | None = None) -> None:
    """Apply datasets, save, and update the library files of every run that changed."""
    changed = {run.id: run for run in runs or []}
    for dataset_id in sorted(filter(None, dataset_ids)):
        changed.update((run.id, run) for run in apply_dataset(session, dataset_id))
    session.commit()
    materializer = LibraryMaterializer(storage)
    for run in changed.values():
        materializer.write_run_manifest(run)
    for project in {run.experiment.project for run in changed.values()}:
        materializer.write_project_manifest(project)


def read_file(filename: str, content: bytes) -> dict:
    columns, rows = parse_sdrf(content)
    columns = [column.casefold() for column in columns]
    if FILE_COLUMN not in columns:
        raise HTTPException(422, f"{filename} has no {FILE_COLUMN} column, so its rows cannot be matched to runs")
    return {"filename": filename, "columns": columns, "rows": rows}


def store_file(dataset: Dataset, values: dict, url: str | None) -> SdrfFile:
    """Add an SDRF file, or replace the one with the same name and origin."""
    file = next((item for item in dataset.sdrf_files if item.filename == values["filename"] and bool(item.url) == bool(url)), None)
    if file is None:
        file = SdrfFile()
        dataset.sdrf_files.append(file)
    file.url = url
    for key, value in values.items():
        setattr(file, key, value)
    return file


def download(http: httpx.Client, url: str) -> bytes:
    with http.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
        response.raise_for_status()
        content = bytearray()
        for chunk in response.iter_bytes(65536):
            content.extend(chunk)
            if len(content) > MAX_SDRF_BYTES:
                raise ValueError("The SDRF file is larger than 20 MB")
    return bytes(content)


def fetch_from_pride(dataset_id: str) -> tuple[str, list[tuple[str, dict]], list[str]]:
    """Return the title, the SDRF files and the problems with single files."""
    for host in ("www.ebi.ac.uk", "ftp.pride.ebi.ac.uk"):
        pride.check_public_host(host)
    files, problems = [], []
    with pride.client() as http:
        # The file server can take many seconds before it answers.
        http.timeout = httpx.Timeout(60)
        project = pride.metadata(http, f"/projects/{dataset_id}")
        locations = pride.metadata(http, f"/files/sdrf/{dataset_id}")
        for location in locations if isinstance(locations, list) else []:
            url = pride.download_url(str(location))
            filename = unquote(urlsplit(url).path).rsplit("/", 1)[-1]
            try:
                files.append((url, read_file(filename, download(http, url))))
            except HTTPException as error:
                problems.append(str(error.detail))
    return str(project.get("title") or ""), files, problems


def fetch_dataset(dataset_id: str, storage: LocalArtifactStorage) -> None:
    """Get what PRIDE has about a dataset. The database is free while the download runs."""
    title, error = "", None
    files: list[tuple[str, dict]] = []
    problems: list[str] = []
    try:
        title, files, problems = fetch_from_pride(dataset_id)
    except httpx.HTTPStatusError as failure:
        code = failure.response.status_code
        # PRIDE answers 403 to many requests in a short time.
        error = "PRIDE does not have this dataset, or it is not public" if code == 404 else f"PRIDE is busy (error {code}). Trying again soon"
    except (httpx.HTTPError, OSError):
        error = "PRIDE did not answer. Trying again soon"
    except (ValueError, TypeError, AttributeError) as failure:
        logger.warning("Unexpected PRIDE answer for %s", dataset_id, exc_info=True)
        error = str(failure) or "Unexpected answer from PRIDE"
    with maintenance_lock(storage.root, exclusive=False, blocking=True), SessionLocal() as session:
        dataset = session.get(Dataset, dataset_id)
        if dataset is None:
            return
        dataset.checked_at = utcnow()
        dataset.error = error or "; ".join(problems) or None
        dataset.retry = error is not None
        dataset.title = title or dataset.title
        for url, values in files:
            store_file(dataset, values, url)
        update_datasets(session, storage, {dataset_id})


def fetch_waiting(storage: LocalArtifactStorage) -> bool:
    """Fetch one dataset that was not fetched yet, or that failed some minutes ago. Returns whether there was one."""
    with SessionLocal() as session:
        waiting = session.scalars(
            select(Dataset.id)
            .where(
                Dataset.id.like("PXD%"),
                or_(Dataset.checked_at.is_(None), Dataset.retry.is_(True) & (Dataset.checked_at < utcnow() - RETRY_AFTER)),
                select(1).where(Run.dataset == Dataset.id).exists(),
            )
            .order_by(Dataset.checked_at, Dataset.id)
        )
        dataset_id = next((item for item in waiting if PRIDE_ID.fullmatch(item)), None)
    if dataset_id is None:
        return False
    fetch_dataset(dataset_id, storage)
    return True
