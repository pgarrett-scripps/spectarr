"""Conversion recipes accept only settings that rawbridge can run."""

import json

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine

from spectarr.migrations import migration_root, upgrade_database


@pytest.mark.anyio
@pytest.mark.parametrize("definition", [
    {"converter": "msconvert"},
    {"converter": "msconvert-rs"},
    {"parameters": {"stored_centroids": True}},
    {"parameters": {"compression_level": 6}},
    {"parameters": {"loss_policy": {}}},
    {"parameters": {"preset": "casanovo_mgf"}},
    {"output_format": "MGF", "parameters": {"preset": "sage"}},
])
async def test_unsupported_recipes_fail_before_storage(client, definition):
    before = (await client.get("/api/v1/recipes")).json()
    response = await client.post(
        "/api/v1/recipes", json={"name": "unsupported", "output_format": "mzML", **definition}
    )
    assert response.status_code == 422, response.text
    assert (await client.get("/api/v1/recipes")).json() == before


@pytest.mark.anyio
async def test_recipes_default_to_rawbridge_and_reach_the_job_snapshot(client, hierarchy):
    source = (await client.post(
        f"/api/v1/runs/{hierarchy['run_id']}/artifacts/upload",
        files={"file": ("source.raw", b"vendor bytes")}, data={"role": "source"},
    )).json()
    created = await client.post("/api/v1/recipes", json={
        "name": "numpress", "output_format": "mzXML", "parameters": {"compression": "numpress"},
    })
    assert created.status_code == 201, created.text
    recipe = created.json()
    assert recipe["converter"] == "rawbridge"
    queued = await client.post(
        f"/api/v1/runs/{hierarchy['run_id']}/derivatives",
        json={"input_artifact_id": source["id"], "recipe_id": recipe["id"]},
    )
    assert queued.status_code == 202, queued.text
    snapshot = queued.json()["parameters"]["recipe_snapshot"]
    assert snapshot["converter"] == "rawbridge"
    assert snapshot["parameters"]["compression"] == "numpress"


def test_stored_recipes_move_to_rawbridge(tmp_path):
    url = f"sqlite:///{tmp_path / 'spectarr.db'}"
    upgrade_database(url)
    config = Config()
    config.set_main_option("script_location", str(migration_root() / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url)
    command.downgrade(config, "0014")
    stored = {
        "old": ("msconvert", "3.0.1", {"filters": [{"kind": "ms_level", "levels": [2]}], "compression": "zlib"}),
        "native": ("msconvert-rs", None, {"stored_centroids": True, "timeout_seconds": 30, "indexed": True}),
    }
    with engine.begin() as connection:
        for name, (converter, version, parameters) in stored.items():
            connection.exec_driver_sql(
                "INSERT INTO conversion_recipes (id, name, converter, converter_version, output_format, "
                "parameters, revision, system, enabled, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'mzML', ?, 3, 0, 1, '2026-01-01', '2026-01-01')",
                (name, name, converter, version, json.dumps(parameters)),
            )
    upgrade_database(url)
    with engine.connect() as connection:
        rows = {
            row.id: row for row in connection.exec_driver_sql("SELECT * FROM conversion_recipes")
        }
    engine.dispose()
    assert {(row.converter, row.converter_version, row.revision) for row in rows.values()} == {("rawbridge", None, 4)}
    assert json.loads(rows["old"].parameters) == stored["old"][2]
    assert json.loads(rows["native"].parameters) == {
        "indexed": True,
        "filters": [{"kind": "peak_picking", "algorithm": "vendor", "ms_levels": [1, 2]}],
    }
