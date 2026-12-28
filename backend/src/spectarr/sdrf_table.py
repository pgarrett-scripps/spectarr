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
ACCESSION = re.compile(r"(?:RPXD|PXD|JPST|MSV|IPX|PASS)\d{4,}", re.IGNORECASE)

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
    return all(value in ("", MISSING) for value in values)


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


def link_given(link: RunSample | None) -> Cells:
    if link is None:
        return {}
    named_columns = {column: as_list(value) for column, value in link.metadata_json.get("sdrf", {}).items()}
    return {**sdrf_keys(link.metadata_json), **named_columns}


def link_metadata(before: dict[str, Any], values: Cells) -> dict[str, Any]:
    """Store SDRF values in a link. Columns without brackets, such as assay name, have their own place."""
    rest = {key: value for key, value in before.items() if "[" not in key and key != "sdrf"}
    plain = {column: stored(value) for column, value in values.items() if "[" not in column}
    return {
        **rest, **{column: stored(value) for column, value in values.items() if "[" in column}, **({"sdrf": plain} if plain else {}),
    }


def row_cells(run: Run, link: RunSample | None) -> Cells:
    cells = run_cells(run, {**sample_given(link.sample if link else run.sample), **run_given(run), **link_given(link)})
    sample = link.sample if link else run.sample
    cells[SOURCE_COLUMN] = [source_name(sample) if sample else run.name]
    cells[LABEL_COLUMN] = [link.label if link else LABEL_FREE]
    return cells


def run_cells(run: Run, given: Cells) -> Cells:
    """Complete given values with what the files say and with defaults."""
    cells = dict(given)
    assay = cells.get(ASSAY_COLUMN)
    for column, value in sdrf_values(run).items():
        if is_blank(cells.get(column, [])):
            cells[column] = [value]
    for column in REQUIRED_COLUMNS:
        cells.setdefault(column, [DEFAULTS.get(column, MISSING)])
    cells.update(file_cells(run, library=False))
    cells[ASSAY_COLUMN] = assay or [run.name]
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
    order = sorted(counts, key=lambda column: (column_group(column), places.get(column, len(places)), column))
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


def match_rows(runs: list[Run], rows: list[Cells], *, files_only: bool = False) -> list[Run | None]:
    """Find the run of each row by its file name. The assay name decides between equal names, or when no file is given."""
    exact: defaultdict[str, dict[str, Run]] = defaultdict(dict)
    stems: defaultdict[str, dict[str, Run]] = defaultdict(dict)
    by_assay: defaultdict[str, dict[str, Run]] = defaultdict(dict)
    for run in runs:
        for name in run_filenames(run):
            exact[name][run.id] = run
            stems[file_stem(name)][run.id] = run
        for name in set() if files_only else {run.name, *run_given(run).get(ASSAY_COLUMN, [])}:
            by_assay[name][run.id] = run
    found: list[Run | None] = []
    for cells in rows:
        name = plain_filename("".join(cells.get(FILE_COLUMN, [])[:1]))
        by_name = by_assay.get("".join(cells.get(ASSAY_COLUMN, [])[:1]), {})
        known = name not in ("", *RESERVED_VALUES)
        by_file = (exact.get(name) or stems.get(file_stem(name)) or {}) if known else {}
        choices = by_file
        if len(by_file) > 1:
            choices = {key: run for key, run in by_name.items() if key in by_file}
        elif not known:
            choices = by_name
        found.append(next(iter(choices.values())) if len(choices) == 1 else None)
    return found


def row_dataset(cells: Cells) -> str:
    return named(cells, ACCESSION_COLUMN)


def file_dataset(filename: str) -> str:
    """Name the dataset of an SDRF file by the accession in its name, or by the name itself."""
    found = ACCESSION.search(filename)
    return found.group().upper() if found else re.sub(r"(\.sdrf)?\.(tsv|txt)$", "", filename, flags=re.IGNORECASE)


