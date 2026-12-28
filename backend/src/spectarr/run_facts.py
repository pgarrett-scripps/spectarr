"""Instrument, acquisition method and date of a run, shared by SDRF files and search.

A value that a person or an SDRF file gave wins. Values read from the original file fill the gaps.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Artifact, ArtifactRole, ArtifactState, ExtractionResult, Run

RESERVED_VALUES = {"not available", "not applicable", "anonymized", "pooled"}
INSTRUMENT_COLUMN = "comment[instrument]"
METHOD_COLUMN = "comment[proteomics data acquisition method]"
DATE_COLUMN = "comment[acquisition date]"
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


def run_value(run: Run, *keys: str, default: str = "not available") -> str:
    sdrf = run.metadata_json.get("sdrf", {})
    for key in keys:
        for source in (sdrf, run.metadata_json):
            value = source.get(key)
            if isinstance(value, list):
                value = value[0] if value else None
            if value not in (None, "", "not available"):
                return str(value)
    return default


def term_name(value: str) -> str:
    """Return the name in an SDRF term such as NT=timsTOF Pro;AC=MS:1003005."""
    parts = dict(part.split("=", 1) for part in value.split(";") if "=" in part)
    return next((text.strip() for key, text in parts.items() if key.strip().upper() == "NT"), value.strip())


def method_code(value: str) -> str:
    """Shorten a known acquisition method to DDA, DIA, PRM or SRM and keep any other name."""
    name = term_name(value)
    return next((code for code, words in METHOD_WORDS if words.search(name.casefold())), name)


def given_value(run: Run, *keys: str) -> str:
    value = run_value(run, *keys, default="")
    return "" if value.casefold() in RESERVED_VALUES else value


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


def refresh_run_facts(run: Run) -> None:
    measured = measured_values(run)
    instrument = term_name(given_value(run, INSTRUMENT_COLUMN, "instrument_cv"))
    if not instrument and run.instrument:
        instrument = run.instrument.model or run.instrument.name
    method = given_value(run, METHOD_COLUMN, "acquisition_method") or measured.get("method")
    run.instrument_model = (instrument or measured.get("instrument") or "")[:255] or None
    run.acquisition_method = method_code(method)[:100] if method else None
    given_date = clock_time(given_value(run, DATE_COLUMN))
    if given_date:
        run.acquired_at = given_date
    elif run.acquired_at is None:
        run.acquired_at = clock_time(measured.get("acquired_at"))


def sdrf_values(run: Run) -> dict[str, str]:
    """Return the run's values as SDRF cells, leaving out what is not known."""
    code = run.acquisition_method
    values = {
        INSTRUMENT_COLUMN: given_value(run, INSTRUMENT_COLUMN, "instrument_cv") or run.instrument_model,
        METHOD_COLUMN: given_value(run, METHOD_COLUMN, "acquisition_method") or METHOD_TERMS.get(code or "", code),
        DATE_COLUMN: run.acquired_at.replace(tzinfo=None).isoformat(timespec="seconds") if run.acquired_at else None,
    }
    return {key: value for key, value in values.items() if value}
