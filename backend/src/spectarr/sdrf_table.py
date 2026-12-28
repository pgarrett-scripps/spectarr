"""SDRF values of runs.

Runs, samples and the links between them hold the values. Every SDRF file is written from them, so there is
no second copy that can differ.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from .models import Artifact, ArtifactRole, ArtifactState, Experiment, Run, RunSample, Sample, SdrfImport
from .run_facts import DATE_COLUMN, INSTRUMENT_COLUMN, METHOD_COLUMN, RESERVED_VALUES, refresh_run_facts, sdrf_values
from .sciex import is_sciex_run

SDRF_VERSION = "v1.1.0"
BASE_TEMPLATE = f"ms-proteomics {SDRF_VERSION}"
SOURCE_COLUMN = "source name"
ASSAY_COLUMN = "assay name"
LABEL_COLUMN = "comment[label]"
FILE_COLUMN = "comment[data file]"
OTHER_FILES_COLUMN = "comment[associated data file]"
TEMPLATE_COLUMN = "comment[sdrf template]"
ACCESSION_COLUMN = "comment[proteomexchange accession number]"
POOLED_COLUMN = "characteristics[pooled sample]"
LABEL_FREE = "label free sample"
MISSING = "not available"
REQUIRED_COLUMNS = [
    SOURCE_COLUMN,
    "characteristics[organism]",
    "characteristics[organism part]",
    "characteristics[disease]",
    "characteristics[biological replicate]",
    ASSAY_COLUMN,
    "technology type",
    METHOD_COLUMN,
    LABEL_COLUMN,
    INSTRUMENT_COLUMN,
    "comment[cleavage agent details]",
    "comment[fraction identifier]",
    "comment[technical replicate]",
    FILE_COLUMN,
    "comment[sdrf version]",
    TEMPLATE_COLUMN,
]
DEFAULTS = {
    "characteristics[biological replicate]": "1",
    "technology type": "proteomic profiling by mass spectrometry",
    "comment[fraction identifier]": "1",
    "comment[technical replicate]": "1",
    "comment[sdrf version]": SDRF_VERSION,
    TEMPLATE_COLUMN: BASE_TEMPLATE,
}
# Short names that samples and runs made through the API can use.
SAMPLE_NAMES = {
    "characteristics[organism]": ("organism",),
    "characteristics[organism part]": ("organism_part", "tissue"),
    "characteristics[disease]": ("disease",),
    "characteristics[biological replicate]": ("biological_replicate",),
    "comment[cleavage agent details]": ("cleavage_agent",),
}
RUN_NAMES = {
    "technology type": ("technology_type",),
    "comment[fraction identifier]": ("fraction_identifier",),
    "comment[technical replicate]": ("technical_replicate",),
}
MEASURED_COLUMNS = {INSTRUMENT_COLUMN, METHOD_COLUMN, DATE_COLUMN}
# Spectarr writes these from the run itself.
OWN_COLUMNS = {SOURCE_COLUMN, LABEL_COLUMN, FILE_COLUMN, OTHER_FILES_COLUMN}
ACCESSION = re.compile(r"(?:PXD|JPST|MSV|IPX|PASS|RPXD)\d{4,}", re.IGNORECASE)

Cells = dict[str, list[str]]


@dataclass
class TableRow:
    id: str
    run: Run
    link: RunSample | None
    cells: Cells
    values: list[str] = field(default_factory=list)

    @property
    def sample(self) -> Sample | None:
        return self.link.sample if self.link else self.run.sample

    @property
    def artifact_id(self) -> str | None:
        files = ready_sources(self.run)
        return files[0].id if files else None


@dataclass
class Table:
    columns: list[str]
    rows: list[TableRow]

    @property
    def templates(self) -> list[str]:
        return list(dict.fromkeys(value for row in self.rows for value in row.cells[TEMPLATE_COLUMN])) or [BASE_TEMPLATE]

    def encode(self) -> bytes:
        return serialize_sdrf(self.columns, [row.values for row in self.rows])

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.encode()).hexdigest()


def serialize_sdrf(columns: list[str], rows: list[list[str]]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter="\t", lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


# Files


def source_priority(filename: str) -> tuple[int, str]:
    lower = filename.casefold()
    return (1 if lower.endswith((".wiff.scan", ".scan", ".idx")) else 0, lower)


def is_ready_source(artifact: Artifact) -> bool:
    return artifact.role == ArtifactRole.SOURCE and artifact.state == ArtifactState.READY


def ready_sources(run: Run) -> list[Artifact]:
    """List the original files of a run, with the file that software opens first."""
    return sorted(filter(is_ready_source, run.artifacts), key=lambda item: source_priority(item.original_filename))


def submission_filename(artifact: Artifact) -> str:
    if is_sciex_run(artifact):
        return artifact.original_filename
    return Path(artifact.library_path or artifact.original_filename).name


def source_files(run: Run, *, library: bool = True) -> list[str]:
    """Name every original file of a run, as in the library or as it was before the import."""
    names: list[str] = []
    for artifact in ready_sources(run):
        names.append(submission_filename(artifact) if library else artifact.original_filename)
        if is_sciex_run(artifact):
            names.extend(
                item["path"] for item in (artifact.bundle_manifest or {})["files"]
                if item["path"].casefold() != artifact.original_filename.casefold()
            )
    return names


# Reading


def as_list(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value]
    return [str(item) for item in items if item not in (None, "")]


def stored(values: list[str]) -> str | list[str]:
    return values[0] if len(values) == 1 else values


def is_blank(values: list[str]) -> bool:
    return not values or values == [MISSING]


def sdrf_keys(values: dict[str, Any]) -> Cells:
    cells = {key.casefold().strip(): as_list(value) for key, value in values.items() if "[" in key}
    return {key: value for key, value in cells.items() if value}


def named_values(source: dict[str, Any], names: Mapping[str, tuple[str, ...]]) -> Cells:
    found = {column: next((as_list(source[key]) for key in keys if as_list(source.get(key))), []) for column, keys in names.items()}
    return {column: value for column, value in found.items() if value}


def sample_given(sample: Sample | None) -> Cells:
    if sample is None:
        return {}
    return {**named_values(sample.metadata_json, SAMPLE_NAMES), **sdrf_keys(sample.metadata_json)}


def run_given(run: Run) -> Cells:
    values = {key.casefold().strip(): as_list(value) for key, value in run.metadata_json.get("sdrf", {}).items()}
    values = {key: value for key, value in values.items() if value and key not in OWN_COLUMNS}
    return {**named_values(run.metadata_json, RUN_NAMES), **values}


def run_links(run: Run) -> list[RunSample | None]:
    return [*run.sample_links] or [None]


def file_cells(run: Run, library: bool) -> Cells:
    files = source_files(run, library=library)
    return {FILE_COLUMN: files[:1] or [MISSING], **({OTHER_FILES_COLUMN: files[1:]} if files[1:] else {})}


def row_cells(run: Run, link: RunSample | None) -> Cells:
    sample = link.sample if link else run.sample
    cells = {**sample_given(sample), **run_given(run), **(sdrf_keys(link.metadata_json) if link else {})}
    for column, value in sdrf_values(run).items():
        if is_blank(cells.get(column, [])):
            cells[column] = [value]
    for column in REQUIRED_COLUMNS:
        cells.setdefault(column, [DEFAULTS.get(column, MISSING)])
    cells.update(file_cells(run, library=False))
    cells[SOURCE_COLUMN] = [source_name(sample) if sample else run.name]
    cells[LABEL_COLUMN] = [link.label if link else LABEL_FREE]
    if ASSAY_COLUMN not in run_given(run):
        cells[ASSAY_COLUMN] = [run.name]
    return cells


def source_name(sample: Sample) -> str:
    """Name a sample as its SDRF file did. Spectarr's own name can be longer to keep two datasets apart."""
    return str(sample.metadata_json.get("sdrf_name") or sample.name)


