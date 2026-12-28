"""Read SDRF files, and write the runs of any selection as one SDRF 2.0.0 file."""
from __future__ import annotations

import csv
import importlib.util
import io
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status

from . import __version__
from .models import ArtifactRole, ArtifactState, Run
from .run_values import COLUMN_NAMES, FILE_COLUMN, MISSING, NAMES, SOURCE_COLUMN, TABLE_COLUMNS, is_known, published_rows, run_rows
from .sciex import is_sciex_run

SDRF_VERSION = "v2.0.0"
MS_TEMPLATE = "ms-proteomics"
TEMPLATE_COLUMN = "comment[sdrf template]"
ASSAY_COLUMN = "assay name"
TECHNOLOGY_COLUMN = "technology type"
ASSOCIATED_COLUMN = "comment[associated data file]"
# The standard has these in every table. The first group needs a real value.
NEEDED = [NAMES[name] for name in ("organism", "method", "instrument", "enzyme", "label", "fraction")]
EXPECTED = [SOURCE_COLUMN, NAMES["organism"], NAMES["tissue"], ASSAY_COLUMN, TECHNOLOGY_COLUMN, *NEEDED[1:], FILE_COLUMN]
# Optional columns that need a value in every row once they are present.
ALL_OR_NONE = ("characteristics[biological replicate]", "comment[technical replicate]")
MAX_SDRF_BYTES = 50 * 1024 * 1024


def parse_sdrf(content: bytes) -> tuple[list[str], list[list[str]]]:
    if len(content) > MAX_SDRF_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "SDRF files are limited to 50 MB")
    try:
        text = content.decode("utf-8-sig")
        records = [[cell.strip() for cell in record] for record in csv.reader(io.StringIO(text, newline=""), delimiter="\t")]
    except (UnicodeDecodeError, csv.Error) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"This is not an SDRF file: {error}") from error
    records = [record for record in records if any(record)]
    if len(records) < 2:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The SDRF file has no rows")
    columns = records[0]
    while columns and not columns[-1]:
        columns.pop()
    if not all(columns):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The SDRF file has a column without a name")
    rows = []
    for index, row in enumerate(records[1:], start=2):
        if any(row[len(columns):]):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Row {index} of the SDRF file has more cells than the header")
        rows.append((row + [""] * len(columns))[: len(columns)])
    return columns, rows


