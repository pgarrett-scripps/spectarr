"""Read, check and package SDRF tables. See sdrf_table for where the values are kept."""
from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
import tempfile
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status

from .models import ArtifactRole, ArtifactState, Project, Run, SdrfImport
from .sciex import is_sciex_run
from .sdrf_table import (
    REQUIRED_COLUMNS,
    SDRF_VERSION,
    Table,
    TableRow,
    build_table,
    group_cells,
    match_rows,
    serialize_sdrf,
    submission_filename,
)
from .storage import LocalArtifactStorage

COMMON_TEMPLATES = [
    {"name": "ms-proteomics", "version": SDRF_VERSION, "kind": "technology"},
    {"name": "human", "version": SDRF_VERSION, "kind": "sample"},
    {"name": "vertebrates", "version": SDRF_VERSION, "kind": "sample"},
    {"name": "invertebrates", "version": SDRF_VERSION, "kind": "sample"},
    {"name": "plants", "version": SDRF_VERSION, "kind": "sample"},
    {"name": "cell-lines", "version": SDRF_VERSION, "kind": "sample"},
    {"name": "clinical-metadata", "version": SDRF_VERSION, "kind": "sample"},
    {"name": "oncology-metadata", "version": SDRF_VERSION, "kind": "sample"},
    {"name": "dia-acquisition", "version": SDRF_VERSION, "kind": "experiment"},
    {"name": "single-cell", "version": SDRF_VERSION, "kind": "experiment"},
    {"name": "immunopeptidomics", "version": SDRF_VERSION, "kind": "experiment"},
    {"name": "crosslinking", "version": SDRF_VERSION, "kind": "experiment"},
    {"name": "metaproteomics", "version": SDRF_VERSION, "kind": "experiment"},
    {"name": "top-down-proteomics", "version": SDRF_VERSION, "kind": "experiment"},
]


def parse_sdrf(content: bytes) -> tuple[list[str], list[list[str]]]:
    if len(content) > 50 * 1024 * 1024:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "SDRF files are limited to 50 MiB")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "SDRF must be UTF-8 text") from error
    reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t")
    try:
        records = [[cell.strip() for cell in record] for record in reader]
    except csv.Error as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"SDRF cannot be read: {error}") from error
    records = [record for record in records if any(record)]
    if not records:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "SDRF is empty")
    columns = records[0]
    if not all(columns):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "SDRF column names cannot be empty")
    rows = records[1:]
    for index, row in enumerate(rows, start=2):
        if len(row) != len(columns):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"SDRF row {index} has {len(row)} cells but {len(columns)} columns",
            )
    return columns, rows


def table_filename(project: Project) -> str:
    return f"{safe_name(project.name)}.sdrf.tsv"


def table_status(project: Project, table: Table, scope: str = "") -> dict[str, Any]:
    """Return the last check of the table if nothing changed since."""
    check = project.sdrf_checks.get(scope, {})
    if check.get("sha256") != table.sha256:
        return {"status": "draft", "validation_report": {}}
    return {"status": "valid" if check["report"]["valid"] else "invalid", "validation_report": check["report"]}


def row_view(row: TableRow, position: int) -> dict[str, Any]:
    return {
        "id": row.id,
        "position": position,
        "values": row.values,
        "sample_id": row.sample.id if row.sample else None,
        "run_id": row.run.id,
        "artifact_id": row.artifact_id,
    }


def table_view(project: Project, table: Table, imports: list[SdrfImport], runs: list[Run], scope: str = "") -> dict[str, Any]:
    """Describe a table. The imports are compared with all runs of the project, also when the table shows fewer."""
    return {
        "project_id": project.id,
        "experiment_id": scope or None,
        "templates": table.templates,
        "columns": table.columns,
        "rows": [row_view(row, position) for position, row in enumerate(table.rows)],
        "filename": table_filename(project),
        "content_sha256": table.sha256,
        "imports": [
            {
                "id": item.id,
                "filename": item.filename,
                "experiment_id": item.experiment_id,
                "row_count": len(item.rows),
                "matched_rows": sum(
                    run is not None for run in match_rows(
                        [run for run in runs if item.experiment_id in (None, run.experiment_id)],
                        [group_cells(item.columns, row) for row in item.rows],
                    )
                ),
                "created_at": item.created_at,
            }
            for item in imports
        ],
        **table_status(project, table, scope),
    }


def validate_document(document: Table, ontology: bool = False) -> dict[str, Any]:
    report = structural_validation(document.columns, [row.values for row in document.rows])
    official = official_validation(document, ontology)
    report["messages"].extend(official["messages"])
    report["engine"] = official["engine"]
    report["ontology"] = ontology
    report["error_count"] = sum(message["severity"] == "error" for message in report["messages"])
    report["warning_count"] = sum(message["severity"] == "warning" for message in report["messages"])
    report["valid"] = report["error_count"] == 0
    return report