def sample_dataset(sample: Sample) -> str:
    return str(sample.metadata_json.get("sdrf_dataset") or "")


def sample_names(sample: Sample) -> set[str]:
    names = {sample.name, source_name(sample)}
    return names | {f"{source_name(sample)} ({sample_dataset(sample)})"} if sample_dataset(sample) else names


def column_group(column: str) -> int:
    if column == SOURCE_COLUMN:
        return 0
    if column.startswith("characteristics["):
        return 1
    if column == ASSAY_COLUMN:
        return 2
    if column.startswith("factor value["):
        return 4
    return 3


def build_table(runs: Iterable[Run], *, library: bool = False) -> Table:
    """Describe runs in SDRF rows. Files have their original names, or their names in the library."""
    ordered = sorted(runs, key=lambda run: (run.experiment.name.casefold(), run.name.casefold(), run.id))
    rows = [
        TableRow(link.id if link else f"run:{run.id}", run, link, row_cells(run, link))
        for run in ordered for link in run_links(run)
    ]
    datasets: defaultdict[str, set[str]] = defaultdict(set)
    assays: defaultdict[str, set[str]] = defaultdict(set)
    names: defaultdict[str, set[str]] = defaultdict(set)
    files: defaultdict[str, set[str]] = defaultdict(set)
    for row in rows:
        files[row.cells[FILE_COLUMN][0]].add(row.run.id)
        if row.sample:
            datasets[row.cells[SOURCE_COLUMN][0]].add(sample_dataset(row.sample))
        assays[row.cells[ASSAY_COLUMN][0]].add(row.run.id)
        names[row.run.name].add(row.run.id)
    counts: dict[str, int] = {}
    for row in rows:
        name, assay = row.cells[SOURCE_COLUMN][0], row.cells[ASSAY_COLUMN][0]
        # The same name means the same sample, unless two datasets happen to use it.
        if row.sample and sample_dataset(row.sample) and len(datasets[name]) > 1:
            row.cells[SOURCE_COLUMN] = [f"{name} ({sample_dataset(row.sample)})"]
        if len(assays[assay]) > 1:
            unique = len(names[row.run.name]) == 1
            row.cells[ASSAY_COLUMN] = [row.run.name if unique else f"{row.run.name} {row.run.id[:8]}"]
        if library or len(files[row.cells[FILE_COLUMN][0]]) > 1:
            row.cells.update(file_cells(row.run, library=True))
        for column, values in row.cells.items():
            counts[column] = max(counts.get(column, 0), len(values))
    for column in REQUIRED_COLUMNS:
        counts.setdefault(column, 1)
    places = {column: index for index, column in enumerate(REQUIRED_COLUMNS)}
    order = sorted(counts, key=lambda column: (column_group(column), places.get(column, len(places))))
    columns = [column for column in order for _ in range(counts[column])]
    for row in rows:
        for column in order:
            values = row.cells.get(column, [])
            blank = MISSING if column != OTHER_FILES_COLUMN and not values else "not applicable"
            row.values.extend([*values, *[blank] * (counts[column] - len(values))])
    return Table(columns, rows)