def described_files(columns: list[str], rows: list[list[str]]) -> set[str]:
    return {plain_filename(named(group_cells(columns, row), FILE_COLUMN)) for row in rows} - {""}


def add_import(
    session: Session, project_id: str, experiment_id: str | None, filename: str, columns: list[str], rows: list[list[str]]
) -> SdrfImport:
    """Keep an SDRF file. It replaces an older version of itself, but not another file with the same name."""
    earlier = list(session.scalars(select(SdrfImport).where(SdrfImport.project_id == project_id)))
    files = described_files(columns, rows)
    dataset = file_dataset(filename)
    same = [
        item for item in earlier
        if item.filename == filename and item.experiment_id == experiment_id
        and (files & described_files(item.columns, item.rows) or item.rows == rows)
    ]
    if same:
        dataset = same[0].dataset
    elif not ACCESSION.search(filename):
        taken = {item.dataset for item in earlier}
        name, number = dataset, 2
        while dataset in taken:
            dataset, number = f"{name} {number}", number + 1
    for item in same:
        session.delete(item)
    added = SdrfImport(
        project_id=project_id, experiment_id=experiment_id, filename=filename, dataset=dataset, columns=columns, rows=rows,
    )
    session.add(added)
    return added


# Writing


@dataclass
class Changes:
    """How to combine new values with the values that runs and samples have.

    replace: an edited table, where an emptied cell or a removed column clears the value.
    keep: existing values win. Without either, the new values win and empty cells change nothing.
    runs: the runs that this change describes. A sample that other runs use as well is not changed by an import.
    renamed: runs whose assay name the edited table replaced with a generated one.
    """

    replace: bool = False
    keep: bool = False
    runs: set[str] = field(default_factory=set)
    renamed: set[str] = field(default_factory=set)
    before: dict[str, Cells] = field(default_factory=dict)

    def merge(self, given: Cells, shown: Cells, new: Cells) -> Cells:
        merged = dict(given)
        for column, values in new.items():
            values = [value for value in values if value]
            if column in MEASURED_COLUMNS and is_blank(values):
                values = []
            if values == shown.get(column) or (self.keep and not is_blank(given.get(column, []))):
                continue
            if is_blank(values) and column not in shown:
                # An empty new column. Another row can have given it a value already.
                if values:
                    merged.setdefault(column, values)
            elif self.replace:
                merged.pop(column, None)
                if values:
                    merged[column] = values
            elif not is_blank(values):
                merged[column] = values
        if self.replace:
            merged = {column: values for column, values in merged.items() if column in new}
        return merged

    def covers(self, sample: Sample) -> bool:
        return all(link.run_id in self.runs for link in sample.run_links)


def is_sample_column(column: str) -> bool:
    return column.startswith("characteristics[") and column != POOLED_COLUMN


def merge_sample(sample: Sample, new: Cells, changes: Changes) -> Cells:
    given = {column: values for column, values in sample_given(sample).items() if is_sample_column(column)}
    # Several rows can show one sample. Each is compared with the values from before the change.
    shown = changes.before.setdefault(sample.id, {
        **{column: [DEFAULTS.get(column, MISSING)] for column in REQUIRED_COLUMNS if is_sample_column(column)}, **given,
    })
    return changes.merge(given, shown, new)


def save_sample(sample: Sample, new: Cells, changes: Changes) -> None:
    given = {column: values for column, values in sample_given(sample).items() if is_sample_column(column)}
    merged = merge_sample(sample, new, changes)
    if merged == given:
        return
    names = {name for column in SAMPLE_NAMES if is_sample_column(column) for name in SAMPLE_NAMES[column]}
    rest = {
        key: value for key, value in sample.metadata_json.items()
        if key not in names and not is_sample_column(key.casefold().strip())
    }
    sample.metadata_json = {**rest, **{column: stored(values) for column, values in merged.items()}}


