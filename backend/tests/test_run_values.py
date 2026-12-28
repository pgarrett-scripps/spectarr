from __future__ import annotations

import pytest
from httpx import AsyncClient

from spectarr.run_values import measured_method, method_code, term_name

pytestmark = pytest.mark.anyio


def payload(windows: list[tuple[float, float]], spectra: int, truncated: bool = False) -> dict:
    return {
        "qc_summary": {
            "spectra_by_ms_level": {"1": 10, "2": spectra},
            "dia": {"windows_truncated": truncated, "windows": [{"lower_mz": low, "upper_mz": high} for low, high in windows]},
        }
    }


def test_isolation_windows_tell_the_method() -> None:
    tiled = [(400 + 25 * index, 425 + 25 * index) for index in range(24)]
    precursors = [(400 + 1.37 * index, 401.6 + 1.37 * index) for index in range(1000)]
    targets = [(431.2, 431.9), (522.4, 523.1), (610.0, 610.7), (702.9, 703.6), (811.0, 811.7)]
    assert measured_method(payload(tiled, 2400)) == "DIA"
    assert measured_method(payload(precursors, 40000, truncated=True)) == "DDA"
    assert measured_method(payload(precursors[:900], 1100)) == "DDA"
    # A few repeated narrow windows can be a targeted method, so nothing is claimed.
    assert measured_method(payload(targets, 5000)) is None
    assert measured_method(payload([], 5000)) is None


@pytest.mark.parametrize(("text", "code"), [
    ("NT=Data-independent acquisition;AC=PRIDE:0000450", "DIA"),
    ("NT=diaPASEF;AC=PRIDE:0000650", "DIA"),
    ("NT=SWATH MS;AC=PRIDE:0000447", "DIA"),
    ("Data-dependent acquisition", "DDA"),
    ("dda", "DDA"),
    ("Parallel reaction monitoring", "PRM"),
    ("multiple reaction monitoring", "SRM"),
    ("Full scan", "Full scan"),
])
def test_method_names(text: str, code: str) -> None:
    assert method_code(text) == code
    assert term_name("AC=MS:1003005;NT=timsTOF Pro") == "timsTOF Pro"