def project_runs(session: Session, project_id: str, experiment_id: str | None = None) -> list[Run]:
    query = select(Run).join(Run.experiment).where(Experiment.project_id == project_id)
    if experiment_id:
        query = query.where(Run.experiment_id == experiment_id)
    return load_runs(session, query)


def load_runs(session: Session, query) -> list[Run]:
    return list(session.scalars(query.options(
        joinedload(Run.experiment), joinedload(Run.sample), joinedload(Run.instrument), selectinload(Run.artifacts),
        selectinload(Run.sample_links).joinedload(RunSample.sample),
    )))


# Matching the rows of an SDRF file to runs


def plain_filename(value: str) -> str:
    name = PurePosixPath(value.replace("\\", "/")).name.casefold()
    for suffix in (".gz", ".zip", ".tar"):
        name = name.removesuffix(suffix)
    return name


def file_stem(name: str) -> str:
    return name.rsplit(".", 1)[0]


def run_filenames(run: Run) -> set[str]:
    return {plain_filename(name) for item in ready_sources(run) for name in (item.original_filename, submission_filename(item))}


def group_cells(columns: list[str], values: list[str]) -> Cells:
    cells: Cells = {}
    for column, value in zip(columns, values, strict=True):
        cells.setdefault(column.casefold().strip(), []).append(value.strip())
    # Repeated columns are padded in rows that need fewer of them.
    padding = {"", MISSING, "not applicable"}
    return {
        column: ([item for item in items if item not in padding] or items[:1]) if len(items) > 1 else items
        for column, items in cells.items()
    }