def create_sample(session: Session, experiment: Experiment, name: str, dataset: str) -> Sample:
    taken = {item.name for item in experiment.samples}
    unique, number = name, 2
    if name in taken:
        unique = f"{name} ({dataset or 'other'})"
    while unique in taken:
        unique, number = f"{name} ({dataset or 'other'}, {number})", number + 1
    metadata = {"sdrf_name": name, "sdrf_dataset": dataset} if dataset else {"sdrf_name": name} if unique != name else {}
    sample = Sample(experiment=experiment, name=unique[:255], metadata_json=metadata)
    session.add(sample)
    session.flush()
    return sample


def edited_sample(session: Session, run: Run, name: str, sample_id: str | None) -> tuple[Sample, bool]:
    """Find the sample that an edited row names, and tell whether the row describes it."""
    linked = [link.sample for link in run.sample_links]
    known = sorted([*linked, *run.experiment.samples], key=lambda item: item.id != sample_id)
    sample = next((item for item in known if name in sample_names(item)), None)
    if sample is None:
        return create_sample(session, run.experiment, name, ""), True
    # A row that now points to another sample still shows the values of its old one.
    return sample, sample.id == sample_id or (sample_id is None and sample in linked)


def fill_sample(sample: Sample, typed: Cells, changes: Changes) -> None:
    """Add what a person typed in a row that now points to this sample."""
    given = sample_given(sample)
    for column, values in typed.items():
        if not is_blank(given.get(column, [])) and given[column] != values:
            raise ValueError(f'Sample "{source_name(sample)}" already has {column} "{given[column][0]}"')
    save_sample(sample, typed, Changes(before=changes.before))


def imported_sample(session: Session, run: Run, name: str, dataset: str, about: Cells, changes: Changes) -> Sample:
    """Find the sample that an imported row means, or make one. Samples of other runs and datasets are left alone."""
    linked = [link.sample for link in run.sample_links]
    near = [item for item in run.experiment.samples if sample_dataset(item) in ("", dataset)]
    near.sort(key=lambda item: sample_dataset(item) != dataset)
    for sample in [*linked, *near]:
        if name not in sample_names(sample):
            continue
        given = sample_given(sample)
        stated = {column: values for column, values in about.items() if not is_blank(values)}
        agrees = all(given.get(column, [DEFAULTS.get(column, MISSING)]) == values for column, values in stated.items())
        clashes = any(not is_blank(given.get(column, [])) and given[column] != values for column, values in stated.items())
        ours = changes.covers(sample)
        if (
            (dataset and sample_dataset(sample) == dataset) or agrees
            or (ours and (sample in linked or not changes.keep or not clashes))
        ):
            if dataset and not sample_dataset(sample) and ours:
                sample.metadata_json = {**sample.metadata_json, "sdrf_name": name, "sdrf_dataset": dataset}
            return sample
    return create_sample(session, run.experiment, name, dataset)


def is_link_column(column: str) -> bool:
    return column.startswith("factor value[") or column == POOLED_COLUMN


def is_placeholder(run: Run) -> bool:
    """Tell a sample that an upload made only to have one: named like the run and without any value."""
    if len(run.sample_links) != 1:
        return False
    link = run.sample_links[0]
    sample = link.sample
    return (
        link.label == LABEL_FREE and not link.metadata_json and sample.name == run.name and not sample.metadata_json
        and not sample.description and all(item.run_id == run.id for item in sample.run_links)
    )


def named(cells: Cells, column: str) -> str:
    value = "".join(cells.get(column, [])[:1])
    return "" if value.casefold() in RESERVED_VALUES else value


@dataclass
class Channel:
    """One sample in a run, with every value of the run that applies to it."""

    sample: Sample | None
    label: str = LABEL_FREE
    role: str = "analyte"
    metadata: dict[str, Any] = field(default_factory=dict)
    values: Cells = field(default_factory=dict)
    shown: Cells = field(default_factory=dict)


def common_cells(items: list[Cells]) -> Cells:
    return {column: values for column, values in items[0].items() if all(item.get(column) == values for item in items)}


