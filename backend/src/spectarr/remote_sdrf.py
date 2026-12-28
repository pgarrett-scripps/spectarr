"""Preview repository SDRF and use its rows for the acquired files."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from pathlib import PurePosixPath

from fastapi import HTTPException

from . import pride
from .library import LibraryMaterializer
from .run_facts import RESERVED_VALUES
from .sdrf import parse_sdrf
from .sdrf_table import Changes, file_dataset, group_cells, store_rows

MAX_SDRF_BYTES = 5 * 1024 * 1024


def preview(dataset, file_id):
    source = next((file for file in dataset["files"] if file["id"] == file_id and file.get("is_sdrf")), None)
    if not source:
        raise HTTPException(422, "Select an available SDRF file from this PRIDE dataset")
    url = pride.download_url(source["url"])
    pride.check_public_host("ftp.pride.ebi.ac.uk")
    with pride.client() as http, http.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise HTTPException(422, "Unexpected SDRF download response")
        content = bytearray()
        for chunk in response.iter_bytes(65536):
            content.extend(chunk)
            if len(content) > MAX_SDRF_BYTES:
                raise HTTPException(413, "Repository SDRF files are limited to 5 MiB")
    expected = source.get("checksum")
    if expected and hashlib.new(expected["algorithm"], content).hexdigest() != expected["value"]:
        raise HTTPException(422, "SDRF repository checksum mismatch")
    columns, rows = parse_sdrf(bytes(content))
    normalized = [column.casefold().strip() for column in columns]
    for name in ("source name", "comment[data file]"):
        if normalized.count(name) != 1:
            raise HTTPException(422, f"SDRF requires exactly one {name} column")
    file_column = normalized.index("comment[data file]")
    sample_column = normalized.index("source name")
    by_name = defaultdict(list)
    for file in dataset["files"]:
        if file["supported"]:
            by_name[file["filename"]].append(file["id"])
    mappings = defaultdict(list)
    unmatched = 0
    invalid = 0
    for index, row in enumerate(rows):
        filename = PurePosixPath(row[file_column].replace("\\", "/")).name
        matches = by_name[filename]
        if len(matches) != 1:
            unmatched += 1
            continue
        if not row[sample_column] or row[sample_column].casefold() in RESERVED_VALUES or len(row[sample_column]) > 255:
            invalid += 1
            continue
        mappings[matches[0]].append(index)
    warnings = []
    if unmatched:
        warnings.append(f"{unmatched} rows have no unique supported acquisition filename match")
    if invalid:
        warnings.append(f"{invalid} rows have missing or unsupported sample names")
    if "assay name" not in normalized:
        warnings.append("No assay name column is present. Mapping uses acquisition filenames")
    return {"file_id": file_id, "filename": source["filename"], "url": url,
            "sha256": hashlib.sha256(content).hexdigest(), "columns": columns, "rows": rows,
            "mappings": dict(mappings), "warnings": warnings}


def subset(document, file_id):
    indices = document["mappings"].get(file_id, [])
    if not indices:
        return None
    return {"file_id": document["file_id"], "filename": document["filename"], "url": document["url"],
            "sha256": document["sha256"], "columns": document["columns"],
            "rows": [document["rows"][index] for index in indices], "source_rows": [index + 2 for index in indices]}


def apply(session, artifact, snapshot, storage):
    if not snapshot:
        return
    run = artifact.run
    if not artifact.metadata_json.get("sdrf_import"):
        cells = [group_cells(snapshot["columns"], row) for row in snapshot["rows"]]
        dataset = artifact.metadata_json.get("accession") or file_dataset(snapshot["filename"])
        # Keep existing sample annotations when the repository disagrees.
        store_rows(session, run, cells, Changes(keep=True, runs={run.id}), dataset)
        run.metadata_json = {**run.metadata_json, "sdrf_import": {"filename": snapshot["filename"], "dataset": dataset}}
        artifact.metadata_json = {**artifact.metadata_json, "sdrf_import": {
            "filename": snapshot["filename"], "sha256": snapshot["sha256"], "url": snapshot["url"],
            "source_rows": snapshot["source_rows"], "imported_rows": len(snapshot["rows"]),
        }}
        session.commit()
        session.expire(run, ["sample_links", "sample", "samples"])
    materializer = LibraryMaterializer(storage)
    materializer.write_project_manifest(run.experiment.project)
    materializer.materialize_artifact(artifact)