def serialize_sdrf(columns: list[str], rows: list[list[str]]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter="\t", lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


def standard_value(value: str) -> str:
    """Write a value as version 2.0.0 asks: reserved words in lower case, and terms as NT, AC, then the rest."""
    if value.casefold() in {*MISSING, "anonymized", "pooled"}:
        return value.casefold() or "not available"
    parts = [part.strip() for part in value.split(";")]
    keys = [part.split("=", 1)[0].upper() for part in parts]
    if "NT" not in keys or not all("=" in part for part in parts):
        return value
    order = {"NT": 0, "AC": 1}
    return ";".join(part for _, part in sorted(zip(keys, parts, strict=True), key=lambda item: order.get(item[0], 2)))


def source_files(run: Run) -> list[str]:
    names: list[str] = []
    for artifact in sorted(run.artifacts, key=lambda item: (item.created_at.replace(tzinfo=None), item.id)):
        if artifact.role != ArtifactRole.SOURCE or artifact.state != ArtifactState.READY:
            continue
        names.append(artifact.original_filename)
        if is_sciex_run(artifact):
            parts = (artifact.bundle_manifest or {})["files"]
            names.extend(item["path"] for item in parts if item["path"].casefold() != artifact.original_filename.casefold())
    return names


def column_group(column: str) -> int:
    if column == SOURCE_COLUMN:
        return 0
    if column == ASSAY_COLUMN:
        return 2
    if column == TECHNOLOGY_COLUMN:
        return 3
    # The standard wants factor values at the end.
    return 4 if column.startswith("comment[") else 5 if column.startswith("factor value[") else 1


def template_names(run: Run) -> set[str]:
    """Return the templates that the published rows of a run declare."""
    names = set()
    for row in published_rows(run):
        for value in row.get(TEMPLATE_COLUMN, []):
            if match := re.match(r"(?:NT=)?([\w-]+)", value, re.I):
                names.add(match[1].casefold())
    return names


def template_versions() -> dict[str, str]:
    """List the newest version of each template that the official package has."""
    package = importlib.util.find_spec("sdrf_pipelines")
    versions = {MS_TEMPLATE: "2.0.0"}
    if package and package.origin:
        for path in sorted((Path(package.origin).parent / "sdrf" / "sdrf-templates").glob("*/*/*.yaml")):
            versions[path.parent.parent.name] = path.parent.name
    return versions


def build_table(runs: list[Run]) -> tuple[list[str], list[list[str]]]:
    entries: list[tuple[Run, dict[str, list[str]]]] = []
    unnamed: set[str] = set()
    for run in sorted(runs, key=lambda item: (item.dataset or "~", item.name.casefold(), item.id)):
        files = source_files(run)
        for cells in run_rows(run):
            row = {column: [standard_value(value) for value in cell.values] for column, cell in cells.items() if column not in TABLE_COLUMNS}
            for column, default in ((SOURCE_COLUMN, run.name), (ASSAY_COLUMN, run.name), (TECHNOLOGY_COLUMN, "proteomic profiling by mass spectrometry")):
                if not is_known(row.get(column, [])):
                    row[column] = [default]
                    if column == SOURCE_COLUMN:
                        unnamed.add(run.id)
            row[FILE_COLUMN] = files[:1]
            if files[1:]:
                row[ASSOCIATED_COLUMN] = files[1:]
            entries.append((run, row))
    separate_names(entries, unnamed)

    # A declared template must hold for every row.
    declared = [template_names(run) for run in runs]
    versions = template_versions()
    shared = sorted(set.intersection(*declared) & versions.keys() - {MS_TEMPLATE}) if declared else []
    for _, row in entries:
        row["comment[sdrf version]"] = [SDRF_VERSION]
        row[TEMPLATE_COLUMN] = [f"NT={name};VV=v{versions[name]}" for name in (MS_TEMPLATE, *shared)]
        row["comment[sdrf annotation tool]"] = [f"NT=spectarr;VV=v{__version__}"]

    widths: dict[str, int] = {column: 1 for column in EXPECTED}
    for _, row in entries:
        for column, values in row.items():
            widths[column] = max(widths.get(column, 1), len(values))
    ordered = sorted(widths, key=column_group)
    columns = [column for column in ordered for _ in range(widths[column])]
    rows = [
        [value for column in ordered for value in (row.get(column, []) + ["not available"] * widths[column])[: widths[column]]]
        for _, row in entries
    ]
    return columns, rows


def separate_names(entries: list[tuple[Run, dict[str, list[str]]]], unnamed: set[str]) -> None:
    """Keep the samples of different datasets apart, and each row unique.

    A run without a sample name is named after itself. Equal names of such runs say nothing about the sample.
    """
    owners: dict[str, set[str | None]] = {}
    for run, row in entries:
        owners.setdefault(row[SOURCE_COLUMN][0], set()).add(run.id if run.id in unnamed else run.dataset)
    for run, row in entries:
        name = row[SOURCE_COLUMN][0]
        if len(owners[name]) > 1:
            if run.id in unnamed:
                row[SOURCE_COLUMN] = [f"{name} {run.id[:8]}"]
            elif run.dataset:
                row[SOURCE_COLUMN] = [f"{run.dataset} {name}"]
    assays: dict[str, set[str]] = {}
    for run, row in entries:
        assays.setdefault(row[ASSAY_COLUMN][0], set()).add(run.id)
    for run, row in entries:
        if len(assays[row[ASSAY_COLUMN][0]]) > 1:
            row[ASSAY_COLUMN] = [f"{row[ASSAY_COLUMN][0]} {run.id[:8]}"]


def export(runs: list[Run]) -> dict[str, Any]:
    """Return the file and what a repository would still ask for."""
    columns, rows = build_table(runs)
    missing = []
    for column in (*NEEDED, *ALL_OR_NONE):
        if column in columns:
            position = columns.index(column)
            accepted = {"not applicable"} if column == NAMES["enzyme"] else set()
            count = sum(row[position] in MISSING - accepted for row in rows)
            if count:
                missing.append({"column": column, "name": COLUMN_NAMES.get(column, column.split("[")[-1].rstrip("]")), "rows": count})
    known = {item["column"] for item in missing}
    messages = [
        item for item in validate(columns, rows)
        if not any(f"'{column}'" in item["message"] and "'not a" in item["message"] for column in known)
    ]
    errors = sum(item["severity"] == "error" for item in messages)
    return {
        "content": serialize_sdrf(columns, rows).decode(), "runs": len(runs), "rows": len(rows),
        "valid": not missing and not errors, "missing": missing, "messages": messages,
    }


def validate(columns: list[str], rows: list[list[str]]) -> list[dict[str, str]]:
    """Run the official SDRF validator."""
    executable = shutil.which("parse_sdrf") or shutil.which("parse_sdrf", path=str(Path(sys.executable).parent))
    if executable is None:
        return [{"severity": "error", "message": "The official SDRF validator is not installed on this server"}]
    with tempfile.NamedTemporaryFile(suffix=".sdrf.tsv") as temporary:
        temporary.write(serialize_sdrf(columns, rows))
        temporary.flush()
        command = [executable, "validate-sdrf", "--sdrf_file", temporary.name, "--skip-ontology"]
        try:
            completed = subprocess.run(command, capture_output=True, text=True, timeout=180, check=False)
        except subprocess.TimeoutExpired:
            return [{"severity": "error", "message": "The official SDRF validator took longer than 3 minutes"}]
    messages = []
    for line in f"{completed.stdout}\n{completed.stderr}".splitlines():
        severity, _, text = line.strip().partition(": ")
        if severity in {"ERROR", "WARNING"}:
            messages.append({"severity": severity.casefold(), "message": text})
    if completed.returncode and not any(item["severity"] == "error" for item in messages):
        messages.append({"severity": "error", "message": "The official SDRF validator failed"})
    counted = Counter((item["severity"], item["message"]) for item in messages)
    return [{"severity": severity, "message": text} for severity, text in counted]