def structural_validation(columns: list[str], rows: list[list[str]]) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    normalized = [column.casefold().strip() for column in columns]
    counts = Counter(normalized)
    repeatable = {
        "comment[sdrf template]",
        "comment[associated data file]",
        "comment[associated file uri]",
        "comment[modification parameters]",
    }
    for column, count in counts.items():
        if count > 1 and column not in repeatable:
            messages.append(message("error", "duplicate_column", f"Column '{column}' appears {count} times"))
    for required in REQUIRED_COLUMNS:
        if required not in normalized:
            messages.append(message("error", "missing_column", f"Required column '{required}' is missing"))
    for index, original in enumerate(columns):
        if original != normalized[index]:
            messages.append(
                message("warning", "noncanonical_header", f"Use lowercase canonical header '{normalized[index]}'", column=index)
            )
    required_positions = [index for index, column in enumerate(normalized) if column in REQUIRED_COLUMNS]
    source_position = first_position(normalized, "source name")
    assay_position = first_position(normalized, "assay name")
    label_position = first_position(normalized, "comment[label]")
    file_position = first_position(normalized, "comment[data file]")
    unique_rows: set[tuple[str, str, str]] = set()
    assay_files: dict[str, str] = {}
    for row_index, row in enumerate(rows):
        if len(row) != len(columns):
            messages.append(message("error", "row_width", "Row width does not match the header", row=row_index))
            continue
        for position in required_positions:
            if not row[position].strip():
                messages.append(
                    message(
                        "error",
                        "empty_required_cell",
                        f"Required value for '{columns[position]}' is empty",
                        row=row_index,
                        column=position,
                    )
                )
        if source_position is not None and assay_position is not None and label_position is not None:
            key = (row[source_position], row[assay_position], row[label_position])
            if key in unique_rows:
                messages.append(message("error", "duplicate_sample_assay_label", "Duplicate sample, assay, and label", row=row_index))
            unique_rows.add(key)
        if assay_position is not None and file_position is not None:
            assay = row[assay_position]
            filename = row[file_position]
            if assay in assay_files and assay_files[assay] != filename:
                messages.append(
                    message("error", "assay_file_conflict", "One assay name references multiple primary data files", row=row_index)
                )
            assay_files[assay] = filename
    return {"engine": "spectarr-structural", "messages": messages}


def official_validation(document: Table, ontology: bool) -> dict[str, Any]:
    executable = shutil.which("parse_sdrf")
    if executable is None:
        return {
            "engine": "spectarr-structural",
            "messages": [
                message(
                    "warning",
                    "official_validator_unavailable",
                    "Official sdrf-pipelines validation is not installed in this runtime",
                )
            ],
        }
    with tempfile.NamedTemporaryFile(suffix=".sdrf.tsv") as temporary:
        temporary.write(serialize_sdrf(document.columns, [row.values for row in document.rows]))
        temporary.flush()
        command = [executable, "validate-sdrf", "--sdrf_file", temporary.name]
        for template in document.templates:
            command.extend(["--template", template.split()[0]])
        if not ontology:
            command.append("--skip-ontology")
        try:
            completed = subprocess.run(command, capture_output=True, text=True, timeout=180, check=False)
        except subprocess.TimeoutExpired:
            return {
                "engine": "sdrf-pipelines",
                "messages": [message("error", "official_validator_timeout", "Official validation exceeded 180 seconds")],
            }
    output = "\n".join(part for part in [completed.stdout.strip(), completed.stderr.strip()] if part)
    messages: list[dict[str, Any]] = []
    for raw_line in output[-12000:].splitlines():
        line = raw_line.strip()
        if not line or line.casefold() == "there were validation errors.":
            continue
        if line.startswith("ERROR:"):
            messages.append(message("error", "sdrf_pipelines", line.removeprefix("ERROR:").strip()))
        elif line.startswith("WARNING:"):
            messages.append(message("warning", "sdrf_pipelines", line.removeprefix("WARNING:").strip()))
        else:
            messages.append(message("info", "sdrf_pipelines", line))
    if completed.returncode and not output:
        messages.append(message("error", "sdrf_pipelines", "Official validator failed without output"))
    elif completed.returncode and not any(item["severity"] == "error" for item in messages):
        messages.append(message("error", "sdrf_pipelines", "Official validator reported failure"))
    return {"engine": "sdrf-pipelines", "messages": messages}


