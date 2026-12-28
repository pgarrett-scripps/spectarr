import json

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from spectarr.migrations import migration_root, upgrade_database
from spectarr.models import Artifact, Run
from spectarr.run_values import refresh_new_runs


def test_notes_become_values_and_files_stay(tmp_path) -> None:
    url = f"sqlite:///{tmp_path / 'spectarr.db'}"
    config = Config()
    config.set_main_option("script_location", str(migration_root() / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "0020")
    engine = create_engine(url)
    notes = {
        "noted": {"accession": "PXD019643", "tissue": "colon", "donor": "DN06", "condition": "technical_unassigned", "bytes": 5},
        "folder": {"accession": "my-Set 1"}, "two": {}, "plain": {"tissue": ""}, "own": {"accession": "my-Set"},
    }
    folders = {"noted": "Any", "folder": "PXD028735", "two": "PXD029252_PXD014337_crosslink", "plain": "DDA 5 min", "own": "Mine"}
    with engine.begin() as connection:
        def insert(table: str, **values) -> None:
            values = {"created_at": "2026-01-01", "updated_at": "2026-01-01", **values}
            names = ", ".join(values)
            connection.exec_driver_sql(f"INSERT INTO {table} ({names}) VALUES ({', '.join('?' * len(values))})", tuple(values.values()))

        insert("projects", id="p", name="sageplus", metadata_json="{}")
        for run, folder in folders.items():
            insert("experiments", id=f"e-{run}", project_id="p", name=folder)
            insert("runs", id=run, experiment_id=f"e-{run}", name=run, source_class="vendor", metadata_json=json.dumps(notes[run]), acquired_at="2024-03-02 00:00:00.000000")
            insert(
                "artifacts", id=f"a-{run}", run_id=run, role="source", state="ready", format="RAW", original_filename=f"{run}.raw",
                storage_key=run, byte_size=1, sha256="a" * 64, immutable=1,
                metadata_json=json.dumps({"acquisition": {"instrument": "timsTOF Pro", **({} if run == "own" else {"acquired_at": "2026-01-02T03:04:05"})}}),
            )
    engine.dispose()
    upgrade_database(url)
    engine = create_engine(url)
    with Session(engine) as session:
        assert refresh_new_runs(session) == 5
        assert refresh_new_runs(session) == 0
        runs = {run.id: run for run in session.query(Run)}
        assert {name: run.dataset for name, run in runs.items()} == {"noted": "PXD019643", "folder": None, "two": None, "plain": None, "own": "my-Set"}
        assert runs["noted"].given == {"characteristics[organism part]": "colon", "characteristics[individual]": "DN06"}
        assert runs["noted"].metadata_json == {"accession": "PXD019643", "condition": "technical_unassigned", "bytes": 5}
        assert {"PXD019643", "colon", "DN06", "timsTOF Pro"} <= set(runs["noted"].search_text.split("\n"))
        assert str(runs["plain"].acquired_at) == "2026-01-02 03:04:05"
        assert "comment[acquisition date]" not in runs["plain"].given
        # Only a date that the file does not state came from someone.
        assert str(runs["own"].acquired_at) == "2024-03-02 00:00:00"
        # Rebuilding the table of runs must not delete what refers to it.
        assert session.query(Artifact).count() == 5
        assert all(run.artifacts for run in runs.values())
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        datasets = connection.exec_driver_sql("SELECT id FROM datasets ORDER BY id").scalars().all()
    assert datasets == ["PXD019643", "my-Set"]