def match_rows(runs: list[Run], rows: list[Cells]) -> list[Run | None]:
    """Find the run of each row by its file name. A row stays open when no run or several runs fit."""
    exact: defaultdict[str, dict[str, Run]] = defaultdict(dict)
    stems: defaultdict[str, dict[str, Run]] = defaultdict(dict)
    named: defaultdict[str, dict[str, Run]] = defaultdict(dict)
    for run in runs:
        for name in run_filenames(run):
            exact[name][run.id] = run
            stems[file_stem(name)][run.id] = run
        for name in {run.name, *run_given(run).get(ASSAY_COLUMN, [])}:
            named[name][run.id] = run
    found: list[Run | None] = []
    for cells in rows:
        name = plain_filename("".join(cells.get(FILE_COLUMN, [])[:1]))
        by_name = named.get("".join(cells.get(ASSAY_COLUMN, [])[:1]), {})
        known = name not in ("", *RESERVED_VALUES)
        by_file = (exact.get(name) or stems.get(file_stem(name)) or {}) if known else {}
        choices = by_file
        if len(by_file) != 1:
            choices = {key: run for key, run in by_name.items() if not by_file or key in by_file}
        found.append(next(iter(choices.values())) if len(choices) == 1 else None)
    return found


def dataset_name(cells: Cells, filename: str | None) -> str:
    """Name the dataset of a row by its accession, or by the SDRF file when there is none."""
    given = cells.get(ACCESSION_COLUMN, [])
    if not is_blank(given):
        return given[0]
    found = ACCESSION.search(filename or "")
    if found:
        return found.group().upper()
    return re.sub(r"(\.sdrf)?\.(tsv|txt)$", "", filename or "", flags=re.IGNORECASE)


# Writing


@dataclass
class Changes:
    """How to combine new values with the values that runs and samples have.

    replace: an edited table, where an emptied cell or a removed column clears the value.
    keep: existing values win. Without either, the new values win and empty cells change nothing.
    """

    replace: bool = False
    keep: bool = False
    before: dict[str, Cells] = field(default_factory=dict)

    def merge(self, given: Cells, shown: Cells, new: Cells) -> Cells:
        merged = dict(given)
        for column, values in new.items():
            values = [value for value in values if value]
            if column in MEASURED_COLUMNS and is_blank(values):
                values = []
            if values == shown.get(column) or (self.keep and not is_blank(given.get(column, []))):
                continue
            if self.replace:
                merged.pop(column, None)
                if values:
                    merged[column] = values
            elif values and not (is_blank(values) and column in shown):
                merged[column] = values
        if self.replace:
            merged = {column: values for column, values in merged.items() if column in new}
        return merged


def save_sample(sample: Sample, new: Cells, changes: Changes) -> None:
    given = sample_given(sample)
    # Several rows can show one sample. Each is compared with the values from before the change.
    shown = changes.before.setdefault(sample.id, {
        **{column: [DEFAULTS.get(column, MISSING)] for column in REQUIRED_COLUMNS if column.startswith("characteristics[")}, **given,
    })
    comments = {column: values for column, values in given.items() if column.startswith("comment[")}
    merged = changes.merge({key: value for key, value in given.items() if key not in comments}, shown, new)
    if {**merged, **comments} == given:
        return
    names = {name for column in SAMPLE_NAMES if column not in comments for name in SAMPLE_NAMES[column]}
    rest = {
        key: value for key, value in sample.metadata_json.items()
        if key not in names and not key.casefold().strip().startswith("characteristics[")
    }
    sample.metadata_json = {**rest, **{column: stored(values) for column, values in merged.items()}}


def find_sample(session: Session, run: Run, name: str, dataset: str) -> Sample:
    linked = [link.sample for link in run.sample_links]
    near = [sample for sample in run.experiment.samples if sample_dataset(sample) in ("", dataset) or not dataset]
    near.sort(key=lambda sample: sample_dataset(sample) != dataset)
    sample = next((item for item in [*linked, *near] if name in sample_names(item)), None)
    if sample is None:
        taken = {item.name for item in run.experiment.samples}
        unique = name if name not in taken else f"{name} ({dataset or 'other'})"
        number = 2
        while unique in taken:
            unique, number = f"{name} ({dataset or 'other'}, {number})", number + 1
        sample = Sample(experiment=run.experiment, name=unique[:255], metadata_json={})
        session.add(sample)
        session.flush()
    if dataset and not sample_dataset(sample):
        sample.metadata_json = {**sample.metadata_json, "sdrf_name": name, "sdrf_dataset": dataset}
    return sample


def is_link_column(column: str) -> bool:
    return column.startswith("factor value[") or column == POOLED_COLUMN