def submission_preview(project: Project) -> dict[str, Any]:
    table = build_table(run for experiment in project.experiments for run in experiment.runs)
    sdrf_status = table_status(project, table)["status"] if table.rows else "missing"
    artifacts = [
        artifact
        for experiment in project.experiments
        for run in experiment.runs
        for artifact in run.artifacts
        if artifact.state == ArtifactState.READY
        and artifact.role in {ArtifactRole.SOURCE, ArtifactRole.DERIVED}
    ]
    sources = [artifact for artifact in artifacts if artifact.role == ArtifactRole.SOURCE]
    derivatives = [artifact for artifact in artifacts if artifact.role == ArtifactRole.DERIVED]
    return {
        "project_id": project.id,
        "source_count": len(sources),
        "derivative_count": len(derivatives),
        "total_bytes": sum(artifact.byte_size for artifact in artifacts),
        "sdrf_status": sdrf_status,
        "mapped_rows": sum(bool(row.artifact_id) for row in table.rows),
        "unmapped_rows": sum(not row.artifact_id for row in table.rows),
        "ready": bool(sources) and sdrf_status == "valid",
    }


def build_submission_zip(project: Project, storage: LocalArtifactStorage) -> Path:
    runs = [run for experiment in project.experiments for run in experiment.runs]
    table = build_table(runs, library=True)
    if table_status(project, build_table(runs))["status"] != "valid":
        raise HTTPException(status.HTTP_409_CONFLICT, "SDRF metadata must pass validation before export")
    handle = tempfile.NamedTemporaryFile(prefix="spectarr-submission-", suffix=".zip", delete=False)
    path = Path(handle.name)
    handle.close()
    artifacts = [
        artifact
        for experiment in project.experiments
        for run in experiment.runs
        for artifact in run.artifacts
        if artifact.state == ArtifactState.READY
        and artifact.role in {ArtifactRole.SOURCE, ArtifactRole.DERIVED}
    ]
    manifest: list[dict[str, Any]] = []
    checksums: list[str] = []
    used_names: set[str] = set()
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        sdrf_name = table_filename(project)
        archive.writestr(sdrf_name, table.encode())
        for artifact in artifacts:
            filename = submission_filename(artifact)
            if filename in used_names:
                filename = f"{artifact.run_id[:8]}__{filename}"
            used_names.add(filename)
            source = storage.resolve(artifact.storage_key)
            if source.is_dir():
                payload = source / "payload" / artifact.original_filename
                for child in sorted(payload.rglob("*")):
                    if child.is_file():
                        relative = child.relative_to(payload).as_posix()
                        # A SCIEX run goes to a repository as separate files.
                        archive_name = f"files/{relative}" if filename == artifact.original_filename and is_sciex_run(artifact) else f"files/{filename}/{relative}"
                        archive.write(child, archive_name)
                        file_record = next(
                            (
                                item
                                for item in (artifact.bundle_manifest or {}).get("files", [])
                                if item.get("path") == relative
                            ),
                            None,
                        )
                        if file_record:
                            checksums.append(f"{file_record['sha256']}  {archive_name}")
            else:
                archive.write(source, f"files/{filename}")
                checksums.append(f"{artifact.sha256}  files/{filename}")
            manifest.append(
                {
                    "artifact_id": artifact.id,
                    "run_id": artifact.run_id,
                    "filename": filename,
                    "original_filename": artifact.original_filename,
                    "role": enum_value(artifact.role),
                    "format": enum_value(artifact.format),
                    "sha256": artifact.sha256,
                    "byte_size": artifact.byte_size,
                }
            )
        archive.writestr("checksums.sha256", "\n".join(checksums) + "\n")
        archive.writestr(
            "spectarr-submission.json",
            json.dumps(
                {
                    "schema": "spectarr.repository-submission/v1",
                    "project": {
                        "id": project.id,
                        "name": project.name,
                        "description": project.description,
                        "metadata": project.metadata_json,
                    },
                    "sdrf": {
                        "filename": sdrf_name,
                        "sha256": table.sha256,
                        "templates": table.templates,
                    },
                    "files": manifest,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )
    return path


def enum_value(value: Any) -> str:
    return str(getattr(value, "value", value))


def first_position(columns: list[str], name: str) -> int | None:
    try:
        return columns.index(name)
    except ValueError:
        return None


def message(
    severity: str,
    code: str,
    text: str,
    row: int | None = None,
    column: int | None = None,
) -> dict[str, Any]:
    return {"severity": severity, "code": code, "message": text, "row": row, "column": column}


def safe_name(value: str) -> str:
    normalized = "".join(character.lower() if character.isalnum() else "-" for character in value)
    return "-".join(part for part in normalized.split("-") if part) or "spectarr-project"
