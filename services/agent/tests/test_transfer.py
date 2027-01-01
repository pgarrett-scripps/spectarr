from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from spectarr_agent import transfer
from spectarr_agent.api import ApiError

PROJECT = {"id": "p1", "name": "Plasma"}
EXPERIMENT = {"id": "e1", "name": "Pilot", "project_id": "p1"}
ARTIFACT = {"id": "a1", "run_id": "r1", "sha256": "0" * 64}


class FakeClient:
    """Answers imports from a list. An exception in the list is raised."""

    def __init__(self, imports=(), found=None) -> None:
        self.imports = list(imports)
        self.found = found or {}
        self.posts: list[tuple] = []

    def get(self, path, **query):
        if path == "incoming":
            return {"rsync_incoming": "ty@storage:"}
        return self.found[path]

    def all(self, path, **query):
        return {"projects": [PROJECT], "experiments": [EXPERIMENT]}.get(path) or self.found[path]

    def find(self, path, identifier):
        return self.found.get(f"{path}/{identifier}")

    def post(self, path, payload, key=None):
        self.posts.append((path, payload, key))
        if path != "incoming/import":
            return {"id": f"new-{path}", **payload}
        result = self.imports.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def absent() -> ApiError:
    return ApiError(404, "File is not in the incoming folder")


class FindTests(unittest.TestCase):
    def test_sends_filters_and_prints_run_ids(self) -> None:
        run = {
            "id": "r1", "name": "plasma-01", "projectName": "Plasma", "experimentName": "Pilot",
            "dataset": "PXD000001", "about": {"organism": "Homo sapiens", "tissue": "plasma", "instrument": "timsTOF Pro"},
            "instrument": "timsTOF Pro", "acquisitionMethod": "DIA", "acquiredAt": "2026-02-01T08:00:00",
            "artifacts": [
                {"role": "source", "name": "plasma-01.d", "sizeBytes": 7},
                {"role": "derived", "name": "plasma-01.mzML", "sizeBytes": 9},
            ],
        }
        client = FakeClient(found={"runs": [run]})
        output = io.StringIO()
        with patch.object(client, "all", wraps=client.all) as requests, redirect_stdout(output), redirect_stderr(io.StringIO()):
            arguments = ["find", "plasma", "human", "--project", "plasma", "--method", "DIA", "--after", "2026-01-01"]
            self.assertEqual(transfer.find(client, transfer.build_parser().parse_args(arguments)), 0)
            self.assertEqual(transfer.find(client, transfer.build_parser().parse_args(["find", "--json"])), 0)
        requests.assert_any_call("runs", query="plasma human", method="DIA", acquired_after="2026-01-01", project_id="p1")
        text, line = output.getvalue().splitlines()
        self.assertEqual(text, "r1  2026-02-01  DIA  timsTOF Pro  Homo sapiens, plasma  Plasma  plasma-01")
        self.assertEqual(json.loads(line)["files"], ["plasma-01.d"])
        self.assertEqual(json.loads(line)["bytes"], 7)

    def test_unknown_project_is_an_error(self) -> None:
        with self.assertRaisesRegex(transfer.TransferError, "Projects: Plasma"):
            transfer.find(FakeClient(), transfer.build_parser().parse_args(["find", "--project", "nope"]))


