from __future__ import annotations

import asyncio
import csv
import io
from datetime import timedelta

import httpx
import pytest
from httpx import AsyncClient

from spectarr import datasets
from spectarr.config import get_settings
from spectarr.database import SessionLocal
from spectarr.models import Dataset, Run, utcnow
from spectarr.storage import LocalArtifactStorage

pytestmark = pytest.mark.anyio

ORGANISM = "characteristics[organism]"
TISSUE = "characteristics[organism part]"
DISEASE = "characteristics[disease]"
FILE = "comment[data file]"
COMPLETE = {
    "source name": "S1", ORGANISM: "homo sapiens", TISSUE: "colon", "assay name": "run 1",
    "technology type": "proteomic profiling by mass spectrometry", "comment[label]": "AC=MS:1002038;NT=label free sample",
    "comment[instrument]": "NT=Orbitrap Fusion Lumos;AC=MS:1002732", "comment[cleavage agent details]": "Not applicable",
    "comment[proteomics data acquisition method]": "NT=Data-dependent acquisition;AC=PRIDE:0000627",
    "comment[fraction identifier]": "1", FILE: "a.raw", "factor value[organism part]": "colon", "comment[sdrf version]": "v1.1.0",
    "comment[sdrf template]": "NT=ms-proteomics;VV=v1.1.0",
}


def table(*rows: dict[str, str]) -> bytes:
    columns = list(dict.fromkeys(column for row in rows for column in row))
    return "\n".join("\t".join(row) for row in [columns, *([row.get(column, "") for column in columns] for row in rows)]).encode()


async def add_run(client: AsyncClient, experiment_id: str, filename: str, dataset: str = "PXD000001", **values: str) -> str:
    run = (await client.post("/api/v1/runs", json={"experiment_id": experiment_id, "name": filename.split(".")[0], "dataset": dataset, "values": values})).json()
    response = await client.post(f"/api/v1/runs/{run['id']}/artifacts/upload", files={"file": (filename, run["id"].encode())}, data={"role": "source"})
    assert response.status_code == 201, response.text
    return run["id"]


async def add_table(client: AsyncClient, content: bytes, dataset: str = "PXD000001", filename: str = "samples.sdrf.tsv") -> dict:
    response = await client.post(f"/api/v1/datasets/{dataset}/sdrf", files={"file": (filename, content)})
    assert response.status_code == 200, response.text
    return response.json()


async def about(client: AsyncClient, run_id: str) -> dict:
    return (await client.get(f"/api/v1/runs/{run_id}")).json()["about"]


async def export(client: AsyncClient, *run_ids: str) -> tuple[dict, list[dict[str, str]]]:
    response = await client.post("/api/v1/runs/sdrf", json={"run_ids": list(run_ids)})
    assert response.status_code == 200, response.text
    return response.json(), list(csv.DictReader(io.StringIO(response.json()["content"]), delimiter="\t"))