async def add_source(client: AsyncClient, run_id: str, name: str) -> str:
    response = await client.post(
        f"/api/v1/runs/{run_id}/artifacts/upload",
        files={"file": (name, name.encode())},
        data={"role": "source"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def get_run(client: AsyncClient, run_id: str) -> dict:
    run = (await client.get(f"/api/v1/runs/{run_id}")).json()
    run["values"] = {item["column"]: item for item in run["values"]}
    return run


async def set_values(client: AsyncClient, run_ids: list[str], **payload) -> None:
    response = await client.patch("/api/v1/runs/values", json={"run_ids": run_ids, **payload})
    assert response.status_code == 200, response.text


async def test_your_values_win_and_the_file_keeps_its_own(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    run_id = hierarchy["run_id"]
    artifact_id = await add_source(client, run_id, "hela-01.raw")
    assert [item["id"] for item in (await client.get("/api/v1/acquisition-queue")).json()] == [artifact_id]
    windows = [(400 + 25 * index, 425 + 25 * index) for index in range(24)]
    extracted = await client.post(f"/api/v1/artifacts/{artifact_id}/extraction-results", json={
        "schema_version": "1.0", "extractor": "rawbridge", "extractor_version": "1", "payload": payload(windows, 2400),
    })
    assert extracted.status_code == 201, extracted.text
    stored = await client.put(f"/api/v1/artifacts/{artifact_id}/acquisition", json={
        "instrument": "Orbitrap Astral", "serial_number": "OA10", "acquired_at": "2026-05-04T23:10:00.5-07:00",
    })
    assert stored.status_code == 200, stored.text
    assert (await client.get("/api/v1/acquisition-queue")).json() == []
    run = await get_run(client, run_id)
    # The date is the one the instrument showed, not its UTC equivalent.
    assert (run["instrument"], run["acquisitionMethod"], run["acquiredAt"]) == ("Orbitrap Astral", "DIA", "2026-05-04T23:10:00")
    assert run["values"]["comment[instrument]"]["source"] == "file"

    await set_values(client, [run_id], values={"Instrument": "NT=Orbitrap Astral Zoom;AC=MS:1003442", "date": "2026-05-05", "tissue": " liver  lobe "})
    # Reading the file again changes nothing that a person set.
    await client.put(f"/api/v1/artifacts/{artifact_id}/acquisition", json={"instrument": "Orbitrap Astral", "acquired_at": "2026-05-04T23:10:00"})
    run = await get_run(client, run_id)
    assert (run["instrument"], run["acquiredAt"], run["about"]["tissue"]) == ("Orbitrap Astral Zoom", "2026-05-05T00:00:00", "liver lobe")
    assert run["values"]["comment[instrument]"] == {
        "column": "comment[instrument]", "name": "instrument", "value": "Orbitrap Astral Zoom", "source": "given", "replaces": "Orbitrap Astral",
    }

    await set_values(client, [run_id], values={"instrument": "", "date": ""})
    run = await get_run(client, run_id)
    assert (run["instrument"], run["acquiredAt"], run["about"]["tissue"]) == ("Orbitrap Astral", "2026-05-04T23:10:00", "liver lobe")


async def test_an_unreadable_published_date_does_not_hide_the_one_in_the_file(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    run_id = hierarchy["run_id"]
    artifact_id = await add_source(client, run_id, "a.raw")
    await client.put(f"/api/v1/artifacts/{artifact_id}/acquisition", json={"acquired_at": "2020-05-04T10:00:00"})
    await set_values(client, [run_id], dataset="own")
    content = b"source name\tcomment[acquisition date]\tcomment[data file]\nS1\t04/05/2020\ta.raw\n"
    assert (await client.post("/api/v1/datasets/own/sdrf", files={"file": ("x.tsv", content)})).status_code == 200
    run = await get_run(client, run_id)
    assert (run["about"]["sample"], run["acquiredAt"]) == ("S1", "2020-05-04T10:00:00")
    assert run["values"]["comment[acquisition date]"]["source"] == "file"


async def test_search_and_filters(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    second = (await client.post("/api/v1/runs", json={
        "experiment_id": hierarchy["experiment_id"], "name": "m-02", "source_class": "vendor", "dataset": "jpst001069",
        "values": {"organism": "Mus musculus", "tissue": "liver", "characteristics[age]": "8W"},
    })).json()
    for run_id, name, values in (
        (hierarchy["run_id"], "a.raw", {"instrument": "Q Exactive HF", "method": "DDA", "acquired_at": "2025-01-31T23:30:00"}),
        (second["id"], "b.raw", {"instrument": "timsTOF Pro", "method": "DIA", "acquired_at": "2026-02-01T08:00:00"}),
    ):
        artifact_id = await add_source(client, run_id, name)
        assert (await client.put(f"/api/v1/artifacts/{artifact_id}/acquisition", json=values)).status_code == 200

    async def found(**query: str) -> list[str]:
        response = await client.get("/api/v1/runs", params=query)
        assert response.status_code == 200, response.text
        return sorted(run["name"] for run in response.json())

    assert await found(query="musculus liver timstof 8w") == ["m-02"]
    assert await found(query="musculus exactive") == []
    assert await found(query="JPST001069 dia") == ["m-02"]
    # A name such as characteristics[organism] is not a value.
    assert await found(query="characteristics") == []
    assert await found(dataset="JPST001069") == ["m-02"]
    assert await found(instrument="timsTOF") == ["m-02"]
    assert await found(method="data-dependent acquisition") == ["hela-01"]
    assert await found(acquired_before="2025-01-31") == ["hela-01"]
    assert await found(acquired_after="2025-02-01") == ["m-02"]
    page = (await client.get("/api/v1/runs", params={"page": True, "method": "DIA"})).json()
    assert (page["total"], page["instruments"], page["methods"], page["datasets"]) == (1, ["Q Exactive HF", "timsTOF Pro"], ["DDA", "DIA"], ["JPST001069"])


@pytest.mark.parametrize("values", [
    {"colour": "red"}, {"comment[data file]": "other.raw"}, {"comment[sdrf version]": "v1"}, {"date": "yesterday"}, {"organism": "x" * 1001},
])
async def test_wrong_values_change_nothing(client: AsyncClient, hierarchy: dict[str, str], values: dict[str, str]) -> None:
    response = await client.patch("/api/v1/runs/values", json={"run_ids": [hierarchy["run_id"]], "values": {"tissue": "liver", **values}})
    assert response.status_code == 422, response.text
    assert (await client.get(f"/api/v1/runs/{hierarchy['run_id']}")).json()["about"] == {}


async def test_values_need_known_runs_and_a_valid_dataset(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    for payload_, code in (({"run_ids": [hierarchy["run_id"], "nope"], "values": {}}, 404), ({"run_ids": [hierarchy["run_id"]], "dataset": "a/b"}, 422)):
        assert (await client.patch("/api/v1/runs/values", json=payload_)).status_code == code