def is_sample_column(column: str) -> bool:
    return column.startswith("characteristics[") and column != POOLED_COLUMN


def store_rows(session: Session, run: Run, rows: list[Cells], changes: Changes, dataset: str = "") -> None:
    """Store the SDRF rows of one run in the run, its samples and their links."""
    shown = [row_cells(run, link) for link in run_links(run)]
    given = run_given(run)
    if run.sample and not run.sample_links:
        run.sample_links.append(RunSample(run=run, sample=run.sample, position=0, metadata_json={}))
        session.flush()

    # A value that every row shares belongs to the run. Other values belong to one sample in the run.
    shared: Cells = {}
    own: list[Cells] = [{} for _ in rows]
    for column in dict.fromkeys(column for cells in rows for column in cells):
        if column in OWN_COLUMNS or is_sample_column(column):
            continue
        values = [cells.get(column, []) for cells in rows]
        if column == ASSAY_COLUMN and values[0] in ([run.name], [f"{run.name} {run.id[:8]}"]):
            values = [shown[0][ASSAY_COLUMN]] * len(rows)
        if not is_link_column(column) and all(value == values[0] for value in values):
            shared[column] = values[0]
        else:
            for target, value in zip(own, values, strict=True):
                target[column] = value
    common = {column: values for column, values in shown[0].items() if all(cells.get(column) == values for cells in shown)}
    merged = changes.merge({key: value for key, value in given.items() if key not in own[0]}, common, shared)

    links: dict[tuple[str, str], dict[str, Any]] = {}
    for cells, extra in zip(rows, own, strict=True):
        name = "".join(cells.get(SOURCE_COLUMN, [])[:1])
        about_sample = {column: values for column, values in cells.items() if is_sample_column(column)}
        extra = {column: [value for value in values if value] for column, values in extra.items()}
        if name.casefold() in ("", *RESERVED_VALUES):
            continue
        if not run.sample_links and name == run.name and changes.replace:
            unchanged = all(values == shown[0].get(column) for column, values in {**about_sample, **extra}.items())
            if unchanged:
                continue
        label = "".join(cells.get(LABEL_COLUMN, [])[:1])
        label = label if label.casefold() not in ("", *RESERVED_VALUES) else LABEL_FREE
        sample = find_sample(session, run, name, dataset)
        save_sample(sample, about_sample, changes)
        if (sample.id, label) in links:
            continue
        old = next((link for link in run.sample_links if link.sample_id == sample.id and link.label == label), None)
        before = old.metadata_json if old else {}
        kept = {key: value for key, value in before.items() if "[" not in key}
        own_values = {} if changes.replace else sdrf_keys(before)
        own_values.update({
            column: value for column, value in extra.items()
            if value and not (is_blank(value) and column in own_values) and not (changes.keep and column in own_values)
        })
        metadata = {**kept, **{column: stored(value) for column, value in own_values.items() if column not in shared}}
        links[(sample.id, label)] = {
            "sample": sample, "label": label, "role": old.role if old else "analyte", "metadata_json": metadata,
            "position": len(links),
        }
    current = {(link.sample_id, link.label): link for link in run.sample_links}
    if links and set(links) == set(current):
        for key, link in links.items():
            current[key].metadata_json = link["metadata_json"]
            current[key].position = link["position"]
    elif links and not (changes.keep and current):
        run.sample_links.clear()
        session.flush()
        run.sample_links.extend(RunSample(**link) for link in links.values())
        run.sample = next(iter(links.values()))["sample"]
    run.metadata_json = {
        **{key: value for key, value in run.metadata_json.items() if key not in {name for names in RUN_NAMES.values() for name in names}},
        "sdrf": {column: stored(values) for column, values in merged.items()},
    }
    refresh_run_facts(run)
    session.flush()


def import_rows(
    session: Session, runs: list[Run], columns: list[str], rows: list[list[str]], filename: str | None, *, keep: bool = False
) -> int:
    """Fill in the runs that an SDRF file describes and count its rows that found a run."""
    cells = [group_cells(columns, row) for row in rows]
    by_run: dict[str, tuple[Run, list[Cells]]] = {}
    for row, run in zip(cells, match_rows(runs, cells), strict=True):
        if run is not None:
            by_run.setdefault(run.id, (run, []))[1].append(row)
    changes = Changes(keep=keep)
    for run, items in by_run.values():
        dataset = dataset_name(items[0], filename)
        store_rows(session, run, items, changes, dataset)
        run.metadata_json = {**run.metadata_json, "sdrf_import": {"filename": filename, "dataset": dataset}}
    return sum(len(items) for _, items in by_run.values())


