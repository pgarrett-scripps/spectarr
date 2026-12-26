from __future__ import annotations

import io
import random
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from httpx import AsyncClient
from sqlalchemy import select
from spectarr import migrations
from spectarr.backup import create_backup
from spectarr.config import get_settings
from spectarr.database import SessionLocal
from spectarr.models import Artifact, Job, SpectrumCatalog, SpectrumIndexBlock
from spectarr.spectrum_catalogs import indexes, queue_missing_indexes
from spectarr.spectrum_index import COLUMNS, PROTON_MASS, SpectrumIndex, encode, merge, search

BACKEND = Path(__file__).parents[1]


def scan_rows(count: int, seed: int = 1) -> list[dict[str, Any]]:
    source = random.Random(seed)
    levels: dict[int, int] = {}
    rows = []
    for ordinal in range(count):
        level = 1 if ordinal % 4 == 0 else 2
        mz = source.uniform(300, 1500) if level == 2 else None
        charge = source.choice([None, 2, 3]) if level == 2 else None
        rows.append(
            {
                "ordinal": ordinal,
                "ms_level_index": levels.get(level, 0),
                "native_id": f"controllerType=0 controllerNumber=1 scan={ordinal + 1}",
                "scan_number": ordinal + 1,
                "ms_level": level,
                "retention_time_seconds": ordinal * 0.25 + source.random() / 10,
                "precursor_mz": mz,
                "precursor_charge": charge,
                "neutral_mass": mz * charge - PROTON_MASS * charge if mz and charge else None,
                "isolation_lower_mz": mz - 0.8 if mz else None,
                "isolation_upper_mz": mz + 0.8 if mz else None,
                "peak_count": source.randrange(5000),
                "total_ion_current": source.uniform(0, 1e9),
                "base_peak_mz": source.uniform(100, 1500),
                "base_peak_intensity": source.uniform(0, 1e8),
                "mz_min": source.uniform(100, 200),
                "mz_max": source.uniform(1000, 1500),
                "polarity": "positive",
                "representation": "profile" if level == 1 else "centroid",
                "collision_energy": 27.0 if level == 2 else None,
                "activation_type": "HCD" if level == 2 else None,
                "ion_mobility": None,
                "ion_mobility_unit": None,
            }
        )
        levels[level] = levels.get(level, 0) + 1
    return rows


def as_columns(rows: list[dict[str, Any]]) -> dict[str, list]:
    return {name: [row.get(name) for row in rows] for name in COLUMNS}


def assert_same(actual: dict[str, Any], expected: dict[str, Any]) -> None:
    for name, value in expected.items():
        if isinstance(value, float):
            assert actual[name] == pytest.approx(value, rel=1.2e-7, abs=2e-4), name
        else:
            assert actual[name] == value, name


def test_every_column_survives_and_stays_small() -> None:
    rows = scan_rows(4000)
    data = encode(as_columns(rows))
    index = SpectrumIndex(data)
    assert index.count == 4000
    for position in (0, 1, 2, 3, 1999, 3999):
        assert_same(index.row(position), rows[position])
    assert len(data) / len(rows) < 32


def test_blocks_merge_into_the_same_index() -> None:
    rows = scan_rows(1100)
    blocks = [encode(as_columns(rows[start : start + 500])) for start in range(0, 1100, 500)]
    assert merge(blocks) == encode(as_columns(rows))
    assert SpectrumIndex(merge([])).count == 0


def test_unusual_values_survive() -> None:
    names = [f"frame={n} scan={n * 7}" for n in range(300)]
    rows = [
        {
            "ordinal": n * 2 + 5,
            "ms_level_index": 299 - n,
            "ms_level": 2,
            "native_id": names[n] if n % 3 else None,
            "scan_number": None if n % 2 else n,
            "precursor_mz": 400.2 + n if n % 2 else None,
            "precursor_charge": -2 if n % 2 else None,
            "neutral_mass": 5.5 if n == 0 else None,
            "isolation_lower_mz": 399.5,
            "total_ion_current": 1e39 * n,
            "polarity": "negative",
        }
        for n in range(300)
    ]
    index = SpectrumIndex(encode(as_columns(rows)))
    for position, row in enumerate(rows):
        for name, value in row.items():
            assert index.row(position)[name] == value, name
    assert index.find(7) == index.row(1)
    assert index.find(6) is None
    with pytest.raises(ValueError, match="Unsupported"):
        SpectrumIndex(b"????")


