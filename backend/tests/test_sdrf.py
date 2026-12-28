from __future__ import annotations

import io
import subprocess
import zipfile
from types import SimpleNamespace
from unittest.mock import ANY, patch

import pytest
from httpx import AsyncClient

from spectarr.sdrf import official_validation, structural_validation


pytestmark = pytest.mark.anyio


async def test_sdrf_hierarchy_fixture(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    assert hierarchy["run_id"]


async def test_multiplexed_run_has_one_row_per_sample(client: AsyncClient) -> None:
    project = (await client.post(
        "/api/v1/projects",
        json={"name": "Labeled study", "metadata_json": {"keywords": ["proteomics"]}},
    )).json()
    experiment = (await client.post(
        "/api/v1/experiments",
        json={"project_id": project["id"], "name": "TMT experiment"},
    )).json()
    samples = []
    for name, replicate in [("control", "1"), ("treated", "2")]:
        samples.append((await client.post(
            "/api/v1/samples",
            json={
                "experiment_id": experiment["id"],
                "name": name,
                "metadata_json": {
                    "organism": "Homo sapiens",
                    "organism_part": "cell",
                    "disease": "normal",
                    "biological_replicate": replicate,
                },
            },
        )).json())
    run_response = await client.post(
        "/api/v1/runs",
        json={
            "experiment_id": experiment["id"],
            "name": "plex-01",
            "source_class": "vendor",
            "samples": [
                {"sample_id": samples[0]["id"], "label": "TMT126"},
                {"sample_id": samples[1]["id"], "label": "TMT127N"},
            ],
        },
    )
    assert run_response.status_code == 201, run_response.text
    run = run_response.json()
    assert [link["label"] for link in run["sample_links"]] == ["TMT126", "TMT127N"]

    upload = await client.post(
        f"/api/v1/runs/{run['id']}/artifacts/upload",
        files={"file": ("plex-01.raw", b"vendor bytes")},
        data={"role": "source"},
    )
    assert upload.status_code == 201, upload.text

    document = (await client.get(f"/api/v1/projects/{project['id']}/sdrf")).json()
    assert document["columns"].count("comment[sdrf template]") == 1
    assert len(document["rows"]) == 2
    label_column = document["columns"].index("comment[label]")
    assert [row["values"][label_column] for row in document["rows"]] == ["TMT126", "TMT127N"]
    assert all(row["run_id"] == run["id"] for row in document["rows"])

    exported = await client.get(f"/api/v1/projects/{project['id']}/sdrf/export")
    assert exported.status_code == 200
    assert exported.content.splitlines()[0].decode().split("\t") == document["columns"]


async def test_duplicate_legal_columns_import_validation_and_submission_package(
    client: AsyncClient,
) -> None:
    project = (await client.post("/api/v1/projects", json={"name": "Submission study"})).json()
    experiment = (await client.post(
        "/api/v1/experiments", json={"project_id": project["id"], "name": "Experiment"}
    )).json()
    sample = (await client.post(
        "/api/v1/samples", json={"experiment_id": experiment["id"], "name": "HeLa"}
    )).json()
    run = (await client.post(
        "/api/v1/runs",
        json={"experiment_id": experiment["id"], "sample_id": sample["id"], "name": "hela-01"},
    )).json()
    upload = await client.post(
        f"/api/v1/runs/{run['id']}/artifacts/upload",
        files={"file": ("fixture.mzML", b"minimal mzML")},
        data={"role": "source"},
    )
    assert upload.status_code == 201, upload.text
    artifact = upload.json()

    generated = (await client.get(f"/api/v1/projects/{project['id']}/sdrf")).json()
    columns = [*generated["columns"], "comment[sdrf template]", "comment[associated data file]"]
    values = [*generated["rows"][0]["values"], "human v1.1.0", "not applicable"]
    text = "\ufeff" + "\t".join(columns) + "\n" + "\t".join(values) + "\n"
    imported = await client.post(
        f"/api/v1/projects/{project['id']}/sdrf/import",
        files={"file": ("study.sdrf.tsv", text.encode(), "text/tab-separated-values")},
    )
    assert imported.status_code == 200, imported.text
    document = imported.json()
    assert document["columns"].count("comment[sdrf template]") == 2
    assert document["rows"][0]["artifact_id"] == artifact["id"]

    saved = await client.put(
        f"/api/v1/projects/{project['id']}/sdrf",
        json={
            "columns": document["columns"],
            "rows": [{"values": document["rows"][0]["values"], "run_id": run["id"], "sample_id": sample["id"]}],
        },
    )
    assert saved.status_code == 200, saved.text
    assert (saved.json()["columns"], saved.json()["rows"]) == (document["columns"], document["rows"])
    assert saved.json()["templates"] == ["ms-proteomics v1.1.0", "human v1.1.0"]

    validation = await client.post(
        f"/api/v1/projects/{project['id']}/sdrf/validate",
        json={"ontology": False},
    )
    assert validation.status_code == 200, validation.text
    assert validation.json()["valid"] is True
    project_manifest = (await client.get(
        f"/api/v1/projects/{project['id']}/manifest"
    )).json()
    assert project_manifest["sdrf"] == {"filename": "samples.sdrf.tsv", "sha256": ANY}
    checked = (await client.get(f"/api/v1/projects/{project['id']}/sdrf")).json()
    assert checked["status"] == "valid"

    preview = (await client.get(
        f"/api/v1/projects/{project['id']}/submission/preview"
    )).json()
    assert preview["ready"] is True
    assert preview["mapped_rows"] == 1

    package = await client.get(f"/api/v1/projects/{project['id']}/submission/export")
    assert package.status_code == 200, package.text
    with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
        assert "submission-study.sdrf.tsv" in archive.namelist()
        assert "files/hela-01__HeLa__" in "\n".join(archive.namelist())
        assert "checksums.sha256" in archive.namelist()
        assert "spectarr-submission.json" in archive.namelist()


def test_missing_required_columns_are_reported() -> None:
    messages = structural_validation(["source name", "assay name"], [["HeLa", "run"]])["messages"]
    assert any(message["code"] == "missing_column" for message in messages)


async def test_official_validator_reports_each_error_separately() -> None:
    document = SimpleNamespace(
        columns=["source name"],
        rows=[SimpleNamespace(values=["sample-1"])],
        templates=["ms-proteomics v1.1.0"],
    )
    completed = subprocess.CompletedProcess(
        args=[],
        returncode=1,
        stdout="ERROR: Missing organism\nERROR: Missing instrument\nThere were validation errors.\n",
        stderr="",
    )
    with patch("spectarr.sdrf.shutil.which", return_value="/usr/bin/parse_sdrf"), patch(
        "spectarr.sdrf.subprocess.run", return_value=completed
    ):
        result = official_validation(document, ontology=False)
    assert [item["message"] for item in result["messages"]] == ["Missing organism", "Missing instrument"]


async def test_same_sample_name_in_two_experiments_maps_to_each_runs_own_sample(client: AsyncClient) -> None:
    project = (await client.post("/api/v1/projects", json={"name": "Repeated samples"})).json()
    expected = {}
    for name in ("first", "second"):
        experiment = (await client.post(
            "/api/v1/experiments", json={"project_id": project["id"], "name": name}
        )).json()
        sample = (await client.post(
            "/api/v1/samples", json={"experiment_id": experiment["id"], "name": "HeLa"}
        )).json()
        run = (await client.post(
            "/api/v1/runs",
            json={"experiment_id": experiment["id"], "sample_id": sample["id"], "name": f"{name}-run"},
        )).json()
        upload = await client.post(
            f"/api/v1/runs/{run['id']}/artifacts/upload",
            files={"file": (f"{name}.mzML", name.encode())},
            data={"role": "source"},
        )
        assert upload.status_code == 201, upload.text
        expected[run["id"]] = sample["id"]

    path = f"/api/v1/projects/{project['id']}/sdrf"
    table = (await client.get(path)).json()
    assert {row["run_id"]: row["sample_id"] for row in table["rows"]} == expected
    # One study can span experiments, so its samples keep their name.
    assert [row["values"][0] for row in table["rows"]] == ["HeLa", "HeLa"]
    exported = await client.get(f"{path}/export")
    imported = await client.post(
        f"{path}/import",
        files={"file": ("study.sdrf.tsv", exported.content)},
    )
    assert imported.status_code == 200, imported.text
    assert {row["run_id"]: row["sample_id"] for row in imported.json()["rows"]} == expected


def test_modification_parameters_may_repeat() -> None:
    column = "comment[modification parameters]"
    messages = structural_validation([column, column], [["NT=Oxidation", "NT=Carbamidomethyl"]])["messages"]
    assert not [item for item in messages if item["code"] == "duplicate_column"]


async def test_oversized_sdrf_cell_is_rejected(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    response = await client.post(
        f"/api/v1/projects/{hierarchy['project_id']}/sdrf/import",
        files={"file": ("huge.sdrf.tsv", b"source name\n" + b"x" * 131073)},
    )
    assert response.status_code == 422, response.text


async def test_sdrf_export_supports_non_latin_filenames(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    path = f"/api/v1/projects/{hierarchy['project_id']}"
    assert (await client.patch(path, json={"name": "研究"})).status_code == 200
    upload = await client.post(
        f"/api/v1/runs/{hierarchy['run_id']}/artifacts/upload",
        files={"file": ("sample.mzML", b"mzML")},
        data={"role": "source"},
    )
    assert upload.status_code == 201, upload.text
    imported = await client.post(
        f"{path}/sdrf/import", files={"file": ("研究.sdrf.tsv", b"source name\nHeLa\n")}
    )
    assert imported.status_code == 200, imported.text
    exported = await client.get(f"{path}/sdrf/export")
    assert exported.status_code == 200
    assert exported.headers["content-disposition"] == (
        "attachment; filename*=UTF-8''%E7%A0%94%E7%A9%B6.sdrf.tsv"
    )


class Study:
    """A project with helpers for runs and SDRF files."""

    def __init__(self, client: AsyncClient, project_id: str) -> None:
        self.client, self.project_id, self.path = client, project_id, f"/api/v1/projects/{project_id}/sdrf"

    @classmethod
    async def create(cls, client: AsyncClient, name: str) -> Study:
        return cls(client, (await client.post("/api/v1/projects", json={"name": name})).json()["id"])

    async def experiment(self, name: str) -> str:
        response = await self.client.post("/api/v1/experiments", json={"project_id": self.project_id, "name": name})
        return response.json()["id"]

    async def run(self, experiment_id: str, filename: str, name: str | None = None) -> str:
        run = (await self.client.post("/api/v1/runs", json={
            "experiment_id": experiment_id, "name": name or filename.rsplit(".", 1)[0],
        })).json()
        upload = await self.client.post(
            f"/api/v1/runs/{run['id']}/artifacts/upload", files={"file": (filename, filename.encode())}, data={"role": "source"},
        )
        assert upload.status_code == 201, upload.text
        return run["id"]

    async def load(self, filename: str, columns: list[str], *rows: list[str], **data: str) -> dict:
        text = "\n".join("\t".join(row) for row in (columns, *rows)) + "\n"
        response = await self.client.post(f"{self.path}/import", files={"file": (filename, text.encode())}, data=data)
        assert response.status_code == 200, response.text
        return response.json()

    async def table(self, **query: str) -> dict:
        response = await self.client.get(self.path, params=query)
        assert response.status_code == 200, response.text
        return response.json()

    async def save(self, table: dict) -> dict:
        response = await self.client.put(self.path, json={"columns": table["columns"], "rows": [
            {key: row[key] for key in ("values", "run_id", "sample_id")} for row in table["rows"]
        ]})
        assert response.status_code == 200, response.text
        return response.json()


def cells(table: dict) -> dict[str, dict[str, str]]:
    return {row["run_id"]: dict(zip(table["columns"], row["values"], strict=True)) for row in table["rows"]}


ORGANISM = "characteristics[organism]"
FILE = "comment[data file]"


async def test_two_datasets_in_one_experiment_stay_apart(client: AsyncClient) -> None:
    study = await Study.create(client, "Mixed")
    experiment = await study.experiment("Two datasets")
    first, second = await study.run(experiment, "a.raw"), await study.run(experiment, "b.raw")
    columns = ["source name", ORGANISM, "assay name", FILE]
    await study.load("PXD000001.sdrf.tsv", [*columns, "factor value[drug]"], ["Sample 1", "homo sapiens", "run 1", "a.raw", "none"])
    table = await study.load("PXD000002.sdrf.tsv", columns, ["Sample 1", "mus musculus", "run 1", "folder/B.raw.gz"], ["Sample 2", "mus musculus", "run 2", "c.raw"])
    assert (table["imported_rows"], table["matched_rows"]) == (2, 1)
    found = cells(table)
    # The first dataset is untouched by the second, although sample and assay names repeat.
    assert (found[first]["source name"], found[first][ORGANISM]) == ("Sample 1 (PXD000001)", "homo sapiens")
    assert (found[second]["source name"], found[second][ORGANISM]) == ("Sample 1 (PXD000002)", "mus musculus")
    assert (found[first]["assay name"], found[second]["assay name"]) == ("a", "b")
    assert (found[first]["factor value[drug]"], found[second]["factor value[drug]"]) == ("none", "not available")
    assert [(item["filename"], item["row_count"], item["matched_rows"]) for item in table["imports"]] == [
        ("PXD000001.sdrf.tsv", 1, 1), ("PXD000002.sdrf.tsv", 2, 1),
    ]
    # A file for one of the runs has the names of its own dataset.
    export = await client.post("/api/v1/runs/sdrf", json={"run_ids": [second]})
    assert export.status_code == 200, export.text
    line = dict(zip(*(item.split("\t") for item in export.text.splitlines()), strict=True))
    assert (line["source name"], line["assay name"]) == ("Sample 1", "run 1")
    # The file for the whole project can be imported again without changing anything.
    exported = (await client.get(f"{study.path}/export")).text.splitlines()
    again = await study.load("all.sdrf.tsv", *(item.split("\t") for item in exported))
    assert cells(again) == found


async def test_rows_wait_for_files_that_arrive_later(client: AsyncClient) -> None:
    study = await Study.create(client, "Early table")
    experiment, other = await study.experiment("One"), await study.experiment("Two")
    table = await study.load("early.sdrf.tsv", ["source name", ORGANISM, FILE], ["liver", "homo sapiens", "late.raw"], experiment_id=experiment)
    assert (table["rows"], table["matched_rows"]) == ([], 0)
    outside = await study.run(other, "late.raw", "outside")
    inside = await study.run(experiment, "late.raw", "inside")
    found = cells(await study.table())
    assert (found[inside]["source name"], found[inside][ORGANISM]) == ("liver", "homo sapiens")
    assert found[outside][ORGANISM] == "not available"
    assert list(cells(await study.table(experiment_id=other))) == [outside]
    # What an import matched does not depend on the experiment in view.
    await study.load("whole.sdrf.tsv", ["source name", FILE, "assay name"], ["liver", "late.raw", "inside"])
    assert [item["matched_rows"] for item in (await study.table(experiment_id=other))["imports"]] == [1]
    imports = (await study.table())["imports"]
    assert (await client.delete(f"{study.path}/imports/{imports[0]['id']}")).status_code == 204
    assert cells(await study.table()) == found


async def test_moving_a_run_keeps_its_values(client: AsyncClient) -> None:
    study, target = await Study.create(client, "From"), await Study.create(client, "To")
    old, new = await study.experiment("Old"), await target.experiment("New")
    run_id = await study.run(old, "move.raw")
    await study.load("PXD000003.sdrf.tsv", ["source name", ORGANISM, "comment[label]", FILE, "factor value[time]"],
                     ["S1", "homo sapiens", "TMT126", "move.raw", "1 h"], ["S2", "homo sapiens", "TMT127N", "move.raw", "2 h"])
    before = (await study.table())["rows"]
    moved = await client.post("/api/v1/runs/bulk-assignment", json={"run_ids": [run_id], "experiment_id": new})
    assert moved.status_code == 200, moved.text
    assert (await study.table())["rows"] == []
    assert [row["values"] for row in (await target.table())["rows"]] == [row["values"] for row in before]


async def test_edits_are_stored_in_runs_and_samples(client: AsyncClient) -> None:
    study = await Study.create(client, "Edits")
    experiment = await study.experiment("One")
    first, second, plain = [await study.run(experiment, f"{name}.raw") for name in ("a", "b", "c")]
    await study.load("s.sdrf.tsv", ["source name", ORGANISM, FILE], ["pool", "homo sapiens", "a.raw"], ["pool", "homo sapiens", "b.raw"])
    table = await study.table()
    organism, name = table["columns"].index(ORGANISM), table["columns"].index("source name")
    rows = {row["run_id"]: row["values"] for row in table["rows"]}
    # One changed row is enough for a sample that several runs share.
    rows[first][organism] = "mus musculus"
    rows[first][name] = rows[second][name] = "renamed pool"
    # A run without a sample gets one when a sample value is given.
    rows[plain][organism] = "danio rerio"
    for row in table["rows"]:
        row["values"].append("not available" if row["run_id"] != plain else "x")
    table["columns"].append("factor value[dose]")
    saved = await study.save(table)
    found = cells(saved)
    assert [found[run][ORGANISM] for run in (first, second, plain)] == ["mus musculus", "mus musculus", "danio rerio"]
    assert found[first]["source name"] == found[second]["source name"] == "renamed pool"
    assert found[plain]["source name"] == "c"
    assert [found[run]["factor value[dose]"] for run in (first, plain)] == ["not available", "x"]
    samples = {row["run_id"]: row["sample_id"] for row in saved["rows"]}
    assert samples[first] == samples[second] == table["rows"][0]["sample_id"]
    assert [run["id"] for run in (await client.get("/api/v1/runs", params={"query": "danio"})).json()] == [plain]
    # Saving what is shown changes nothing, and a removed column is gone.
    assert (await study.save(saved))["content_sha256"] == saved["content_sha256"]
    position = saved["columns"].index("factor value[dose]")
    for row in saved["rows"]:
        row["values"].pop(position)
    saved["columns"].pop(position)
    assert "factor value[dose]" not in (await study.save(saved))["columns"]


async def test_table_file_follows_every_change(client: AsyncClient) -> None:
    from spectarr.config import get_settings

    study = await Study.create(client, "On disk")
    experiment = await study.experiment("One")
    await study.run(experiment, "a.raw")
    path = next(get_settings().storage_root.rglob("on-disk__*/samples.sdrf.tsv"))
    # A download has the names that "spectarr get" gives the files. The copy in the library has the names used there.
    assert "\ta.raw\t" in (await client.get(f"{study.path}/export")).text
    lines = [line.split("\t") for line in path.read_text().splitlines()]
    name = lines[1][lines[0].index(FILE)]
    assert name.startswith("a__") and next(path.parent.rglob(name)).is_file()
    await study.load("s.sdrf.tsv", ["source name", ORGANISM, FILE], ["liver", "homo sapiens", "a.raw"])
    assert "homo sapiens" in path.read_text()


async def test_unknown_row_is_rejected_without_changes(client: AsyncClient) -> None:
    study = await Study.create(client, "Unknown row")
    await study.run(await study.experiment("One"), "a.raw")
    table = await study.table()
    values = [*table["rows"][0]["values"]]
    values[table["columns"].index(FILE)] = values[table["columns"].index("assay name")] = "elsewhere"
    response = await client.put(study.path, json={"columns": table["columns"], "rows": [{"values": values}]})
    assert response.status_code == 422
    assert response.json()["detail"] == "Row 1 does not belong to a run"


AGE = "characteristics[age]"
LABEL = "comment[label]"


def by_sample(table: dict) -> dict[str, dict[str, str]]:
    return {row["values"][0]: dict(zip(table["columns"], row["values"], strict=True)) for row in table["rows"]}


def change(table: dict, row: int, column: str, value: str) -> None:
    if column not in table["columns"]:
        table["columns"].append(column)
        for item in table["rows"]:
            item["values"].append("not available")
    table["rows"][row]["values"][table["columns"].index(column)] = value


async def make_sample(client: AsyncClient, experiment_id: str, run_name: str, filename: str, name: str, **metadata: str) -> tuple[str, str]:
    sample = (await client.post("/api/v1/samples", json={"experiment_id": experiment_id, "name": name, "metadata_json": metadata})).json()
    run = (await client.post("/api/v1/runs", json={"experiment_id": experiment_id, "sample_id": sample["id"], "name": run_name})).json()
    upload = await client.post(
        f"/api/v1/runs/{run['id']}/artifacts/upload", files={"file": (filename, filename.encode())}, data={"role": "source"},
    )
    assert upload.status_code == 201, upload.text
    return run["id"], sample["id"]


async def test_moved_run_gets_its_own_sample(client: AsyncClient) -> None:
    study, target = await Study.create(client, "Shared from"), await Study.create(client, "Shared to")
    old, new = await study.experiment("Old"), await target.experiment("New")
    moved, stays = await study.run(old, "a.raw"), await study.run(old, "b.raw")
    await study.load("one.sdrf.tsv", ["source name", ORGANISM, FILE], ["S1", "homo sapiens", "a.raw"], ["S1", "homo sapiens", "b.raw"])
    # The new experiment has another sample with the same name.
    mouse, _ = await make_sample(client, new, "m", "m.raw", "S1", organism="mus musculus")
    response = await client.patch(f"/api/v1/runs/{moved}/assignment", json={"experiment_id": new})
    assert response.status_code == 200, response.text
    found = cells(await target.table())
    assert (found[moved][ORGANISM], found[mouse][ORGANISM]) == ("homo sapiens", "mus musculus")
    table = await target.table()
    row = next(index for index, item in enumerate(table["rows"]) if item["run_id"] == moved)
    change(table, row, ORGANISM, "danio rerio")
    assert cells(await target.save(table))[moved][ORGANISM] == "danio rerio"
    assert cells(await study.table())[stays][ORGANISM] == "homo sapiens"
    assert (await client.get(f"/api/v1/samples/{response.json()['sample_id']}")).json()["experiment_id"] == new


async def test_import_leaves_samples_of_other_runs_alone(client: AsyncClient) -> None:
    study = await Study.create(client, "Manual sample")
    experiment = await study.experiment("One")
    first, _ = await make_sample(client, experiment, "a", "a.raw", "Sample 1", organism="mus musculus")
    second = await study.run(experiment, "b.raw")
    found = cells(await study.load("PXD000002.sdrf.tsv", ["source name", ORGANISM, FILE], ["Sample 1", "homo sapiens", "b.raw"]))
    assert (found[first][ORGANISM], found[second][ORGANISM]) == ("mus musculus", "homo sapiens")


async def test_row_that_points_to_another_sample_does_not_change_it(client: AsyncClient) -> None:
    study = await Study.create(client, "Repoint")
    experiment = await study.experiment("One")
    human, wrong = await study.run(experiment, "a.raw"), await study.run(experiment, "b.raw")
    await study.load("s.sdrf.tsv", ["source name", ORGANISM, FILE], ["S1", "homo sapiens", "a.raw"], ["S2", "mus musculus", "b.raw"])
    table = await study.table()
    change(table, 1, "source name", "S1")
    found = cells(await study.save(table))
    assert [(found[run]["source name"], found[run][ORGANISM]) for run in (human, wrong)] == [("S1", "homo sapiens")] * 2
    # The same for a sample added to a run, whose row starts without values.
    table = await study.table()
    change(table, 0, LABEL, "TMT126")
    added = [*table["rows"][0]["values"]]
    for column, value in (("source name", "S1"), (LABEL, "TMT127N"), (ORGANISM, "not available")):
        added[table["columns"].index(column)] = value
    table["rows"].insert(1, {"values": added, "run_id": table["rows"][0]["run_id"], "sample_id": None})
    saved = await study.save(table)
    assert [row["values"][saved["columns"].index(ORGANISM)] for row in saved["rows"]] == ["homo sapiens"] * 3


async def test_value_in_one_row_of_a_shared_sample_is_kept(client: AsyncClient) -> None:
    study = await Study.create(client, "Shared value")
    experiment = await study.experiment("One")
    for name in ("a.raw", "b.raw"):
        await study.run(experiment, name)
    await study.load("s.sdrf.tsv", ["source name", FILE], ["S1", "a.raw"], ["S1", "b.raw"])
    for row, value in ((0, "40Y"), (1, "41Y")):
        table = await study.table()
        change(table, row, AGE, value)
        assert {item[AGE] for item in cells(await study.save(table)).values()} == {value}


async def test_waiting_rows_replace_the_placeholder_of_an_upload(client: AsyncClient) -> None:
    study = await Study.create(client, "Web upload")
    experiment = await study.experiment("One")
    columns = ["source name", ORGANISM, FILE, "assay name", "comment[technical replicate]"]
    await study.load("s.sdrf.tsv", columns, ["liver", "homo sapiens", "late.raw", "run 1", "1"], ["kidney", "homo sapiens", "own.raw", "run 2", "1"])
    late, placeholder = await make_sample(client, experiment, "late", "late.raw", "late")
    own, _ = await make_sample(client, experiment, "own", "own.raw", "my sample", organism="mus musculus")
    other = await study.run(experiment, "other.raw", "run 1")
    found = cells(await study.table())
    assert (found[late]["source name"], found[late][ORGANISM]) == ("liver", "homo sapiens")
    assert (await client.get(f"/api/v1/samples/{placeholder}")).status_code == 404
    # A sample that a person described wins over a waiting row, and no unused sample is made.
    assert (found[own]["source name"], found[own][ORGANISM]) == ("my sample", "mus musculus")
    names = {item["name"] for item in (await client.get("/api/v1/samples", params={"experiment_id": experiment})).json()}
    assert names == {"liver", "my sample"}
    # A run that only shares the assay name is another run.
    assert found[other][ORGANISM] == "not available"


async def test_imports_keep_channels_and_values_that_they_do_not_describe(client: AsyncClient) -> None:
    study = await Study.create(client, "Channels")
    await study.run(await study.experiment("One"), "plex.raw")
    factor, batch = "factor value[drug]", "comment[batch]"
    await study.load(
        "PXD000004.sdrf.tsv", ["source name", LABEL, FILE, "assay name", "material type", batch, factor],
        ["S1", "TMT126", "plex.raw", "plex_126", "cell", "b1", "none"], ["S2", "TMT127N", "plex.raw", "plex_127", "tissue", "b2", "high"],
    )
    before = by_sample(await study.table())
    assert [before[name]["assay name"] for name in ("S1", "S2")] == ["plex_126", "plex_127"]
    assert [before[name]["material type"] for name in ("S1", "S2")] == ["cell", "tissue"]
    # One more channel, a file without labels, and a file with empty cells.
    await study.load("PXD000004_more.sdrf.tsv", ["source name", LABEL, FILE, factor], ["S3", "TMT128N", "plex.raw", "low"])
    await study.load("PXD000004_plain.sdrf.tsv", ["source name", ORGANISM, FILE], ["S1", "homo sapiens", "plex.raw"])
    after = by_sample(await study.load("PXD000004_empty.sdrf.tsv", ["source name", LABEL, FILE, batch], ["S2", "TMT127N", "plex.raw", ""]))
    assert [(name, after[name][LABEL], after[name][factor]) for name in ("S1", "S2", "S3")] == [
        ("S1", "TMT126", "none"), ("S2", "TMT127N", "high"), ("S3", "TMT128N", "low"),
    ]
    assert [after[name][batch] for name in ("S1", "S2")] == ["b1", "b2"]
    assert after["S1"][ORGANISM] == "homo sapiens"


async def test_files_with_the_same_name_are_two_datasets_or_two_versions(client: AsyncClient) -> None:
    study = await Study.create(client, "Same file name")
    experiment = await study.experiment("One")
    columns = ["source name", ORGANISM, FILE]
    await study.load("sdrf.tsv", columns, ["Sample 1", "homo sapiens", "a.raw"])
    table = await study.load("sdrf.tsv", columns, ["Sample 1", "mus musculus", "b.raw"])
    assert len(table["imports"]) == 2
    first, second = await study.run(experiment, "a.raw"), await study.run(experiment, "b.raw")
    found = cells(await study.table())
    assert (found[first][ORGANISM], found[second][ORGANISM]) == ("homo sapiens", "mus musculus")
    table = await study.load("sdrf.tsv", columns, ["Sample 1", "rattus norvegicus", "b.raw"])
    assert len(table["imports"]) == 2
    assert [cells(table)[run][ORGANISM] for run in (first, second)] == ["homo sapiens", "rattus norvegicus"]


async def test_cleared_cells_show_the_value_of_the_file_again(client: AsyncClient) -> None:
    study = await Study.create(client, "Clear")
    experiment = await study.experiment("One")
    run_id, _ = await make_sample(client, experiment, "a", "a.raw", "S1", cleavage_agent="Trypsin")
    artifact = (await client.get(f"/api/v1/runs/{run_id}")).json()["artifacts"][0]["id"]
    values = {"instrument": "Orbitrap Astral", "method": "DDA", "acquired_at": "2026-05-04T23:10:00"}
    assert (await client.put(f"/api/v1/artifacts/{artifact}/acquisition", json=values)).status_code == 200
    date, enzyme = "comment[acquisition date]", "comment[cleavage agent details]"
    table = await study.table()
    change(table, 0, date, "2020-01-01")
    change(table, 0, "comment[instrument]", "Other")
    table = await study.save(table)
    assert cells(table)[run_id][date] == "2020-01-01T00:00:00" or cells(table)[run_id][date] == "2020-01-01"
    for column in (date, "comment[instrument]", enzyme):
        change(table, 0, column, "")
    found = cells(await study.save(table))[run_id]
    assert (found[date], found["comment[instrument]"], found[enzyme]) == ("2026-05-04T23:10:00", "Orbitrap Astral", "not available")


async def test_saving_an_empty_column_creates_no_samples(client: AsyncClient) -> None:
    study = await Study.create(client, "Empty column")
    experiment = await study.experiment("One")
    await study.run(experiment, "a.raw")
    table = await study.table()
    change(table, 0, AGE, "not available")
    await study.save(table)
    assert (await client.get("/api/v1/samples", params={"experiment_id": experiment})).json() == []


async def test_repeated_row_is_rejected_and_a_sample_can_be_unassigned(client: AsyncClient) -> None:
    study = await Study.create(client, "Repeat")
    experiment = await study.experiment("One")
    run_id, _ = await make_sample(client, experiment, "a", "a.raw", "S1")
    table = await study.table()
    row = {"values": table["rows"][0]["values"], "run_id": run_id}
    response = await client.put(study.path, json={"columns": table["columns"], "rows": [row, row]})
    assert (response.status_code, response.json()["detail"]) == (422, "Row 2 repeats a sample and label of the same run")
    response = await client.patch(f"/api/v1/runs/{run_id}/assignment", json={"experiment_id": experiment, "sample_id": None})
    assert response.json()["sample_links"] == []


async def test_waiting_row_does_not_use_a_different_sample_with_the_same_name(client: AsyncClient) -> None:
    study = await Study.create(client, "Waiting name")
    experiment = await study.experiment("One")
    mouse, _ = await make_sample(client, experiment, "a", "a.raw", "Sample 1", organism="mus musculus")
    await study.load("s.sdrf.tsv", ["source name", ORGANISM, FILE], ["Sample 1", "homo sapiens", "b.raw"])
    human = await study.run(experiment, "b.raw")
    found = cells(await study.table())
    assert (found[mouse][ORGANISM], found[human][ORGANISM]) == ("mus musculus", "homo sapiens")


async def test_moved_upload_gets_the_rows_that_wait_in_its_new_project(client: AsyncClient) -> None:
    wrong, right = await Study.create(client, "Wrong project"), await Study.create(client, "Right project")
    target = await right.experiment("One")
    await right.load("s.sdrf.tsv", ["source name", ORGANISM, FILE], ["liver", "homo sapiens", "a.raw"])
    run_id, _ = await make_sample(client, await wrong.experiment("One"), "a", "a.raw", "a")
    assert (await client.patch(f"/api/v1/runs/{run_id}/assignment", json={"experiment_id": target})).status_code == 200
    found = cells(await right.table())[run_id]
    assert (found["source name"], found[ORGANISM]) == ("liver", "homo sapiens")


async def test_edited_sample_keeps_its_values_when_it_moves_next_to_its_dataset(client: AsyncClient) -> None:
    study = await Study.create(client, "Same dataset")
    first, second = await study.experiment("One"), await study.experiment("Two")
    moved, stays = await study.run(first, "a.raw"), await study.run(second, "b.raw")
    await study.load("PXD000001.sdrf.tsv", ["source name", ORGANISM, FILE], ["S1", "homo sapiens", "a.raw"], ["S1", "homo sapiens", "b.raw"])
    table = await study.table(experiment_id=first)
    change(table, 0, ORGANISM, "mus musculus")
    await study.save(table)
    assert (await client.patch(f"/api/v1/runs/{moved}/assignment", json={"experiment_id": second})).status_code == 200
    found = cells(await study.table())
    assert (found[moved][ORGANISM], found[stays][ORGANISM]) == ("mus musculus", "homo sapiens")


async def test_typed_values_reach_a_shared_sample_or_are_refused(client: AsyncClient) -> None:
    study = await Study.create(client, "Typed")
    experiment = await study.experiment("One")
    for name in ("a.raw", "b.raw", "c.raw"):
        await study.run(experiment, name)
    table = await study.table()
    change(table, 0, "source name", "S1")
    change(table, 1, "source name", "S1")
    change(table, 1, ORGANISM, "homo sapiens")
    table = await study.save(table)
    assert [cells(table)[row["run_id"]][ORGANISM] for row in table["rows"]] == ["homo sapiens", "homo sapiens", "not available"]
    change(table, 2, "source name", "S1")
    change(table, 2, ORGANISM, "mus musculus")
    response = await client.put(study.path, json={"columns": table["columns"], "rows": [
        {key: row[key] for key in ("values", "run_id", "sample_id")} for row in table["rows"]
    ]})
    assert (response.status_code, response.json()["detail"]) == (422, 'Sample "S1" already has characteristics[organism] "homo sapiens"')


async def test_one_sample_can_be_in_two_channels(client: AsyncClient) -> None:
    study = await Study.create(client, "Bridge")
    await study.run(await study.experiment("One"), "plex.raw")
    columns = ["source name", LABEL, FILE, "factor value[dose]"]
    await study.load("s.sdrf.tsv", columns, ["Pool", "TMT126", "plex.raw", "low"])
    table = await study.load("t.sdrf.tsv", columns, ["Pool", "TMT131", "plex.raw", "high"])
    place = table["columns"].index
    assert [(row["values"][place(LABEL)], row["values"][place("factor value[dose]")]) for row in table["rows"]] == [("TMT126", "low"), ("TMT131", "high")]
    table = await study.load("u.sdrf.tsv", ["source name", ORGANISM, FILE], ["Pool", "homo sapiens", "plex.raw"])
    assert [row["values"][table["columns"].index(ORGANISM)] for row in table["rows"]] == ["homo sapiens"] * 2


async def test_row_for_a_missing_file_does_not_use_a_run_with_the_same_assay_name(client: AsyncClient) -> None:
    study = await Study.create(client, "Assay names")
    run_id = await study.run(await study.experiment("One"), "a.raw", "run 1")
    table = await study.load("s.sdrf.tsv", ["source name", ORGANISM, FILE, "assay name"], ["S9", "homo sapiens", "missing.raw", "run 1"])
    assert (table["matched_rows"], cells(table)[run_id][ORGANISM]) == (0, "not available")


DOSE = "factor value[dose]"


async def test_added_sample_has_no_values_of_the_first(client: AsyncClient) -> None:
    study = await Study.create(client, "Added sample")
    experiment = await study.experiment("One")
    await study.run(experiment, "plex.raw")
    free = await study.run(experiment, "free.raw")
    pooled = "characteristics[pooled sample]"
    columns = ["source name", LABEL, FILE, DOSE, pooled]
    await study.load("s.sdrf.tsv", columns, ["S1", "TMT126", "plex.raw", "x", "pooled"], ["F1", "label free sample", "free.raw", "x", "pooled"])
    await study.load("t.sdrf.tsv", ["source name", LABEL, FILE], ["S2", "TMT127N", "plex.raw"], ["F2", "label free sample", "free.raw"])
    found = by_sample(await study.table())
    assert [(name, found[name][DOSE], found[name][pooled]) for name in ("S1", "S2", "F2")] == [
        ("S1", "x", "pooled"), ("S2", "not available", "not available"), ("F2", "not available", "not available"),
    ]
    # Nothing says which channel an unlabeled row for an unknown sample means.
    before = await study.table()
    after = await study.load("u.sdrf.tsv", ["source name", FILE, DOSE, "comment[batch]"], ["S9", "plex.raw", "z", "b9"])
    assert after["rows"] == before["rows"]
    assert free in cells(after)


async def test_sample_named_like_its_run_keeps_its_channel(client: AsyncClient) -> None:
    study = await Study.create(client, "Named like the run")
    experiment = await study.experiment("One")
    first, second = await study.run(experiment, "a.raw"), await study.run(experiment, "b.raw")
    await study.load("s.sdrf.tsv", ["source name", LABEL, FILE], ["a", "TMT126", "a.raw"], ["x", "TMT127N", "a.raw"])
    table = await study.table()
    change(table, 2, LABEL, "TMT126")
    added = [*table["rows"][2]["values"]]
    added[table["columns"].index("source name")], added[table["columns"].index(LABEL)] = "y", "TMT127N"
    table["rows"].append({"values": added, "run_id": second, "sample_id": None})
    table = await study.save(table)
    label = table["columns"].index(LABEL)
    assert [(row["run_id"], row["values"][0], row["values"][label]) for row in table["rows"]] == [
        (first, "a", "TMT126"), (first, "x", "TMT127N"), (second, "b", "TMT126"), (second, "y", "TMT127N"),
    ]
    # An added row that repeats a channel is refused instead of dropped.
    added[0], added[label] = "y", ""
    rows = [*table["rows"], {"values": added, "run_id": second, "sample_id": None}]
    response = await client.put(study.path, json={"columns": table["columns"], "rows": [
        {key: row[key] for key in ("values", "run_id", "sample_id")} for row in rows
    ]})
    assert response.status_code == 422, response.text


async def test_enzyme_stays_when_the_sample_changes_and_an_assay_can_be_renamed(client: AsyncClient) -> None:
    study = await Study.create(client, "Enzyme")
    experiment = await study.experiment("One")
    enzyme = "comment[cleavage agent details]"
    run_id, _ = await make_sample(client, experiment, "a", "a.raw", "S1", cleavage_agent="Trypsin")
    found = cells(await study.load("s.sdrf.tsv", ["source name", FILE, enzyme, "assay name"], ["S2", "a.raw", "Trypsin", "r1"]))[run_id]
    assert (found["source name"], found[enzyme], found["assay name"]) == ("S2", "Trypsin", "r1")
    table = await study.table()
    change(table, 0, "assay name", "a")
    assert cells(await study.save(table))[run_id]["assay name"] == "a"
