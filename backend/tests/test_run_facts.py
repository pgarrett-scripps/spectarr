from __future__ import annotations

import pytest
from httpx import AsyncClient

from spectarr.run_facts import measured_method, method_code, term_name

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


async def test_file_values_fill_gaps_and_given_values_win(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    run_id, project = hierarchy["run_id"], f"/api/v1/projects/{hierarchy['project_id']}"
    artifact_id = await add_source(client, run_id, "hela-01.raw")
    assert [item["id"] for item in (await client.get("/api/v1/acquisition-queue")).json()] == [artifact_id]
    # An SDRF table made before the file was read has gaps.
    table = (await client.post(f"{project}/sdrf/generate")).json()
    instrument = table["columns"].index("comment[instrument]")
    method = table["columns"].index("comment[proteomics data acquisition method]")
    assert table["rows"][0]["values"][instrument] == "not available"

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

    run = (await client.get(f"/api/v1/runs/{run_id}")).json()
    # The date is the one the instrument showed, not its UTC equivalent.
    assert (run["instrument"], run["acquisitionMethod"], run["acquiredAt"]) == ("Orbitrap Astral", "DIA", "2026-05-04T23:10:00")
    filled = (await client.get(f"{project}/sdrf")).json()
    assert filled["rows"][0]["values"][instrument] == "Orbitrap Astral"
    assert filled["rows"][0]["values"][method] == "NT=Data-independent acquisition;AC=PRIDE:0000450"

    rows = [{"values": list(filled["rows"][0]["values"])}]
    rows[0]["values"][instrument] = "NT=Orbitrap Astral Zoom;AC=MS:1003442"
    edited = await client.put(f"{project}/sdrf", json={"columns": filled["columns"], "rows": rows})
    assert edited.status_code == 200, edited.text
    await client.put(f"/api/v1/artifacts/{artifact_id}/acquisition", json={"instrument": "Orbitrap Astral"})
    assert (await client.get(f"/api/v1/runs/{run_id}")).json()["instrument"] == "Orbitrap Astral Zoom"
    regenerated = (await client.post(f"{project}/sdrf/generate")).json()
    values = dict(zip(regenerated["columns"], regenerated["rows"][0]["values"], strict=True))
    assert values["comment[instrument]"] == "NT=Orbitrap Astral Zoom;AC=MS:1003442"
    assert values["comment[acquisition date]"] == "2026-05-04T23:10:00"


async def test_search_uses_sdrf_values_and_filters(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    mouse = (await client.post("/api/v1/samples", json={
        "experiment_id": hierarchy["experiment_id"], "name": "M1",
        "metadata_json": {"characteristics[organism]": "Mus musculus", "characteristics[organism part]": "liver"},
    })).json()
    second = (await client.post("/api/v1/runs", json={
        "experiment_id": hierarchy["experiment_id"], "sample_id": mouse["id"], "name": "m-02", "source_class": "vendor",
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

    assert await found(query="musculus liver timstof") == ["m-02"]
    assert await found(query="musculus exactive") == []
    # A key such as characteristics[organism] is not a value.
    assert await found(query="characteristics") == []
    assert await found(instrument="timsTOF") == ["m-02"]
    assert await found(method="data-dependent acquisition") == ["hela-01"]
    assert await found(acquired_before="2025-01-31") == ["hela-01"]
    assert await found(acquired_after="2025-02-01") == ["m-02"]
    page = (await client.get("/api/v1/runs", params={"page": True, "method": "DIA"})).json()
    assert (page["total"], page["instruments"], page["methods"]) == (1, ["Q Exactive HF", "timsTOF Pro"], ["DDA", "DIA"])