def read_channels(run: Run) -> list[Channel]:
    if not run.sample_links:
        return [Channel(None, values=run_given(run), shown=row_cells(run, None))]
    return [
        Channel(link.sample, link.label, link.role, link.metadata_json, {**run_given(run), **link_given(link)}, row_cells(run, link))
        for link in run.sample_links
    ]


def write_channels(session: Session, run: Run, channels: list[Channel]) -> None:
    """Store a value in the run when all its samples share it, and otherwise in the links. No value gets lost."""
    linked = [channel for channel in channels if channel.sample]
    shared = common_cells([channel.values for channel in channels])
    if linked:
        shared = {column: values for column, values in shared.items() if not is_link_column(column)}
        planned = [
            {
                "sample": channel.sample, "label": channel.label, "role": channel.role, "position": position,
                "metadata_json": link_metadata(
                    channel.metadata, {column: values for column, values in channel.values.items() if column not in shared}
                ),
            }
            for position, channel in enumerate(linked)
        ]
        save_links(session, run, planned)
    names = {name for names in RUN_NAMES.values() for name in names}
    run.metadata_json = {
        **{key: value for key, value in run.metadata_json.items() if key not in names},
        "sdrf": {column: stored(values) for column, values in shared.items()},
    }


def save_links(session: Session, run: Run, planned: list[dict[str, Any]]) -> None:
    current = [(link.sample_id, link.label) for link in run.sample_links]
    if [(item["sample"].id, item["label"]) for item in planned] == current:
        for link, item in zip(run.sample_links, planned, strict=True):
            link.metadata_json = item["metadata_json"]
        return
    unused = run.sample_links[0].sample if is_placeholder(run) else None
    run.sample_links.clear()
    session.flush()
    run.sample_links.extend(RunSample(**item) for item in planned)
    run.sample = planned[0]["sample"]
    session.flush()
    if unused is not None and all(item["sample"] is not unused for item in planned):
        session.expire(unused)
        session.delete(unused)
        session.flush()
        session.expire(run.experiment, ["samples"])


def update_channel(run: Run, channel: Channel, cells: Cells, changes: Changes) -> None:
    new = {column: values for column, values in cells.items() if column not in OWN_COLUMNS and not is_sample_column(column)}
    if new.get(ASSAY_COLUMN) in ([run.name], [f"{run.name} {run.id[:8]}"]) and (not changes.replace or run.id in changes.renamed):
        # A name that Spectarr gave because the assay has none, or shares it with another run.
        new[ASSAY_COLUMN] = channel.shown[ASSAY_COLUMN]
    merged = changes.merge(channel.values, channel.shown, new)
    for column in sample_given(channel.sample):
        # An emptied cell also hides the value that the sample has for it.
        if changes.replace and new.get(column) == [""] and column not in merged:
            merged[column] = [MISSING]
    channel.values = merged


