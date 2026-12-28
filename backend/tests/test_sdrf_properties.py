"""Rules that every edit and import must keep, checked on random studies."""

import random

import pytest
from sqlalchemy import select

from spectarr.database import SessionLocal
from spectarr.models import Artifact, Experiment, Project, Run, RunSample, Sample
from spectarr.run_facts import refresh_run_facts
from spectarr.sdrf_table import build_table, group_cells, import_rows, is_blank, is_sample_column, link_given, load_runs, match_rows, run_given, sample_given, save_table

ORGANISMS = ["homo sapiens", "mus musculus", "not available", ""]
LABELS = ["TMT126", "TMT127N", "TMT128N", "TMT129N"]
EXTRA = {
    "comment[batch]": ["b1", "b2", "", "not available"],
    "comment[technical replicate]": ["1", "2", ""],
    "assay name": ["run 1", "run 2", "x"],
    "material type": ["cell", "tissue"],
    "factor value[dose]": ["low", "high", ""],
    "characteristics[age]": ["40Y", "", "not available"],
}


@pytest.fixture
def study(client):
    """Make a project with label-free, labeled and undescribed runs in two experiments."""
    with SessionLocal() as session:
        yield lambda seed: make_study(session, random.Random(seed), seed)
        session.rollback()


def make_study(session, pick, seed):
    project = Project(name=f"Random {seed}")
    experiments = [Experiment(project=project, name=name) for name in ("one", "two")]
    session.add(project)
    for index in range(4):
        run = Run(experiment=pick.choice(experiments), name=f"run-{index}", source_class="vendor", metadata_json=pick.choice([
            {}, {"sdrf": {"comment[batch]": "b1", "assay name": "126"}}, {"technical_replicate": "3"},
        ]))
        session.add(Artifact(
            run=run, role="source", state="ready", format="RAW", original_filename=f"f{index}.raw", storage_key=f"{seed}-{index}",
            byte_size=1, sha256="a" * 64, metadata_json=pick.choice([{}, {"acquisition": {"instrument": "Astral", "method": "DIA"}}]),
        ))
        session.flush()
        for label in pick.choice([[], ["label free sample"], LABELS[:2], LABELS[:3]]):
            name = pick.choice(["S1", "S2", "S3"])
            sample = session.scalar(select(Sample).where(Sample.experiment_id == run.experiment.id, Sample.name == name))
            sample = sample or Sample(experiment=run.experiment, name=name, metadata_json=pick.choice([{}, {"organism": "human", "cleavage_agent": "Trypsin"}]))
            run.sample_links.append(RunSample(sample=sample, label=label, position=len(run.sample_links), metadata_json=pick.choice([
                {}, {"comment[batch]": "b2"}, {"factor value[dose]": "low", "note": "kept"}, {"sdrf": {"assay name": label}},
            ])))
            session.flush()
        run.sample = run.sample_links[0].sample if run.sample_links else None
        refresh_run_facts(run)
    session.commit()
    return session, pick, project.id


def runs_of(session, project_id):
    session.commit()
    session.expire_all()
    return load_runs(session, select(Run).join(Run.experiment).where(Experiment.project_id == project_id))


def content(table):
    """Describe a table by run, sample and label, without depending on the order of its rows."""
    return {
        (row.run.id, row.cells["source name"][0], row.cells["comment[label]"][0]): {key: value for key, value in row.cells.items() if value != ["not available"]}
        for row in table.rows
    }


def given(runs):
    """List what was given for every sample in a run: values of the run, and values of the sample."""
    return {
        (run.id, link.label if link else None): (
            {key: value for key, value in {**run_given(run), **link_given(link)}.items() if not is_blank(value)},
            {key: value for key, value in sample_given(link.sample if link else None).items() if is_sample_column(key) and not is_blank(value)},
        )
        for run in runs for link in (run.sample_links or [None])
    }