async def test_published_rows_describe_runs_wherever_they_are(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    other = (await client.post("/api/v1/experiments", json={"project_id": hierarchy["project_id"], "name": "Other"})).json()["id"]
    first = await add_run(client, hierarchy["experiment_id"], "a.raw")
    # A converted file has another ending. The table lists it with a folder and in an archive.
    second = await add_run(client, other, "B.d", tissue="liver")
    view = await add_table(client, table(COMPLETE, {**COMPLETE, "source name": "S2", FILE: r"C:\data\b.d.zip"}, {**COMPLETE, FILE: "missing.raw"}))
    assert (view["runs"], view["described_runs"], view["sdrf_files"][0]["matched_runs"]) == (2, 2, 2)
    assert (await about(client, first))["tissue"] == "colon"
    run = (await client.get(f"/api/v1/runs/{second}")).json()
    values = {item["column"]: item for item in run["values"]}
    assert (run["about"]["sample"], run["about"]["organism"], run["about"]["tissue"]) == ("S2", "homo sapiens", "liver")
    assert (values[TISSUE]["source"], values[TISSUE]["replaces"], values[ORGANISM]["source"]) == ("given", "colon", "published")
    assert FILE not in values

    # Moving a run changes nothing about it.
    moved = await client.patch(f"/api/v1/runs/{first}/assignment", json={"experiment_id": other})
    assert (moved.status_code, moved.json()["about"]["tissue"]) == (200, "colon")
    # A run that arrives later is described at once, and one that leaves the dataset no longer is.
    late = await add_run(client, other, "missing.mzML")
    assert (await about(client, late))["sample"] == "S1"
    assert (await client.patch("/api/v1/runs/values", json={"run_ids": [late], "dataset": ""})).status_code == 200
    assert await about(client, late) == {}
    assert [item["name"] for item in (await client.get("/api/v1/runs", params={"query": "s1 sapiens"})).json()] == ["a"]


async def test_datasets_with_equal_sample_names_stay_apart(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    human = await add_run(client, hierarchy["experiment_id"], "a.raw")
    mouse = await add_run(client, hierarchy["experiment_id"], "b.raw", "PXD000002")
    await add_table(client, table(COMPLETE))
    await add_table(client, table({**COMPLETE, ORGANISM: "mus musculus", FILE: "b.raw"}), "PXD000002")
    assert ((await about(client, human))["organism"], (await about(client, mouse))["organism"]) == ("homo sapiens", "mus musculus")
    result, rows = await export(client, human, mouse)
    assert [row["source name"] for row in rows] == ["PXD000001 S1", "PXD000002 S1"]
    assert len({row["assay name"] for row in rows}) == 2
    assert (result["valid"], result["missing"]) == (True, []), result["messages"]


async def test_channels_and_mixtures_keep_all_their_rows(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    run_id = await add_run(client, hierarchy["experiment_id"], "a.raw")
    await add_table(client, table(
        {**COMPLETE, "comment[label]": "TMT126", DISEASE: "normal"}, {**COMPLETE, "source name": "S2", "comment[label]": "TMT127N", DISEASE: "gout"},
    ))
    assert (await about(client, run_id))["disease"] == "normal, gout"
    _, rows = await export(client, run_id)
    assert [(row["source name"], row["comment[label]"], row[DISEASE]) for row in rows] == [("S1", "TMT126", "normal"), ("S2", "TMT127N", "gout")]
    # A value set on the run holds for each of its rows.
    await client.patch("/api/v1/runs/values", json={"run_ids": [run_id], "values": {"tissue": "liver"}})
    _, rows = await export(client, run_id)
    assert [row[TISSUE] for row in rows] == ["liver", "liver"]


async def test_the_file_that_describes_most_runs_is_used_until_you_choose(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    runs = [await add_run(client, hierarchy["experiment_id"], name) for name in ("a.raw", "b.raw")]
    short = await add_table(client, table({**COMPLETE, TISSUE: "short"}), filename="short.sdrf.tsv")
    await add_table(client, table({**COMPLETE, TISSUE: "long"}, {**COMPLETE, TISSUE: "long", FILE: "b.raw"}), filename="long.sdrf.tsv")

    async def tissues(choice: str) -> list[str | None]:
        response = await client.patch("/api/v1/datasets/PXD000001", json={"sdrf": choice})
        assert response.status_code == 200, response.text
        return [(await about(client, run)).get("tissue") for run in runs]

    assert await tissues("auto") == ["long", "long"]
    assert await tissues(short["sdrf_files"][0]["id"]) == ["short", None]
    assert await tissues("none") == [None, None]
    assert (await client.patch("/api/v1/datasets/PXD000001", json={"sdrf": "other"})).status_code == 422
    # Uploading the same name again replaces that file.
    view = await add_table(client, table({**COMPLETE, TISSUE: "new"}), filename="short.sdrf.tsv")
    assert (len(view["sdrf_files"]), (await about(client, runs[0]))["tissue"]) == (2, "new")
    assert [item["id"] for item in (await client.get("/api/v1/datasets")).json()] == ["PXD000001"]


@pytest.mark.parametrize(("listed", "stored", "matches"), [
    ("x.d.tar.gz", "x.d", True), ("x.d.7z", "x.d", True), ("X.D.RAR", "x.d", True), ("x.wiff.scan", "x.mzML", True), ("x.raw", "x.raw.mzML", True),
    ("plasma_0.5ug_a", "plasma_0.5ug_a.raw", True), ("plasma_0.5ug_a", "plasma_0.raw", False), ("plasma_0.5ug", "plasma_0.1ug.raw", False),
])
async def test_file_names_match_whatever_their_ending_is(client: AsyncClient, hierarchy: dict[str, str], listed: str, stored: str, matches: bool) -> None:
    await add_run(client, hierarchy["experiment_id"], stored)
    view = await add_table(client, table({**COMPLETE, FILE: listed}))
    assert view["described_runs"] == int(matches)


async def test_equal_file_names_of_different_samples_are_not_mixed(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    run_id = await add_run(client, hierarchy["experiment_id"], "01.raw")
    view = await add_table(client, table({**COMPLETE, FILE: "plate1/01.raw", TISSUE: "liver"}, {**COMPLETE, FILE: "plate2/01.raw", TISSUE: "brain"}))
    assert (view["described_runs"], await about(client, run_id)) == (0, {})


async def test_runs_with_equal_names_are_not_one_sample(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    other = (await client.post("/api/v1/experiments", json={"project_id": hierarchy["project_id"], "name": "Other"})).json()["id"]
    runs = [await add_run(client, folder, "01.raw", "", organism=organism) for folder, organism in ((hierarchy["experiment_id"], "homo sapiens"), (other, "mus musculus"))]
    _, rows = await export(client, *runs)
    assert len({row["source name"] for row in rows}) == 2


async def test_a_new_file_updates_the_manifests_of_other_runs(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    first = await add_run(client, hierarchy["experiment_id"], "a.raw")
    await add_table(client, table({**COMPLETE, TISSUE: "early"}), filename="z.tsv")
    await add_table(client, table({**COMPLETE, TISSUE: "late"}, {**COMPLETE, TISSUE: "late", FILE: "b.raw"}), filename="b.tsv")
    await client.patch("/api/v1/datasets/PXD000001", json={"sdrf": "auto"})
    assert (await about(client, first))["tissue"] == "early"
    await add_run(client, hierarchy["experiment_id"], "b.raw")
    assert (await about(client, first))["tissue"] == "late"
    manifests = [path.read_text() for path in storage().library.rglob("*.json") if first in path.read_text()]
    assert manifests
    assert not any("early" in text for text in manifests)


async def test_changes_at_the_same_time_keep_each_other(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    runs = [await add_run(client, hierarchy["experiment_id"], f"{index}.raw") for index in range(20)]
    for _ in range(5):
        answers = await asyncio.gather(*(
            client.patch("/api/v1/runs/values", json={"run_ids": runs, "values": {name: "set"}}) for name in ("tissue", "donor", "disease")
        ))
        assert [answer.status_code for answer in answers] == [200] * 3
        for run in runs:
            assert (await about(client, run)).keys() == {"tissue", "donor", "disease"}
        await client.patch("/api/v1/runs/values", json={"run_ids": runs, "values": {"tissue": "", "donor": "", "disease": ""}})


def test_one_bad_file_does_not_discard_the_others(monkeypatch) -> None:
    base = "ftp://ftp.pride.ebi.ac.uk/pride/data/archive/2026/01/PXD000001"
    listed = [f"{base}/a/samples.tsv", f"{base}/b/samples.tsv", "ftp://elsewhere.org/c.tsv", f"{base}/large.tsv"]
    monkeypatch.setattr(datasets.pride, "check_public_host", lambda host: None)
    monkeypatch.setattr(datasets.pride, "metadata", lambda http, path: listed if "sdrf" in path else {"title": "Study"})

    def content(http: httpx.Client, url: str) -> bytes:
        if "large" in url:
            raise ValueError("The SDRF file is larger than 20 MB")
        return table(COMPLETE)

    monkeypatch.setattr(datasets, "download", content)
    title, files, problems = datasets.fetch_from_pride("PXD000001")
    assert (title, [url.split("/")[-2] for url, _ in files]) == ("Study", ["a", "b"])
    assert [problem.split(":")[0] for problem in problems] == ["c.tsv", "large.tsv"]
    dataset = Dataset(id="PXD000001")
    for url, values in [*files, *files]:
        datasets.store_file(dataset, values, url)
    assert len(dataset.sdrf_files) == 2


@pytest.mark.parametrize("content", [b"", b"source name\n", b"source name\tassay name\nS1\tr1\n", b"\xff\xfe\x00", b"a\tcomment[data file]\nx\ty\tz\n"])
async def test_wrong_tables_are_refused(client: AsyncClient, hierarchy: dict[str, str], content: bytes) -> None:
    await add_run(client, hierarchy["experiment_id"], "a.raw")
    response = await client.post("/api/v1/datasets/PXD000001/sdrf", files={"file": ("x.tsv", content)})
    assert response.status_code == 422, response.text


async def test_export_says_what_is_missing(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    described = await add_run(client, hierarchy["experiment_id"], "a.raw")
    bare = await add_run(client, hierarchy["experiment_id"], "c.raw", "own-data", organism="Homo sapiens")
    await add_table(client, table({**COMPLETE, "comment[technical replicate]": "1"}))
    result, rows = await export(client, described)
    assert result["valid"], result
    assert (rows[0]["comment[sdrf version]"], rows[0]["comment[sdrf template]"]) == ("v2.0.0", "NT=ms-proteomics;VV=v2.0.0")
    assert (rows[0]["comment[label]"], rows[0]["comment[cleavage agent details]"]) == ("NT=label free sample;AC=MS:1002038", "not applicable")
    assert list(rows[0])[-1] == "factor value[organism part]"

    result, rows = await export(client, described, bare)
    assert not result["valid"]
    assert {item["name"]: item["rows"] for item in result["missing"]} == {
        "method": 1, "instrument": 1, "enzyme": 1, "label": 1, "fraction": 1, "technical replicate": 1,
    }
    # Each problem is listed once.
    assert [item for item in result["messages"] if item["severity"] == "error"] == []
    assert (rows[1]["source name"], rows[1][ORGANISM], rows[1][FILE]) == ("c", "Homo sapiens", "c.raw")


def test_dropped_connections_are_tried_again(monkeypatch) -> None:
    monkeypatch.setattr(datasets.time, "sleep", lambda seconds: None)
    answers = [httpx.ReadTimeout("slow"), httpx.ConnectError("dropped"), "content"]

    def request() -> str:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert datasets.patiently(request) == "content"
    answers = [httpx.ReadTimeout("slow")] * 3
    with pytest.raises(httpx.ReadTimeout):
        datasets.patiently(request)


def storage() -> LocalArtifactStorage:
    settings = get_settings()
    return LocalArtifactStorage(settings.storage_root, settings.library_root, settings.library_link_mode)


async def test_waiting_datasets_are_fetched_once(client: AsyncClient, hierarchy: dict[str, str], monkeypatch) -> None:
    run_id = await add_run(client, hierarchy["experiment_id"], "a.raw", "pxd000001")
    await add_run(client, hierarchy["experiment_id"], "b.raw", "JPST000001")
    asked = []

    def answer(dataset_id: str):
        asked.append(dataset_id)
        if len(asked) == 1:
            raise httpx.ConnectError("offline")
        return "A title", [("https://ftp.pride.ebi.ac.uk/x", datasets.read_file("x.sdrf.tsv", table(COMPLETE)))], []

    monkeypatch.setattr(datasets, "fetch_from_pride", answer)
    assert datasets.fetch_waiting(storage())
    assert not datasets.fetch_waiting(storage())
    view = (await client.get("/api/v1/datasets")).json()[1]
    assert (view["error"], view["described_runs"]) == ("PRIDE did not answer. Trying again soon", 0)
    with SessionLocal() as session:
        session.get(Dataset, "PXD000001").checked_at = utcnow() - timedelta(hours=2)
        session.commit()
    assert datasets.fetch_waiting(storage())
    assert not datasets.fetch_waiting(storage())
    view = (await client.get("/api/v1/datasets")).json()[1]
    assert (view["title"], view["error"], view["described_runs"], asked) == ("A title", None, 1, ["PXD000001"] * 2)
    assert (await about(client, run_id))["tissue"] == "colon"
    # Asking again replaces the same file.
    assert (await client.post("/api/v1/datasets/PXD000001/refresh")).status_code == 202
    assert datasets.fetch_waiting(storage())
    assert len((await client.get("/api/v1/datasets")).json()[1]["sdrf_files"]) == 1
    assert (await client.post("/api/v1/datasets/JPST000001/refresh")).status_code == 422
    with SessionLocal() as session:
        assert session.get(Run, run_id).published["file"] == "x.sdrf.tsv"