def find_channels(
    session: Session, run: Run, current: list[Channel], cells: Cells, changes: Changes, dataset: str, sample_id: str | None, alone: bool
) -> list[Channel]:
    """Find or make the samples in the run that a row describes, and update them. An unclear row has none."""
    linked = [channel for channel in current if channel.sample]
    name, label = named(cells, SOURCE_COLUMN), named(cells, LABEL_COLUMN)
    about = {column: values for column, values in cells.items() if is_sample_column(column)}
    if not name:
        return []
    if alone and not linked and name == run.name and label in ("", LABEL_FREE) and all(
        is_blank(values) or values == current[0].shown.get(column) for column, values in about.items()
    ):
        # The table shows a run without a sample under its own name.
        return []
    fits = [channel for channel in linked if channel.sample and name in sample_names(channel.sample) and label in ("", channel.label)]
    fits.sort(key=lambda channel: channel.sample is not None and channel.sample.id != sample_id)
    if not fits and not changes.replace:
        # Without a label it is unknown which channel of the run is meant.
        if not label and any(channel.label != LABEL_FREE for channel in linked):
            return []
        if changes.keep and linked and not is_placeholder(run):
            return []
    before = None
    if changes.replace:
        before = next((channel for channel in linked if channel.sample and channel.sample.id == sample_id), None)
        sample, describes = edited_sample(session, run, name, sample_id)
        if describes and (sample_id or not linked):
            save_sample(sample, about, changes)
        elif describes:
            save_sample(sample, about, Changes(before=changes.before))
        else:
            old_values = before.shown if before else current[0].shown if not linked else {}
            fill_sample(sample, {
                column: values for column, values in about.items() if not is_blank(values) and values != old_values.get(column)
            }, changes)
        fits = fits[:1]
    elif changes.keep and fits and fits[0].sample:
        sample = fits[0].sample
        if changes.covers(sample) or (dataset and sample_dataset(sample) == dataset):
            save_sample(sample, about, changes)
    else:
        sample = imported_sample(session, run, name, dataset, about, changes)
        save_sample(sample, about, changes)
    if fits:
        # A row without a label describes every channel of its sample.
        return [replace_channel(channel, sample, label) for channel in fits]
    same = [channel for channel in linked if channel.sample is sample]
    if changes.replace and len(same) == 1:
        return [replace_channel(same[0], sample, label)]
    # What describes another sample does not carry over to a new one.
    given = {column: values for column, values in run_given(run).items() if not linked or not is_link_column(column)}
    if before:
        return [Channel(sample, label or before.label, before.role, before.metadata, before.values, run_cells(run, before.values))]
    return [Channel(sample, label or LABEL_FREE, values=given, shown=run_cells(run, given))]


def replace_channel(channel: Channel, sample: Sample, label: str) -> Channel:
    return Channel(sample, label or channel.label, channel.role, channel.metadata, channel.values, channel.shown)


def store_rows(
    session: Session, run: Run, rows: list[Cells], changes: Changes, dataset: str = "", sample_ids: list[str | None] | None = None
) -> None:
    """Store the SDRF rows of one run in the run, its samples and their links."""
    if run.sample and not run.sample_links:
        run.sample_links.append(RunSample(sample=run.sample, label=LABEL_FREE, role="analyte", position=0, metadata_json={}))
        session.flush()
    current = read_channels(run)
    had_date = any(DATE_COLUMN in channel.values for channel in current)
    channels: dict[tuple[str, str], Channel] = {}
    for cells, sample_id in zip(rows, sample_ids or [None] * len(rows), strict=True):
        for channel in find_channels(session, run, current, cells, changes, dataset, sample_id, len(rows) == 1):
            if channel.sample and (channel.sample.id, channel.label) in channels and changes.replace:
                raise ValueError(f'Run "{run.name}" has the sample "{source_name(channel.sample)}" twice with the label "{channel.label}"')
            if channel.sample and (channel.sample.id, channel.label) not in channels:
                update_channel(run, channel, cells, changes)
                channels[(channel.sample.id, channel.label)] = channel
    result = list(channels.values())
    if not result:
        result = current
        if any(named(cells, LABEL_COLUMN) or named(cells, SOURCE_COLUMN) for cells in rows) and any(channel.label != LABEL_FREE for channel in current):
            # The rows describe other channels than the run has.
            return
        # Only the values that all rows share can be placed.
        for channel in result:
            update_channel(run, channel, common_cells(rows), changes)
    elif not changes.replace:
        labels = {channel.label for channel in result}
        # Channels that the file does not describe stay. A run is either label free or labeled.
        kept = [
            channel for channel in current
            if channel.sample and channel.label not in labels and LABEL_FREE not in {channel.label, *labels}
        ]
        order = {(channel.sample.id, channel.label): index for index, channel in enumerate(current) if channel.sample}
        result = sorted([*result, *kept], key=lambda item: order.get((item.sample.id if item.sample else "", item.label), len(order)))
    write_channels(session, run, result)
    if had_date and not any(DATE_COLUMN in channel.values for channel in result):
        run.acquired_at = None
    refresh_run_facts(run)
    session.flush()


