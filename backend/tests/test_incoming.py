from __future__ import annotations

import json
import os
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from spectarr.config import Settings, get_settings
from spectarr.database import SessionLocal
from spectarr.models import Artifact, Run
from spectarr.sdrf import source_files
from spectarr.storage import LocalArtifactStorage

URL = "/api/v1/incoming/import"
MGF = b"BEGIN IONS\n100 10\nEND IONS\n"


@pytest.fixture
def incoming():
    root = get_settings().incoming_folder
    root.mkdir(parents=True, exist_ok=True)
    return root


def place(incoming, name: str, content: bytes = MGF):
    path = incoming / str(uuid4()) / name
    path.parent.mkdir()
    path.write_bytes(content)
    return path


def body(path, incoming, hierarchy, **extra):
    return {"path": path.relative_to(incoming).as_posix(), "experiment_id": hierarchy["experiment_id"], **extra}


@pytest.mark.anyio
async def test_file_moves_into_library_without_a_copy(client, hierarchy, incoming):
    source = place(incoming, "my sample.mgf", MGF + uuid4().bytes)
    inode, size = source.stat().st_ino, source.stat().st_size
    response = await client.post(URL, json=body(source, incoming, hierarchy, expected_bytes=size, expected_files=1))
    assert response.status_code == 201, response.text
    artifact = response.json()
    assert artifact["original_filename"] == "my sample.mgf"
    assert not source.parent.exists()
    assert incoming.is_dir()
    with SessionLocal() as session:
        stored = get_settings().storage_root / session.get(Artifact, artifact["id"]).storage_key
        assert session.get(Run, artifact["run_id"]).name == "my sample"
    assert stored.stat().st_ino == inode
    assert stored.stat().st_mode & 0o777 == 0o444


@pytest.mark.anyio
async def test_library_manifests_list_the_new_file(client, hierarchy, incoming):
    source = place(incoming, "listed.mgf")
    artifact = (await client.post(URL, json=body(source, incoming, hierarchy))).json()
    library = get_settings().storage_root / "library"
    project = (library / artifact["library_path"]).parents[1]
    manifest = json.loads((project / "spectarr-project.json").read_text())
    run_file = json.loads((project / ".spectarr" / "runs" / f"{artifact['run_id']}.json").read_text())
    listed = next(run for run in manifest["runs"] if run["id"] == artifact["run_id"])
    assert [item["id"] for item in listed["artifacts"]] == [artifact["id"]]
    assert [item["id"] for item in run_file["artifacts"]] == [artifact["id"]]


@pytest.mark.anyio
async def test_vendor_folder_moves_into_library(client, hierarchy, incoming):
    bundle = incoming / str(uuid4()) / "sample.d"
    (bundle / "sub").mkdir(parents=True)
    (bundle / "analysis.tdf").write_bytes(b"tdf")
    (bundle / "sub" / "method.txt").write_bytes(b"method")
    response = await client.post(URL, json=body(bundle, incoming, hierarchy, expected_bytes=9, expected_files=2))
    assert response.status_code == 201, response.text
    assert response.json()["byte_size"] == 9
    assert not bundle.parent.exists()


@pytest.mark.anyio
async def test_import_succeeds_when_the_incoming_copy_cannot_be_removed(client, hierarchy, incoming, monkeypatch):
    def refuse(root):
        raise PermissionError(root)

    monkeypatch.setattr(LocalArtifactStorage, "_remove_tree", staticmethod(refuse))
    bundle = incoming / str(uuid4()) / "locked.d"
    bundle.mkdir(parents=True)
    (bundle / "analysis.tdf").write_bytes(uuid4().bytes)
    headers = {"Idempotency-Key": str(uuid4())}
    payload = body(bundle, incoming, hierarchy)
    first = await client.post(URL, json=payload, headers=headers)
    second = await client.post(URL, json=payload, headers=headers)
    assert first.status_code == second.status_code == 201, first.text
    assert first.json()["id"] == second.json()["id"]


def sciex_folder(incoming, *names: str):
    folder = incoming / str(uuid4()) / "Run 1.wiff"
    folder.mkdir(parents=True)
    for name in names:
        (folder / name).write_bytes(name.encode() + uuid4().bytes)
    return folder


@pytest.mark.anyio
async def test_sciex_files_become_one_run(client, hierarchy, incoming):
    folder = sciex_folder(incoming, "Run 1.wiff", "Run 1.wiff.scan")
    response = await client.post(URL, json=body(folder, incoming, hierarchy, expected_files=2))
    assert response.status_code == 201, response.text
    artifact = response.json()
    assert (artifact["format"], artifact["original_filename"]) == ("WIFF", "Run 1.wiff")
    stored = get_settings().storage_root / "library" / artifact["library_path"]
    assert sorted(path.name for path in stored.iterdir()) == ["Run 1.wiff", "Run 1.wiff.scan"]
    with SessionLocal() as session:
        run = session.get(Run, artifact["run_id"])
        assert run.name == "Run 1"
        assert source_files(run) == ["Run 1.wiff", "Run 1.wiff.scan"]


