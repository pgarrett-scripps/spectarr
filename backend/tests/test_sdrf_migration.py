"""Upgrading from the separate SDRF table keeps every value."""

import json

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine

from spectarr.migrations import migration_root, upgrade_database

NOW = "2026-01-01"


def test_old_tables_move_into_runs_and_samples(tmp_path):
    url = f"sqlite:///{tmp_path / 'spectarr.db'}"
    upgrade_database(url)
    config = Config()
    config.set_main_option("script_location", str(migration_root() / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    command.downgrade(config, "0020")
    engine = create_engine(url)
    columns = [
        "source name", "characteristics[organism]", "comment[label]", "comment[instrument]", "comment[data file]",
        "comment[sdrf template]", "comment[sdrf template]", "factor value[dose]",
    ]
    rows = [
        (["S1", "homo sapiens", "TMT126", "Astral", "a.raw", "ms-proteomics v1.1.0", "human v1.1.0", "high"], "run", "s1"),
        (["S2", "homo sapiens", "TMT127N", "Astral", "a.raw", "ms-proteomics v1.1.0", "human v1.1.0", "low"], "run", "s2"),
        (["S3", "homo sapiens", "TMT126", "Astral", "later.raw", "ms-proteomics v1.1.0", "human v1.1.0", "low"], None, None),
    ]
    with engine.begin() as connection:
        def insert(table, **values):
            values = {"created_at": NOW, "updated_at": NOW, **values}
            names = ", ".join(f'"{name}"' for name in values)
            connection.exec_driver_sql(f"INSERT INTO {table} ({names}) VALUES ({', '.join('?' * len(values))})", tuple(values.values()))

        insert("projects", id="project", name="Old", metadata_json="{}")
        insert("experiments", id="experiment", project_id="project", name="One")
        insert("runs", id="run", experiment_id="experiment", name="a", source_class="vendor", metadata_json='{"sdrf": {"comment[sdrf template]": "human v1.1.0"}, "note": 1}')
        for name, label in (("s1", "TMT126"), ("s2", "TMT127N")):
            insert("samples", id=name, experiment_id="experiment", name=name.upper(), metadata_json='{"organism": "human"}')
            insert("run_samples", id=f"link-{name}", run_id="run", sample_id=name, position=0, label=label, role="analyte", metadata_json="{}")
        insert(
            "sdrf_documents", id="document", project_id="project", specification_version="v1.1.0", templates="[]",
            columns=json.dumps(columns), status="valid", revision=1, source_filename="old.sdrf.tsv", validation_report="{}",
        )
        for position, (values, run_id, sample_id) in enumerate(rows):
            insert("sdrf_rows", id=f"row-{position}", document_id="document", position=position, values=json.dumps(values), run_id=run_id, sample_id=sample_id)
    upgrade_database(url)
    with engine.connect() as connection:
        run = json.loads(connection.exec_driver_sql("SELECT metadata_json FROM runs").scalar())
        sample = json.loads(connection.exec_driver_sql("SELECT metadata_json FROM samples WHERE id = 's1'").scalar())
        links = [json.loads(value) for value in connection.exec_driver_sql("SELECT metadata_json FROM run_samples ORDER BY id").scalars()]
        kept = connection.exec_driver_sql('SELECT filename, "columns", "rows" FROM sdrf_imports').one()
        tables = set(connection.exec_driver_sql("SELECT name FROM sqlite_master").scalars())
    engine.dispose()
    assert run == {
        "note": 1, "sdrf": {"comment[instrument]": "Astral", "comment[sdrf template]": ["ms-proteomics v1.1.0", "human v1.1.0"]},
    }
    assert sample["characteristics[organism]"] == "homo sapiens"
    assert links == [{"factor value[dose]": "high"}, {"factor value[dose]": "low"}]
    # The row without a file still waits for it.
    assert (kept[0], json.loads(kept[1]), json.loads(kept[2])) == ("old.sdrf.tsv", columns, [values for values, _, _ in rows])
    assert not tables & {"sdrf_documents", "sdrf_rows"}