def import_rows(
    session: Session, runs: list[Run], columns: list[str], rows: list[list[str]], filename: str, dataset: str | None = None,
    *, keep: bool = False, files_only: bool = False,
) -> int:
    """Fill in the runs that an SDRF file describes and count its rows that found a run."""
    cells = [group_cells(columns, row) for row in rows]
    by_run: dict[str, tuple[Run, list[Cells]]] = {}
    for row, run in zip(cells, match_rows(runs, cells, files_only=files_only), strict=True):
        if run is not None:
            by_run.setdefault(run.id, (run, []))[1].append(row)
    changes = Changes(keep=keep, runs=set(by_run))
    for run, items in by_run.values():
        name = row_dataset(items[0]) or dataset or file_dataset(filename)
        store_rows(session, run, items, changes, name)
        run.metadata_json = {**run.metadata_json, "sdrf_import": {"filename": filename, "dataset": name}}
    return sum(len(items) for _, items in by_run.values())


def save_table(session: Session, runs: list[Run], columns: list[str], rows: list[tuple[str | None, str | None, list[str]]]) -> None:
    """Store an edited table. Each row names its run and sample. Runs that are not in the table stay as they are."""
    cells = [group_cells(columns, values) for _, _, values in rows]
    known = {run.id: run for run in runs}
    matched = match_rows(runs, cells)
    by_run: dict[str, list[tuple[Cells, str | None]]] = {}
    seen: set[tuple[str, str, str]] = set()
    new_names: defaultdict[str, list[str]] = defaultdict(list)
    for position, ((run_id, sample_id, _), found) in enumerate(zip(rows, matched, strict=True)):
        run = known.get(run_id) if run_id else found
        if run is None:
            raise ValueError(f"Row {position + 1} does not belong to a run")
        by_run.setdefault(run.id, []).append((cells[position], sample_id))
        key = (run.id, named(cells[position], SOURCE_COLUMN), named(cells[position], LABEL_COLUMN))
        if key in seen:
            raise ValueError(f"Row {position + 1} repeats a sample and label of the same run")
        seen.add(key)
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
    changes = Changes(replace=True, renamed={
        row.run.id for row in build_table(runs).rows if row.cells[ASSAY_COLUMN] != row_cells(row.run, row.link)[ASSAY_COLUMN]
    })
    for position, row in enumerate(cells):
        run = known.get(rows[position][0] or "") or matched[position]
        if run and len(by_run[run.id]) > 1 and not named(row, SOURCE_COLUMN):
            raise ValueError(f"Row {position + 1} needs a sample name")
    for run_id, items in by_run.items():
        store_rows(session, known[run_id], [row for row, _ in items], changes, sample_ids=[sample_id for _, sample_id in items])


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
        if import_rows(session, [run], item.columns, item.rows, item.filename, item.dataset, keep=True, files_only=True):
            return


def move_samples(session: Session, run: Run, links: list[RunSample]) -> None:
    """Give a moved run the same samples in its new experiment."""
    copies: list[dict[str, Any]] = []
    for link in links:
        old = link.sample
        sample = next((item for item in run.experiment.samples if item is old or (
            source_name(item) == source_name(old) and (
                sample_given(item) == sample_given(old) and sample_dataset(item) == sample_dataset(old)
            )
        )), None)
        if sample is None:
            sample = create_sample(session, run.experiment, source_name(old), sample_dataset(old))
            sample.description = old.description
            sample.metadata_json = {**old.metadata_json, **sample.metadata_json}
        copies.append({
            "sample": sample, "label": link.label, "role": link.role, "position": link.position, "metadata_json": link.metadata_json,
        })
    run.sample_links.clear()
    session.flush()
    run.sample_links.extend(RunSample(**copy) for copy in copies)
    run.sample = copies[0]["sample"] if copies else None
    session.flush()