@pytest.mark.anyio
async def test_parts_of_a_sciex_run_are_refused(client, hierarchy, incoming):
    folder = sciex_folder(incoming, "Run 1.wiff")
    loose = place(incoming, "Run 2.wiff")
    (loose.parent / "Run 2.wiff.scan").write_bytes(b"scan")
    scan = place(incoming, "Run 3.wiff.scan")
    for path, message in ((folder, "needs Run 1.wiff.scan"), (loose, "in a folder named"), (scan, "part of a SCIEX run")):
        response = await client.post(URL, json=body(path, incoming, hierarchy))
        assert response.status_code == 422
        assert message in response.json()["detail"]
        assert path.exists()
    upload = await client.post(
        f"/api/v1/runs/{hierarchy['run_id']}/artifacts/upload", files={"file": ("Run 4.wiff", b"x")}, data={"role": "source"}
    )
    assert upload.status_code == 422
    assert "needs Run 4.wiff.scan" in upload.json()["detail"]


@pytest.mark.anyio
async def test_repeated_key_returns_the_first_import(client, hierarchy, incoming):
    source = place(incoming, "again.mgf")
    headers = {"Idempotency-Key": str(uuid4())}
    payload = body(source, incoming, hierarchy)
    first = await client.post(URL, json=payload, headers=headers)
    second = await client.post(URL, json=payload, headers=headers)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    # A crash after the commit can leave the incoming file behind.
    source.parent.mkdir()
    source.write_bytes(MGF)
    assert (await client.post(URL, json=payload, headers=headers)).json()["id"] == first.json()["id"]
    assert not source.exists()


@pytest.mark.anyio
async def test_same_data_under_another_name_is_not_added_twice(client, hierarchy, incoming):
    async def send(name, experiment=hierarchy["experiment_id"], content=MGF):
        source = place(incoming, name, content)
        response = await client.post(URL, json={**body(source, incoming, hierarchy), "experiment_id": experiment})
        assert response.status_code == 201, response.text
        assert not source.parent.exists()
        return response.json()

    first = await send("sample.mgf")
    again = await send("sample__1234.mgf")
    assert (again["id"], again["original_filename"]) == (first["id"], "sample.mgf")
    stored = get_settings().storage_root / first["storage_key"]
    assert stored.read_bytes() == MGF
    assert stored.stat().st_mode & 0o777 == 0o444
    other = await client.post("/api/v1/experiments", json={"project_id": hierarchy["project_id"], "name": "Other"})
    assert (await send("sample.mgf", other.json()["id"]))["id"] != first["id"]
    assert (await send("sample.mgf", content=MGF + b"\n"))["id"] != first["id"]


@pytest.mark.anyio
async def test_incomplete_file_is_kept_and_creates_no_run(client, hierarchy, incoming):
    source = place(incoming, "partial.mgf")
    with SessionLocal() as session:
        before = session.scalar(select(func.count(Run.id)))
    response = await client.post(URL, json=body(source, incoming, hierarchy, expected_bytes=10_000))
    assert response.status_code == 404
    assert "incoming folder" in response.json()["detail"]
    missing = await client.post(URL, json=body(incoming / "missing.mgf", incoming, hierarchy))
    assert missing.status_code == 404
    assert source.exists()
    with SessionLocal() as session:
        assert session.scalar(select(func.count(Run.id))) == before


@pytest.mark.anyio
@pytest.mark.parametrize("path", ["../secret.mgf", "/etc/passwd", "."])
async def test_paths_outside_the_folder_are_refused(client, hierarchy, incoming, path):
    response = await client.post(URL, json={"path": path, "experiment_id": hierarchy["experiment_id"]})
    assert response.status_code == 403


@pytest.mark.anyio
async def test_links_inside_a_vendor_folder_are_refused(client, hierarchy, incoming, tmp_path):
    bundle = incoming / str(uuid4()) / "linked.d"
    bundle.mkdir(parents=True)
    os.symlink("/etc/passwd", bundle / "analysis.tdf")
    response = await client.post(URL, json=body(bundle, incoming, hierarchy))
    assert response.status_code == 422


@pytest.mark.anyio
async def test_unknown_experiment_leaves_the_file(client, hierarchy, incoming):
    source = place(incoming, "keep.mgf")
    payload = {**body(source, incoming, hierarchy), "experiment_id": str(uuid4())}
    assert (await client.post(URL, json=payload)).status_code == 403
    assert source.exists()


@pytest.mark.anyio
async def test_rsync_locations_are_reported(client, hierarchy, incoming, monkeypatch):
    monkeypatch.setenv("SPECTARR_RSYNC_INCOMING", "ty@storage:")
    monkeypatch.setenv("SPECTARR_RSYNC_LIBRARY", "ty@storage:")
    get_settings.cache_clear()
    try:
        assert (await client.get("/api/v1/incoming")).json()["rsync_incoming"] == "ty@storage:"
        source = place(incoming, "located.mgf")
        artifact = (await client.post(URL, json=body(source, incoming, hierarchy))).json()
        access = (await client.get(f"/api/v1/artifacts/{artifact['id']}/access")).json()
        assert access["rsync_source"] == f"ty@storage:{artifact['library_path']}"
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("value", ["-oProxyCommand=x:", "no-colon", "a b:"])
def test_unsafe_rsync_location_is_refused(value):
    with pytest.raises(ValueError):
        Settings(rsync_incoming=value)


def test_file_that_changes_during_import_is_refused(tmp_path, monkeypatch):
    from spectarr import storage as module

    storage = LocalArtifactStorage(tmp_path / "storage")
    source = tmp_path / "growing.mgf"
    source.write_bytes(b"first")
    original = module.hash_file

    def grow(path):
        result = original(path)
        with source.open("ab") as handle:
            handle.write(b"more")
        return result

    monkeypatch.setattr(module, "hash_file", grow)
    with pytest.raises(ValueError, match="changed"):
        storage.ingest_path(source, link=True)
    assert not [path for path in storage.objects.rglob("*") if path.is_file()]