@pytest.mark.parametrize("sort", ["ordinal", "retention_time_seconds", "precursor_mz", "ms_level"])
@pytest.mark.parametrize("descending", [False, True])
def test_paging_visits_every_match_once_in_order(sort: str, descending: bool) -> None:
    index = SpectrumIndex(encode(as_columns(scan_rows(230))))
    visited: list[int] = []
    after = None
    while True:
        total, page = search(
            index, choices={}, ranges={}, native_id=None, sort=sort, descending=descending, after=after, limit=40
        )
        assert total == 230
        if not page:
            break
        visited += page
        after = (index.column(sort)[page[-1]], index.column("ordinal")[page[-1]])
    assert sorted(visited) == list(range(230))
    values = [index.column(sort)[position] for position in visited]
    present = [value for value in values if value is not None]
    assert values[: len(present)] == sorted(present, reverse=descending)


def test_filters_exclude_empty_values() -> None:
    rows = scan_rows(400)
    index = SpectrumIndex(encode(as_columns(rows)))

    def matching(**given: Any) -> list[int]:
        options = {"choices": {}, "ranges": {}, "native_id": None, **given}
        return search(index, sort="ordinal", descending=False, after=None, limit=1000, **options)[1]

    assert matching(choices={"ms_level": [2], "precursor_charge": [3]}) == [
        row["ordinal"] for row in rows if row["precursor_charge"] == 3
    ]
    assert matching(ranges={"precursor_mz": (None, 700)}) == [
        row["ordinal"] for row in rows if row["precursor_mz"] and row["precursor_mz"] <= 700
    ]
    assert matching(ranges={"scan_number": (10, 12)}) == [9, 10, 11]
    assert matching(native_id="SCAN=39") == [38, *range(389, 399)]