def random_file(pick):
    columns = ["source name", "characteristics[organism]", "comment[data file]", *pick.sample(list(EXTRA), pick.randint(0, 4))]
    labeled = pick.random() < 0.7
    if labeled:
        columns.append("comment[label]")
    rows, used = [], set()
    for _ in range(pick.randint(1, 5)):
        name, file, label = pick.choice(["S1", "S2", "S3", "S4"]), f"f{pick.randint(0, 4)}.raw", pick.choice([*LABELS, "label free sample"])
        if (file, label if labeled else name) in used:
            continue
        used.add((file, label if labeled else name))
        row = [name, pick.choice(ORGANISMS), file, *[pick.choice(EXTRA[column]) for column in columns[3:] if column in EXTRA]]
        rows.append([*row, label] if labeled else row)
    return columns, rows


@pytest.mark.anyio
@pytest.mark.parametrize("seed", range(12))
async def test_saving_and_importing_what_is_shown_changes_nothing(study, seed):
    session, pick, project_id = study(seed)
    for step in range(4):
        runs = runs_of(session, project_id)
        before = build_table(runs)
        shown, notes = content(before), sorted(str(link.metadata_json.get("note")) for run in runs for link in run.sample_links)
        save_table(session, runs, before.columns, [(row.run.id, row.sample.id if row.sample else None, row.values) for row in before.rows])
        runs = runs_of(session, project_id)
        saved = build_table(runs)
        assert content(saved) == shown, f"save, step {step}"
        assert saved.encode() == before.encode()
        assert sorted(str(link.metadata_json.get("note")) for run in runs for link in run.sample_links) == notes
        import_rows(session, runs, before.columns, [row.values for row in before.rows], "export.sdrf.tsv")
        assert content(build_table(runs_of(session, project_id))) == shown, f"import, step {step}"
        import_rows(session, runs_of(session, project_id), *random_file(pick), f"PXD00000{step}.sdrf.tsv")


@pytest.mark.anyio
@pytest.mark.parametrize("seed", range(12))
@pytest.mark.parametrize("keep", [False, True])
async def test_import_changes_only_what_the_file_describes(study, seed, keep):
    session, pick, project_id = study(1000 + seed + 500 * keep)
    for step in range(4):
        runs = runs_of(session, project_id)
        before = given(runs)
        names = {run.id: run.artifacts[0].original_filename for run in runs}
        columns, rows = random_file(pick)
        import_rows(session, runs, columns, rows, f"PXD10000{step}.sdrf.tsv", keep=keep)
        after = given(runs_of(session, project_id))
        labeled = columns[-1] == "comment[label]"
        described = {(row[2], row[-1] if labeled else None) for row in rows}
        for (run_id, label), (about_run, about_sample) in before.items():
            mine = {item for name, item in described if name == names[run_id]}
            if not mine:
                assert after[(run_id, label)] == (about_run, about_sample), f"run without a row, step {step}"
            elif labeled and label and label not in mine and "label free sample" not in {label, *mine}:
                assert after[(run_id, label)][0] == about_run, f"channel without a row, step {step}"
            elif keep and label in after:
                assert after[(run_id, label)][0].items() >= about_run.items(), f"existing values, step {step}"
        if not labeled or keep:
            continue
        cells = [group_cells(columns, row) for row in rows]
        for row, target in zip(cells, match_rows(runs, cells), strict=True):
            if target is None:
                continue
            label = row["comment[label]"][0]
            mixed = {item for name, item in described if name == names[target.id]}
            assert (target.id, label) in after, f"row without a channel, step {step}"
            if len(mixed) == 1 and (target.id, label) not in before:
                own = {column: values for column, values in row.items() if column.startswith("factor value[") and not is_blank(values)}
                found = {column: values for column, values in after[(target.id, label)][0].items() if column.startswith("factor value[")}
                assert (target.id, None) in before or found == own, f"value of another sample, step {step}"
