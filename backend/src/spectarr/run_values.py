"""What is known about a run, in three layers. Columns are named as in SDRF.

given: set by a person or an agent
published: the rows for this run's file in the SDRF file of its dataset
file: read from the original file

The first layer that has a value wins. The layers never overwrite each other.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Artifact, ArtifactRole, ArtifactState, ExtractionResult, Run

NAMES = {
    "sample": "source name",
    "organism": "characteristics[organism]",
    "tissue": "characteristics[organism part]",
    "disease": "characteristics[disease]",
    "cell type": "characteristics[cell type]",
    "cell line": "characteristics[cell line]",
    "donor": "characteristics[individual]",
    "condition": "factor value[condition]",
    "label": "comment[label]",
    "enzyme": "comment[cleavage agent details]",
    "fraction": "comment[fraction identifier]",
    "instrument": "comment[instrument]",
    "method": "comment[proteomics data acquisition method]",
    "date": "comment[acquisition date]",
}
COLUMN_NAMES = {column: name for name, column in NAMES.items()}
SOURCE_COLUMN = NAMES["sample"]
INSTRUMENT_COLUMN = NAMES["instrument"]
METHOD_COLUMN = NAMES["method"]
DATE_COLUMN = NAMES["date"]
FILE_COLUMN = "comment[data file]"
COLUMN = re.compile(r"(characteristics|comment|factor value)\[[^\[\]]+\]|source name|assay name|technology type|material type")
# Written by Spectarr. They describe the table or its files, not the run.
TABLE_COLUMNS = {
    FILE_COLUMN, "comment[file uri]", "comment[associated data file]", "comment[associated file uri]",
    "comment[sdrf version]", "comment[sdrf template]", "comment[sdrf annotation tool]",
}
MISSING = {"", "not available", "not applicable"}
MAX_VALUE = 1000
METHOD_TERMS = {
    "DDA": "NT=Data-dependent acquisition;AC=PRIDE:0000627",
    "DIA": "NT=Data-independent acquisition;AC=PRIDE:0000450",
    "PRM": "NT=Parallel reaction monitoring;AC=PRIDE:0000629",
    "SRM": "NT=Selected reaction monitoring;AC=PRIDE:0000630",
}
METHOD_WORDS = (
    ("DIA", re.compile(r"independent|\bdia|swath")),
    ("DDA", re.compile(r"dependent|\bdda|top-?n\b")),
    ("PRM", re.compile(r"parallel reaction|\bprm")),
    ("SRM", re.compile(r"(selected|multiple) reaction|\b[sm]rm\b")),
)


class Cell(NamedTuple):
    values: list[str]
    source: str


def term_name(value: str) -> str:
    """Return the name in an SDRF term such as NT=timsTOF Pro;AC=MS:1003005."""
    parts = dict(part.split("=", 1) for part in value.split(";") if "=" in part)
    return next((text.strip() for key, text in parts.items() if key.strip().upper() == "NT"), value.strip())


def method_code(value: str) -> str:
    """Shorten a known acquisition method to DDA, DIA, PRM or SRM and keep any other name."""
    name = term_name(value)
    return next((code for code, words in METHOD_WORDS if words.search(name.casefold())), name)


def measured_method(payload: dict[str, Any]) -> str | None:
    """Tell DDA from DIA by the isolation windows. DIA repeats a few windows that cover the m/z range."""
    summary = payload.get("qc_summary") or {}
    dia = summary.get("dia") or {}
    if dia.get("detected"):
        return "DIA"
    windows = sorted((item["lower_mz"], item["upper_mz"]) for item in dia.get("windows") or [])
    spectra = (summary.get("spectra_by_ms_level") or {}).get("2") or 0
    if not windows or spectra < 20:
        return None
    if dia.get("windows_truncated") or spectra < 3 * len(windows):
        return "DDA"
    covered, touching = windows[0][1], 0
    for lower, upper in windows[1:]:
        touching += lower - covered <= 1.0
        covered = max(covered, upper)
    if len(windows) >= 4 and touching >= 0.8 * (len(windows) - 1) and covered - windows[0][0] >= 100:
        return "DIA"
    return None


def latest_method(session: Session, artifact: Artifact) -> str | None:
    payload = session.scalar(
        select(ExtractionResult.payload)
        .where(ExtractionResult.artifact_id == artifact.id, ExtractionResult.result_type == "metadata")
        .order_by(ExtractionResult.updated_at.desc())
        .limit(1)
    )
    return measured_method(payload) if payload else None


def measured_values(run: Run) -> dict[str, Any]:
    sources = [
        artifact for artifact in run.artifacts
        if artifact.role == ArtifactRole.SOURCE and artifact.state == ArtifactState.READY
    ]
    values: dict[str, Any] = {}
    for artifact in sorted(sources, key=lambda item: (item.created_at.replace(tzinfo=None), item.id)):
        found = {"method": artifact.metadata_json.get("acquisition_method"), **artifact.metadata_json.get("acquisition", {})}
        values.update((key, value) for key, value in found.items() if value and not values.get(key))
    return values


def clock_time(value: str | None) -> datetime | None:
    """Keep the date and time that the instrument showed, as the file names and SDRF files do."""
    try:
        return datetime.fromisoformat(value).replace(tzinfo=None, microsecond=0) if value else None
    except ValueError:
        return None


def is_known(values: list[str]) -> bool:
    return any(value.casefold() not in MISSING for value in values)


def clean_values(values: dict[str, str]) -> dict[str, str]:
    """Check values and name them by their SDRF column. An empty value removes what was set before."""
    cleaned = {}
    for name, value in values.items():
        key = " ".join(name.split()).casefold()
        column = NAMES.get(key, key)
        if not COLUMN.fullmatch(column) or column in TABLE_COLUMNS:
            raise ValueError(f"Unknown name {name!r}. Use {', '.join(NAMES)}, or an SDRF column such as characteristics[age]")
        text = " ".join(value.split())
        if len(text) > MAX_VALUE:
            raise ValueError(f"The value of {name} is longer than {MAX_VALUE} characters")
        if column == DATE_COLUMN and text:
            when = clock_time(text)
            if when is None:
                raise ValueError(f"{text!r} is not a date such as 2026-05-04 or 2026-05-04T23:10:00")
            text = when.isoformat()
        cleaned[column] = text
    return cleaned


def set_values(run: Run, values: dict[str, str]) -> None:
    run.given = {column: value for column, value in {**(run.given or {}), **values}.items() if value}


def file_values(run: Run) -> dict[str, str]:
    measured = measured_values(run)
    instrument = measured.get("instrument") or (run.instrument and (run.instrument.model or run.instrument.name))
    method = measured.get("method") or ""
    acquired = clock_time(measured.get("acquired_at"))
    values = {
        INSTRUMENT_COLUMN: instrument,
        METHOD_COLUMN: METHOD_TERMS.get(method, method),
        DATE_COLUMN: acquired.isoformat() if acquired else None,
    }
    return {column: value for column, value in values.items() if value}


def published_rows(run: Run) -> list[dict[str, list[str]]]:
    table = run.published or {"columns": [], "rows": []}
    rows = []
    for values in table["rows"]:
        row: dict[str, list[str]] = {}
        for column, value in zip(table["columns"], values, strict=True):
            row.setdefault(column, []).append(value)
        rows.append(row)
    return rows


def run_rows(run: Run) -> list[dict[str, Cell]]:
    """Return what is known, one row per sample or channel. A run without published rows has one row."""
    measured = file_values(run)
    rows = []
    for published in published_rows(run) or [{}]:
        row = {column: Cell(values, "published") for column, values in published.items()}
        for column, value in measured.items():
            # A published date that cannot be read is worth less than the one in the file.
            readable = column in row and is_known(row[column].values) and (column != DATE_COLUMN or clock_time(row[column].values[0]))
            if not readable:
                row[column] = Cell([value], "file")
        rows.append(row | {column: Cell([value], "given") for column, value in (run.given or {}).items()})
    return rows


def describe(rows: list[dict[str, list[str]]], column: str) -> str:
    """Join the different values that the rows have in a column."""
    names = [term_name(value) for row in rows for value in row.get(column, []) if value.casefold() not in MISSING]
    return ", ".join(dict.fromkeys(names))


def run_details(run: Run) -> list[dict[str, Any]]:
    """List every value with the layer it comes from, and the value it replaces."""
    rows, published = run_rows(run), published_rows(run)
    measured = [{column: [value] for column, value in file_values(run).items()}]
    columns = dict.fromkeys([*NAMES.values(), *(column for row in rows for column in row)])
    details = []
    for column in columns:
        cells = [row[column] for row in rows if column in row]
        value = describe([{column: cell.values} for cell in cells], column)
        source = cells[0].source if cells else None
        if column in TABLE_COLUMNS or not value and source != "given":
            continue
        replaces = ""
        if source == "given":
            replaces = describe(published, column) or describe(measured, column)
        details.append({
            "column": column, "name": COLUMN_NAMES.get(column), "value": value or run.given[column],
            "source": source, "replaces": replaces if replaces != value else "",
        })
    return details


def refresh_new_runs(session: Session) -> int:
    """Fill the search columns of runs that an update left empty."""
    runs = list(session.scalars(select(Run).where(Run.search_text.is_(None))))
    for run in runs:
        refresh_run(run)
    session.commit()
    return len(runs)


def refresh_run(run: Run) -> None:
    """Update the columns that lists and searches use."""
    details = run_details(run)
    run.about = {item["name"]: item["value"] for item in details if item["name"] and item["value"].casefold() not in MISSING}
    run.instrument_model = run.about.get("instrument", "")[:255] or None
    methods = [
        method_code(value) for row in run_rows(run) if METHOD_COLUMN in row
        for value in row[METHOD_COLUMN].values if value.casefold() not in MISSING
    ]
    run.acquisition_method = ", ".join(dict.fromkeys(methods))[:100] or None
    run.acquired_at = clock_time(run.about.get("date"))
    texts = [run.dataset or "", *(item["value"] for item in details if item["column"] != "technology type")]
    run.search_text = "\n".join(dict.fromkeys(text for text in texts if text.casefold() not in MISSING))