async def add_file(client: AsyncClient, run_id: str, name: str, parent_id: str | None = None) -> str:
    response = await client.post(
        f"/api/v1/runs/{run_id}/artifacts/upload",
        files={"file": (name, f"content of {name}".encode())},
        data={"role": "derived", "parent_artifact_id": parent_id} if parent_id else {"role": "source"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def index_file(client: AsyncClient, artifact_id: str, rows: list[dict[str, Any]]) -> str:
    base = f"/api/v1/artifacts/{artifact_id}/spectrum-catalogs"
    catalog_id = (await client.post(base, json={"extractor": "test", "extractor_version": "1"})).json()["id"]
    for start in range(0, len(rows), 500):
        added = await client.post(f"{base}/{catalog_id}/entries", json={"entries": rows[start : start + 500]})
        assert added.status_code == 202, added.text
    done = await client.post(f"{base}/{catalog_id}/complete", json={"spectrum_count": len(rows)})
    assert done.status_code == 200, done.text
    return catalog_id


def stored_blocks() -> list[str]:
    with SessionLocal() as session:
        return list(session.scalars(select(SpectrumIndexBlock.catalog_id)))


@pytest.mark.anyio
async def test_a_converted_copy_keeps_its_own_values(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    source = await add_file(client, hierarchy["run_id"], "sample.raw")
    copy = await add_file(client, hierarchy["run_id"], "sample.mzML", source)
    rows = scan_rows(1200)
    await index_file(client, source, rows)
    await index_file(client, copy, [{**row, "representation": "profile", "peak_count": 9000} for row in rows])
    await index_file(client, source, rows[:700])

    result = (await client.post(f"/api/v1/artifacts/{copy}/spectra/query", json={"limit": 5})).json()
    assert result["total"] == 1200
    assert {(item["representation"], item["peak_count"]) for item in result["items"]} == {("profile", 9000)}


@pytest.mark.anyio
async def test_overlapping_entries_are_rejected(client: AsyncClient, hierarchy: dict[str, str]) -> None:
    artifact_id = await add_file(client, hierarchy["run_id"], "sample.raw")
    base = f"/api/v1/artifacts/{artifact_id}/spectrum-catalogs"
    catalog_id = (await client.post(base, json={"extractor": "test", "extractor_version": "1"})).json()["id"]
    rows = scan_rows(10)
    for entries, expected in ((rows[:6], 202), (rows[5:], 409), ([rows[7], rows[7]], 409), (rows[6:], 202)):
        added = await client.post(f"{base}/{catalog_id}/entries", json={"entries": entries})
        assert added.status_code == expected, added.text


@pytest.mark.anyio
async def test_backup_omits_indexes_and_a_restore_rebuilds_them(
    client: AsyncClient, hierarchy: dict[str, str], tmp_path: Path
) -> None:
    source = await add_file(client, hierarchy["run_id"], "sample.raw")
    catalog_id = await index_file(client, source, scan_rows(50))
    output = io.BytesIO()
    create_backup(Path(get_settings().database_url.removeprefix("sqlite:///")), output)
    restored = tmp_path / "restored.db"
    restored.write_bytes(output.getvalue())
    with closing(sqlite3.connect(restored)) as connection:
        assert connection.execute("SELECT count(*) FROM spectrum_index_blocks").fetchone() == (0,)
        assert connection.execute("SELECT id, status FROM spectrum_catalogs").fetchall() == [(catalog_id, "missing")]
    assert stored_blocks() == [catalog_id]

    with SessionLocal() as session:
        session.query(Job).delete()
        session.query(SpectrumIndexBlock).delete()
        session.get(SpectrumCatalog, catalog_id).status = "missing"
        session.commit()
        indexes._items.clear()
        assert (await client.get(f"/api/v1/artifacts/{source}/spectrum-catalog")).json()["status"] == "unavailable"
        assert queue_missing_indexes(session) == 1
        assert queue_missing_indexes(session) == 0
        job = session.scalars(select(Job)).one()
        assert (job.input_artifact_id, job.kind) == (source, "extract_metadata")
    await index_file(client, source, scan_rows(50))
    with SessionLocal() as session:
        assert [catalog.status for catalog in session.scalars(select(SpectrumCatalog))] == ["ready"]
        assert session.get(Artifact, source) is not None


def test_migration_rebuilds_mzml_lists_and_lists_that_were_dropped(tmp_path: Path) -> None:
    database = tmp_path / "old.db"
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    command.upgrade(config, "0018")
    now = "2026-12-01 00:00:00"
    with closing(sqlite3.connect(database)) as connection, connection:
        for name, extractor in (("raw", "rawbridge"), ("mzml", "spectarr-mzml"), ("dropped", "rawbridge")):
            connection.execute(
                "INSERT INTO spectrum_catalogs VALUES (?, ?, 1, 'ready', ?, '1', 'x', 0, NULL, ?, ?)",
                (name, name, extractor, now, now),
            )
            if name != "dropped":
                connection.execute("INSERT INTO spectrum_index_blocks VALUES (?, 0, 0, x'00')", (name,))
    command.upgrade(config, "head")
    with closing(sqlite3.connect(database)) as connection:
        states = dict(connection.execute("SELECT id, status FROM spectrum_catalogs").fetchall())
    assert states == {"raw": "ready", "mzml": "missing", "dropped": "missing"}


def test_migration_converts_rows_and_shrinks_the_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(migrations, "RECLAIM_MINIMUM_PAGES", 1)
    database = tmp_path / "old.db"
    url = f"sqlite:///{database}"
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "0017")
    rows = scan_rows(3000)
    now = "2026-12-01 00:00:00"
    with closing(sqlite3.connect(database)) as connection, connection:
        for artifact_id, parent_id in (("copy", "source"), ("source", None)):
            connection.execute(
                "INSERT INTO artifacts (id, run_id, parent_artifact_id, role, state, format, original_filename, "
                "storage_key, byte_size, sha256, metadata_json, immutable, created_at, updated_at) "
                "VALUES (?, 'run', ?, 'source', 'ready', 'RAW', 'f', ?, 1, 'x', '{}', 1, ?, ?)",
                (artifact_id, parent_id, artifact_id, now, now),
            )
            connection.execute(
                "INSERT INTO spectrum_catalogs VALUES (?, ?, 1, 'ready', 'test', '1', 'x', 0, NULL, ?, ?)",
                (f"{artifact_id}-catalog", artifact_id, now, now),
            )
            connection.executemany(
                f"INSERT INTO spectrum_catalog_entries (id, catalog_id, {', '.join(COLUMNS)}) "
                f"VALUES ({', '.join('?' * (len(COLUMNS) + 2))})",
                [(f"{artifact_id}-{row['ordinal']}", f"{artifact_id}-catalog", *row.values()) for row in rows],
            )
    before = database.stat().st_size

    migrations.upgrade_database(url)

    with closing(sqlite3.connect(database)) as connection:
        stored = connection.execute("SELECT catalog_id, last_ordinal, data FROM spectrum_index_blocks").fetchall()
        counts = connection.execute("SELECT DISTINCT spectrum_count FROM spectrum_catalogs").fetchall()
    assert sorted((catalog_id, last) for catalog_id, last, _ in stored) == [("copy-catalog", 2999), ("source-catalog", 2999)]
    assert counts == [(3000,)]
    index = SpectrumIndex(stored[0][2])
    assert_same(index.row(2999), rows[2999])
    assert database.stat().st_size < before / 3
    command.downgrade(config, "0017")
    command.upgrade(config, "head")