class DescribeTests(unittest.TestCase):
    def run_command(self, client, *words):
        arguments = transfer.build_parser().parse_args(words)
        output, notes = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(notes):
            code = {"set": transfer.set_values, "sdrf": transfer.sdrf}[words[0]](client, arguments)
        return code, output.getvalue(), notes.getvalue()

    def test_sets_values_on_matching_runs(self) -> None:
        client = FakeClient(found={"runs": [{"id": "r1", "name": "a", "projectName": "Plasma"}, {"id": "r2", "name": "b", "projectName": "Plasma"}]})
        with patch.object(client, "patch", create=True) as patched, patch.object(client, "all", wraps=client.all) as requests:
            code, text, _ = self.run_command(client, "set", "tissue=colon", "--project", "plasma", "--dry-run")
            self.assertEqual((code, text), (0, "r1  Plasma  a\nr2  Plasma  b\n"))
            patched.assert_not_called()
            self.run_command(client, "set", "dataset=PXD000001", "factor value[dose]=a=b", "donor=", "--query", "colon FAIMS")
            requests.assert_called_with("runs", query="colon FAIMS")
        patched.assert_called_once_with("runs/values", {
            "run_ids": ["r1", "r2"], "values": {"factor value[dose]": "a=b", "donor": ""}, "dataset": "PXD000001",
        })

    def test_never_sets_values_on_everything(self) -> None:
        for words in (["tissue=colon"], ["tissue=colon", "--run", "r1", "--query", "x"], ["tissue", "--run", "r1"]):
            with self.assertRaises(transfer.TransferError):
                self.run_command(FakeClient(), "set", *words)

    def test_writes_sdrf_and_says_what_is_missing(self) -> None:
        client = FakeClient(found={"runs": [{"id": "r1"}]})
        result = {"content": "source name\nS1\n", "runs": 1, "rows": 1, "valid": False, "missing": [{"name": "organism", "rows": 1}],
                  "messages": [{"severity": "error", "message": "wrong"}, {"severity": "warning", "message": "minor"}]}
        with patch.object(client, "post", return_value=result) as posted:
            code, text, notes = self.run_command(client, "sdrf", "colon")
        posted.assert_called_once_with("runs/sdrf", {"run_ids": ["r1"]})
        self.assertEqual((code, text), (0, result["content"]))
        self.assertEqual(notes, "Missing in 1 of 1 rows: organism\nError: wrong\n1 runs, not valid yet SDRF\n")


class TransferTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def push(self, client, *paths, **options):
        arguments = Namespace(paths=list(paths), project="plasma", experiment="pilot", create=False, json=True, quiet=True, set=[])
        vars(arguments).update(options)
        output = io.StringIO()
        with patch.object(transfer, "run_rsync") as rsync, redirect_stdout(output), redirect_stderr(io.StringIO()):
            code = transfer.push(client, arguments)
        return code, rsync, [json.loads(line) for line in output.getvalue().splitlines()]

    def test_push_sends_the_file_and_imports_it(self) -> None:
        source = self.root / "my sample.raw"
        source.write_bytes(b"12345")
        client = FakeClient([absent(), ARTIFACT])
        code, rsync, lines = self.push(client, source)
        self.assertEqual(code, 0)
        key = client.posts[0][2]
        self.assertEqual(client.posts[0], client.posts[1])
        self.assertEqual(client.posts[0][1]["path"], f"{key}/my sample.raw")
        self.assertEqual(client.posts[0][1]["expected_bytes"], 5)
        self.assertEqual(rsync.call_args.args[0], ["--partial", "--mkpath", "--chmod=u+w", "--", str(source), f"ty@storage:{key}/"])
        self.assertEqual(lines[0]["run_id"], "r1")
        self.assertTrue(source.exists())

    def test_push_skips_a_file_that_was_already_imported(self) -> None:
        source = self.root / "done.raw"
        source.write_bytes(b"1")
        code, rsync, _ = self.push(FakeClient([ARTIFACT]), source)
        self.assertEqual(code, 0)
        rsync.assert_not_called()

    def test_push_sends_the_files_of_a_sciex_run_together(self) -> None:
        run, scan = self.root / "a.wiff", self.root / "a.wiff.scan"
        run.write_bytes(b"12")
        client = FakeClient([])
        code, rsync, lines = self.push(client, run)
        self.assertEqual((code, client.posts), (1, []))
        self.assertIn("a.wiff.scan is missing", lines[0]["error"])
        rsync.assert_not_called()
        scan.write_bytes(b"345")
        for paths in ([self.root], [run, scan], [scan]):
            client = FakeClient([absent(), ARTIFACT])
            code, rsync, lines = self.push(client, *paths)
            self.assertEqual((code, len(lines)), (0, 1))
            payload, key = client.posts[0][1:]
            self.assertEqual((payload["path"], payload["expected_bytes"], payload["expected_files"]), (f"{key}/a.wiff", 5, 2))
            self.assertEqual(rsync.call_args.args[0][-3:], [str(run), str(scan), f"ty@storage:{key}/a.wiff/"])

    def test_folder_push_finds_vendor_folders_and_compressed_files(self) -> None:
        (self.root / "nested" / "one.d").mkdir(parents=True)
        (self.root / "nested" / "one.d" / "analysis.tdf").write_bytes(b"x")
        for name in ("two.mzML.gz", "notes.txt", "archive.tar.gz"):
            (self.root / name).write_bytes(b"x")
        code, _, lines = self.push(FakeClient([ARTIFACT, ARTIFACT]), self.root)
        self.assertEqual(code, 0)
        self.assertEqual({Path(line["file"]).name for line in lines}, {"one.d", "two.mzML.gz"})

    def test_one_failure_does_not_stop_the_others(self) -> None:
        for name in ("a.raw", "b.raw"):
            (self.root / name).write_bytes(b"x")
        code, _, lines = self.push(FakeClient([ApiError(422, "bad"), ARTIFACT]), self.root)
        self.assertEqual(code, 1)
        self.assertIn("bad", lines[0]["error"])
        self.assertEqual(lines[1]["run_id"], "r1")

    def test_unknown_names_list_the_choices(self) -> None:
        with self.assertRaisesRegex(transfer.TransferError, "Projects: Plasma"):
            transfer.resolve_experiment(FakeClient(), "other", "pilot", False)
        with self.assertRaisesRegex(transfer.TransferError, "Pilot"):
            transfer.resolve_experiment(FakeClient(), "plasma", "other", False)
        created = transfer.resolve_experiment(FakeClient(), "plasma", "other", True)
        self.assertEqual(created["name"], "other")

    def test_import_waits_through_proxy_timeouts_and_busy_answers(self) -> None:
        busy = ApiError(409, "This file is being imported", {"retry-after": "5"})
        client = FakeClient([ApiError(504, "timeout"), busy, ARTIFACT])
        self.assertEqual(transfer.request_import(client, {}, "key", sleep=lambda _: None), ARTIFACT)
        with self.assertRaises(ApiError):
            transfer.request_import(FakeClient([ApiError(409, "different file")]), {}, "key", sleep=lambda _: None)

    def test_get_fetches_source_files_of_a_run(self) -> None:
        def item(identifier, role, format_name):
            return {"id": identifier, "run_id": "r1", "role": role, "format": format_name, "state": "ready",
                    "original_filename": "a b." + format_name, "sha256": "0", "bundle_manifest": None}

        found = {
            "runs/r1": {"id": "r1"},
            "runs/r1/artifacts": [item("raw", "source", "RAW"), item("mzml", "derived", "mzML")],
            "artifacts/raw/access": {"rsync_source": "ty@storage:p/raw/a b__1.RAW"},
            "artifacts/mzml/access": {"rsync_source": "ty@storage:p/mzml/a b__1.mzML"},
        }
        for wanted, expected in ((None, "a b.RAW"), ("mzml", "a b.mzML")):
            arguments = Namespace(ids=["r1"], output=self.root / "out", format=wanted, json=True, quiet=True)
            output = io.StringIO()
            with patch.object(transfer, "run_rsync") as rsync, redirect_stdout(output), redirect_stderr(io.StringIO()):
                self.assertEqual(transfer.get(FakeClient(found=found), arguments), 0)
            rsync.assert_called_once()
            self.assertEqual(json.loads(output.getvalue())["file"], str(self.root / "out" / expected))
        found["runs/r1/artifacts"] = [{**item("wiff", "source", "WIFF"), "original_filename": "a.wiff", "bundle_manifest": {"files": []}}]
        found["artifacts/wiff/access"] = {"rsync_source": "ty@storage:p/raw/a__1.wiff"}
        arguments = Namespace(ids=["r1"], output=self.root / "out", format=None, json=True, quiet=True)
        output = io.StringIO()
        with patch.object(transfer, "run_rsync") as rsync, redirect_stdout(output), redirect_stderr(io.StringIO()):
            self.assertEqual(transfer.get(FakeClient(found=found), arguments), 0)
        self.assertEqual(rsync.call_args.args[0][-2], "ty@storage:p/raw/a__1.wiff/")
        self.assertEqual(json.loads(output.getvalue())["file"], str(self.root / "out" / "a.wiff"))

    @unittest.skipUnless(shutil.which("rsync"), "rsync is not installed")
    def test_get_keeps_original_names_and_never_overwrites_other_files(self) -> None:
        library, out = self.root / "library", self.root / "out"
        found: dict = {"projects/p1": {"id": "p1"}, "runs": []}

        def add(run: str, name: str, files: dict[str, bytes]) -> None:
            stored = library / f"{Path(name).stem}__{run}{Path(name).suffix}"
            facts = []
            for relative, content in files.items():
                path = stored / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                facts.append({"path": relative, "sha256": hashlib.sha256(content).hexdigest()})
            folder = list(files) != [""]
            found["runs"].append({"id": run})
            found[f"runs/{run}/artifacts"] = [{
                "id": run, "run_id": run, "role": "source", "state": "ready", "format": Path(name).suffix[1:].upper(),
                "original_filename": name, "sha256": facts[0]["sha256"], "bundle_manifest": {"files": facts} if folder else None,
            }]
            found[f"artifacts/{run}/access"] = {"rsync_source": str(stored)}

        add("r1", "one.raw", {"": b"one"})
        add("r2", "two.d", {"analysis.tdf": b"tdf", "1.m/method": b"method"})
        add("r3", "three.wiff", {"three.wiff": b"wiff", "three.wiff.scan": b"scan"})
        add("r4", "same.raw", {"": b"first"})
        add("r5", "same.raw", {"": b"second"})
        add("r6", "pair.wiff", {"pair.wiff": b"a", "pair.wiff.scan": b"a"})
        add("r7", "pair.wiff", {"pair.wiff": b"b", "pair.wiff.scan": b"b"})

        def get() -> tuple[int, list[dict]]:
            arguments = Namespace(ids=["p1"], output=out, format=None, json=True, quiet=True)
            output = io.StringIO()
            # rsync needs a real file for its messages.
            with open(os.devnull, "w") as messages, redirect_stdout(output), redirect_stderr(messages):
                code = transfer.get(FakeClient(found=found), arguments)
            return code, [json.loads(line) for line in output.getvalue().splitlines()]

        expected = {
            "one.raw": b"one", "two.d/analysis.tdf": b"tdf", "two.d/1.m/method": b"method",
            "three.wiff": b"wiff", "three.wiff.scan": b"scan", "same__r4.raw": b"first", "same__r5.raw": b"second",
            "pair__r6.wiff/pair.wiff": b"a", "pair__r6.wiff/pair.wiff.scan": b"a",
            "pair__r7.wiff/pair.wiff": b"b", "pair__r7.wiff/pair.wiff.scan": b"b",
        }
        # The second round finds the files of the first one.
        for _ in range(2):
            code, lines = get()
            self.assertEqual(code, 0, lines)
            self.assertEqual({str(path.relative_to(out)): path.read_bytes() for path in out.rglob("*") if path.is_file()}, expected)
            self.assertTrue(all(Path(line["file"]).exists() for line in lines))
        (out / "one.raw").write_bytes(b"own")
        (out / "two.d" / "analysis.tdf").write_bytes(b"edited")
        code, lines = get()
        self.assertEqual((code, len([line for line in lines if "in the way" in line.get("error", "")])), (1, 2))
        self.assertEqual((out / "one.raw").read_bytes(), b"own")
        self.assertEqual((out / "two.d" / "analysis.tdf").read_bytes(), b"edited")

    def test_rsync_retries_network_errors_only(self) -> None:
        for codes, calls in (([255, 0], 2), ([1], 1)):
            results = [Namespace(returncode=code) for code in codes]
            with (
                patch.object(transfer.shutil, "which", return_value="rsync"),
                patch.object(transfer.subprocess, "run", side_effect=results) as run,
            ):
                if codes[-1]:
                    with self.assertRaises(transfer.TransferError):
                        transfer.run_rsync([], quiet=True, sleep=lambda _: None)
                else:
                    transfer.run_rsync([], quiet=True, sleep=lambda _: None)
                self.assertEqual(run.call_count, calls)

    def test_login_is_saved_for_the_owner_only(self) -> None:
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root)}):
            os.environ.pop("SPECTARR_URL", None)
            os.environ.pop("SPECTARR_API_KEY", None)
            with self.assertRaisesRegex(transfer.TransferError, "spectarr login"):
                transfer.load_login()
            path = transfer.save_settings(url="https://spectarr.example", token="secret")
            self.assertEqual(transfer.load_login(), ("https://spectarr.example", "secret"))
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