def save_table(session: Session, runs: list[Run], columns: list[str], rows: list[tuple[str | None, str | None, list[str]]]) -> None:
    """Store an edited table. Each row names its run and sample. Runs that are not in the table stay as they are."""
    cells = [group_cells(columns, values) for _, _, values in rows]
    known = {run.id: run for run in runs}
    matched = match_rows(runs, cells)
    by_run: dict[str, list[Cells]] = {}
    new_names: defaultdict[str, list[str]] = defaultdict(list)
    for position, ((run_id, sample_id, _), found) in enumerate(zip(rows, matched, strict=True)):
        run = known.get(run_id) if run_id else found
        if run is None:
            raise ValueError(f"Row {position + 1} does not belong to a run")
        by_run.setdefault(run.id, []).append(cells[position])
        if sample_id:
            new_names[sample_id].append("".join(cells[position].get(SOURCE_COLUMN, [])[:1]))
    samples = {link.sample_id: link.sample for run in runs for link in run.sample_links}
    for sample_id, names in new_names.items():
        sample, name = samples.get(sample_id), names[0]
        # The same new name in every row of a sample renames it. Otherwise the row points to another sample.
        if (
            sample is None or len(set(names)) > 1 or len(names) != len(sample.run_links) or name in sample_names(sample)
            or name.casefold() in ("", *RESERVED_VALUES) or any(name in sample_names(item) for item in sample.experiment.samples)
        ):
            continue
        sample.name = name[:255]
        if "sdrf_name" in sample.metadata_json:
            sample.metadata_json = {**sample.metadata_json, "sdrf_name": name}
    changes = Changes(replace=True)
    for position, row in enumerate(cells):
        run = known.get(rows[position][0] or "") or matched[position]
        if run and len(by_run[run.id]) > 1 and "".join(row.get(SOURCE_COLUMN, [])[:1]).casefold() in ("", *RESERVED_VALUES):
            raise ValueError(f"Row {position + 1} needs a sample name")
    for run_id, items in by_run.items():
        store_rows(session, known[run_id], items, changes)


def apply_waiting_rows(session: Session, run: Run) -> None:
    """Fill in a new run from an SDRF file that was imported before the run arrived."""
    if run.metadata_json.get("sdrf_import"):
        return
    project_id = run.experiment.project_id
    imports = list(session.scalars(
        select(SdrfImport)
        .where(SdrfImport.project_id == project_id, or_(SdrfImport.experiment_id.is_(None), SdrfImport.experiment_id == run.experiment_id))
        .order_by(SdrfImport.created_at.desc(), SdrfImport.id)
    ))
    names = [artifact.original_filename for artifact in ready_sources(run)]
    if not imports or not names:
        return
    others = session.scalar(
        select(Artifact.id).join(Artifact.run).join(Run.experiment).where(
            Experiment.project_id == project_id, Artifact.role == ArtifactRole.SOURCE, Artifact.state == ArtifactState.READY,
            Artifact.original_filename.in_(names), Run.id != run.id,
        ).limit(1)
    )
    for item in imports:
        # Two runs with the same file name cannot be told apart in a whole project.
        if others and item.experiment_id is None:
            continue
        if import_rows(session, [run], item.columns, item.rows, item.filename, keep=True):
            return


def move_samples(session: Session, run: Run, links: list[RunSample]) -> None:
    """Give a moved run the same samples in its new experiment."""
    copies: list[dict[str, Any]] = []
    for link in links:
        old = link.sample
        if old.experiment_id == run.experiment.id:
            sample = old
        else:
            sample = find_sample(session, run, source_name(old), sample_dataset(old))
            sample.metadata_json = {**old.metadata_json, **sample.metadata_json}
        copies.append({
            "sample": sample, "label": link.label, "role": link.role, "position": link.position, "metadata_json": link.metadata_json,
        })
    run.sample_links.clear()
    session.flush()
    run.sample_links.extend(RunSample(**copy) for copy in copies)
    run.sample = copies[0]["sample"] if copies else None
