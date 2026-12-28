from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from spectarr_agent import library_mount, link, transfer

RUNS = {"r1": ("e1", "A.d"), "r2": ("e1", "B.raw"), "r3": ("e2", "C.raw")}


@unittest.skipUnless(os.name == "posix", "Links need Linux or macOS")
class LinkTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        environment = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config")})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("SPECTARR_LIBRARY", None)
        self.library, self.directory = self.root / "library", self.root / "data"
        self.runs = [self.run_entry(run, *details) for run, details in RUNS.items()]
        for run in self.runs:
            self.fill(self.target(run["id"]))
        self.publish()

    def run_entry(self, run: str, experiment: str, name: str) -> dict:
        stem, suffix = name.split(".")
        artifact = {
            "role": "source", "original_filename": name, "is_directory": suffix in {"d", "wiff"}, "format": suffix.upper(),
            "library_path": f"lab__p1/raw/{stem}__unassigned__{run}.{suffix}",
        }
        return {"id": run, "name": stem, "experiment_id": experiment, "artifacts": [artifact, {"role": "derived"}]}

    def target(self, run: str) -> Path:
        found = next(item for item in self.runs if item["id"] == run)
        return self.library / found["artifacts"][0]["library_path"]

    def fill(self, path: Path) -> None:
        if path.suffix == ".d":
            (path / "579.m").mkdir(parents=True)
            (path / "579.m" / "method").write_bytes(b"method")
            path = path / "analysis.tdf"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"spectra")

    def publish(self) -> None:
        catalog = {"schema": link.LIBRARY_SCHEMA, "projects": [
            {"id": "p1", "name": "Lab", "manifest": "lab__p1/spectarr-project.json"},
        ]}
        manifest = {
            "schema": link.LIBRARY_SCHEMA, "runs": self.runs,
            "experiments": [{"id": "e1", "name": "DIA 15 min"}, {"id": "e2", "name": "Other"}],
        }
        (self.library / link.CATALOG).write_text(json.dumps(catalog))
        (self.library / "lab__p1" / "spectarr-project.json").write_text(json.dumps(manifest))

    def link(self, *options: str, library: Path | None = None) -> tuple[int, dict[str, str], str]:
        command = ["spectarr", "link", "lab", str(self.directory), "--json", *options]
        if library != Path():
            command += ["--library", str(library or self.library)]
        output, errors = io.StringIO(), io.StringIO()
        with patch("sys.argv", command), redirect_stdout(output), redirect_stderr(errors):
            code = transfer.main()
        lines = [json.loads(line) for line in output.getvalue().splitlines()]
        return code, {Path(line["link"]).name: line.get("error") or line["action"] for line in lines}, errors.getvalue()

    def names(self) -> list[str]:
        return sorted(path.name for path in self.directory.iterdir() if path.name != link.RECORD)

    def test_links_have_the_original_names_and_can_be_made_again(self) -> None:
        self.directory.mkdir()
        (self.directory / "A.d.quant").write_text("mine")
        code, actions, errors = self.link("--experiment", "dia 15 min")
        self.assertEqual((code, actions), (0, {"A.d": "linked", "B.raw": "linked"}))
        self.assertIn("write access", errors)
        self.assertEqual(self.names(), ["A.d", "A.d.quant", "B.raw"])
        self.assertEqual(os.readlink(self.directory / "A.d"), str(self.target("r1")))
        self.assertEqual((self.directory / "A.d" / "analysis.tdf").read_bytes(), b"spectra")
        self.assertEqual(self.link()[1], {"A.d": "unchanged", "B.raw": "unchanged", "C.raw": "linked"})

    def test_a_sciex_run_is_linked_as_its_files_side_by_side(self) -> None:
        self.runs = [self.run_entry("r4", "e1", "S.wiff")]
        self.target("r4").mkdir()
        for name in ("S.wiff", "S.wiff.scan"):
            (self.target("r4") / name).write_text(name)
        self.publish()
        self.assertEqual(self.link()[1], {"S.wiff": "linked", "S.wiff.scan": "linked"})
        self.assertEqual((self.directory / "S.wiff.scan").read_text(), "S.wiff.scan")
        self.assertEqual(set(self.link()[1].values()), {"unchanged"})

    def test_library_is_remembered_without_losing_the_login(self) -> None:
        transfer.save_settings(url="https://spectarr.example", token="secret")
        self.assertEqual(self.link()[0], 0)
        self.assertEqual(link.find_library(None), self.library)
        self.assertEqual(transfer.load_settings()["token"], "secret")

    def fake_programs(self, **scripts: str) -> Path:
        """Put stand-ins for sshfs and systemd first on PATH. Connecting copies the library, and disconnecting empties the folder."""
        programs = self.root / "bin"
        programs.mkdir()
        unit = self.root / "config" / "systemd" / "user" / library_mount.SERVICE
        scripts = {
            "sshfs": f'[ "$1" = -f ] && shift\ncp -r "{self.library}/." "$2"',
            "fusermount3": '[ ! -d "$2" ] || rm -rf "$2"/*',
            "systemctl": f'[ "$2" != restart ] || eval "$(sed -n "s/^ExecStart=//p" "{unit}")"',
        } | scripts
        for name, text in scripts.items():
            (programs / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.root}/calls"\n{text}\n')
            (programs / name).chmod(0o755)
        environment = {
            "PATH": f"{programs}:{os.environ['PATH']}", "XDG_DATA_HOME": str(self.root / "my data"),
            "SPECTARR_URL": "https://spectarr.example", "SPECTARR_API_KEY": "secret",
        }
        change = patch.dict(os.environ, environment)
        change.start()
        self.addCleanup(change.stop)
        return unit

    def link_without_library(self, source: str | None = "lab@storage.example:") -> tuple[int, dict[str, str], str]:
        with patch.object(transfer.Client, "get", return_value={"rsync_library": source}):
            return self.link(library=Path())

    def test_the_library_is_connected_by_itself_and_stays_connected(self) -> None:
        unit = self.fake_programs()
        transfer.save_settings(library="/nonexistent")
        code, actions, errors = self.link_without_library()
        self.assertEqual((code, set(actions.values())), (0, {"linked"}), errors)
        folder = library_mount.mount_point()
        self.assertTrue(os.readlink(self.directory / "B.raw").startswith(str(folder)))
        self.assertEqual(transfer.load_settings()["library"], str(folder))
        self.assertIn(f'"-f" "lab@storage.example:" "{folder}" "-o" "ro,', unit.read_text())
        calls = (self.root / "calls").read_text()
        self.assertIn(f"systemctl --user enable {library_mount.SERVICE}", calls)
        self.assertEqual(set(self.link_without_library()[1].values()), {"unchanged"})
        self.assertEqual((self.root / "calls").read_text(), calls)

    def test_the_library_is_connected_without_systemd(self) -> None:
        unit = self.fake_programs(systemctl="exit 1")
        code, _, errors = self.link_without_library()
        self.assertEqual(code, 0, errors)
        self.assertIn("after a restart", errors)
        self.assertFalse(unit.exists())

    def test_a_failed_connection_says_why(self) -> None:
        unit = self.fake_programs(sshfs="echo 'Permission denied (publickey)' >&2; exit 1")
        self.assertIn("Permission denied (publickey)", self.link_without_library()[2])
        for source in (None, "rsync://storage.example/library", "-oProxyCommand=x:"):
            self.assertIn("no SSH address", self.link_without_library(source)[2])
        with patch.object(library_mount.shutil, "which", return_value=None):
            self.assertIn("Install sshfs", self.link_without_library()[2])
        self.assertFalse(unit.exists() or self.directory.exists())

    def test_dry_run_changes_nothing(self) -> None:
        self.assertEqual(self.link("--dry-run")[1]["A.d"], "linked")
        self.assertFalse(self.directory.exists())
        self.assertFalse(transfer.config_path().exists())
        self.fill(self.directory / "A.d")
        self.assertEqual(self.link("--dry-run", "--replace-verified")[1]["A.d"], "replaced")
        self.assertFalse((self.directory / "A.d").is_symlink())
        self.assertEqual(self.names(), ["A.d"])

    def test_renamed_library_files_and_a_moved_mount_are_repaired(self) -> None:
        self.link()
        renamed = self.target("r1").with_name("A__sample__r1.d")
        self.target("r1").rename(renamed)
        self.runs[0]["artifacts"][0]["library_path"] = renamed.relative_to(self.library).as_posix()
        self.publish()
        self.assertEqual(self.link()[1], {"A.d": "repaired", "B.raw": "unchanged", "C.raw": "unchanged"})
        self.assertEqual(os.readlink(self.directory / "A.d"), str(renamed))
        moved = self.root / "elsewhere"
        self.library.rename(moved)
        self.assertEqual(set(self.link(library=moved)[1].values()), {"repaired"})
        self.assertTrue((self.directory / "A.d" / "analysis.tdf").is_file())

    def test_a_link_never_changes_to_another_run(self) -> None:
        self.link()
        self.runs[0] = self.run_entry("r9", "e1", "A.d")
        self.fill(self.target("r9"))
        self.publish()
        code, actions, _ = self.link()
        self.assertEqual(code, 1)
        self.assertIn("another run (r1)", actions["A.d"])
        self.assertTrue(os.readlink(self.directory / "A.d").endswith("r1.d"))

    def test_links_and_real_files_of_the_user_stay(self) -> None:
        self.fill(self.directory / "A.d")
        (self.root / "mine.raw").write_bytes(b"spectra")
        (self.directory / "B.raw").symlink_to(self.root / "mine.raw")
        code, actions, _ = self.link()
        self.assertEqual(code, 1)
        self.assertIn("real folder", actions["A.d"])
        self.assertIn("did not make this link", actions["B.raw"])
        self.assertEqual(actions["C.raw"], "linked")
        self.assertIn("did not make this link", self.link("--replace-verified")[1]["B.raw"])
        self.assertEqual(os.readlink(self.directory / "B.raw"), str(self.root / "mine.raw"))

    def test_verified_copies_are_replaced(self) -> None:
        self.fill(self.directory / "A.d")
        self.fill(self.directory / "B.raw")
        (self.directory / "A.d" / "579.m").chmod(0o555)
        code, actions, _ = self.link("--replace-verified")
        self.assertEqual((code, actions), (0, {"A.d": "replaced", "B.raw": "replaced", "C.raw": "linked"}))
        self.assertEqual(self.names(), ["A.d", "B.raw", "C.raw"])
        self.assertTrue(all((self.directory / name).is_symlink() for name in self.names()))
        self.assertEqual((self.target("r1") / "579.m" / "method").read_bytes(), b"method")
        self.assertEqual(self.link()[1]["A.d"], "unchanged")

    def test_a_copy_that_differs_is_kept(self) -> None:
        def add(path: Path) -> None:
            (path / "results.csv").write_text("only copy")

        def remove(path: Path) -> None:
            (path / "579.m" / "method").unlink()

        def resize(path: Path) -> None:
            (path / "analysis.tdf").write_bytes(b"more spectra")

        def alter(path: Path) -> None:
            (path / "analysis.tdf").write_bytes(b"SPECTRA")

        def redirect(path: Path) -> None:
            (path / "outside").symlink_to(self.root)

        cases = {
            "only here: results.csv": add, "only in the library: 579.m/method": remove,
            "different size: analysis.tdf": resize, "Different SHA-256: analysis.tdf": alter, "is a link": redirect,
        }
        for number, (message, change) in enumerate(cases.items()):
            with self.subTest(message):
                self.directory = self.root / f"data{number}"
                copy = self.directory / "A.d"
                self.fill(copy)
                change(copy)
                before = sorted(copy.rglob("*"))
                code, actions, _ = self.link("--replace-verified")
                self.assertEqual(code, 1)
                self.assertIn(message, actions["A.d"])
                self.assertFalse(copy.is_symlink())
                self.assertEqual(sorted(copy.rglob("*")), before)

    def test_a_copy_is_put_back_when_the_swap_fails(self) -> None:
        copy = self.directory / "A.d"
        self.fill(copy)
        verify = link.verify_copy

        def change_afterwards(path: Path, target: Path) -> link.Files:
            files = verify(path, target)
            (path / "late.txt").write_text("new")
            return files

        with patch.object(link, "verify_copy", change_afterwards):
            self.assertIn("changed while", self.link("--replace-verified")[1]["A.d"])
        self.assertEqual((copy / "late.txt").read_text(), "new")
        (copy / "late.txt").unlink()
        with patch.object(Path, "symlink_to", side_effect=OSError("no links here")):
            self.assertIn("no links here", self.link("--replace-verified")[1]["A.d"])
        self.assertEqual((copy / "analysis.tdf").read_bytes(), b"spectra")
        self.assertFalse((self.directory / ".A.d.spectarr-old").exists())

    def test_leftovers_of_an_interrupted_replacement_are_reported(self) -> None:
        self.fill(self.directory / ".A.d.spectarr-old")
        self.assertIn("interrupted", self.link("--replace-verified")[1]["A.d"])
        self.assertFalse((self.directory / "A.d").exists())

    def test_nothing_changes_when_the_request_cannot_work(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        self.assertIn("not mounted", self.link(library=empty)[2])
        self.assertIn("There is: DIA 15 min, Other", self.link("--experiment", "none")[2])
        for name, message in (("B.raw", "Two runs"), ("../x.raw", "unsafe")):
            self.runs[2]["artifacts"][0]["original_filename"] = name
            self.publish()
            code, actions, errors = self.link()
            self.assertEqual((code, actions), (1, {}))
            self.assertIn(message, errors)
        self.assertFalse(self.directory.exists())
        self.runs.pop()
        self.publish()
        self.directory = self.library / "lab__p1" / "links"
        self.assertIn("outside the library", self.link()[2])
        self.assertFalse(self.directory.exists())

    def test_a_missing_library_file_is_reported(self) -> None:
        self.target("r2").unlink()
        code, actions, _ = self.link()
        self.assertEqual((code, actions["A.d"]), (1, "linked"))
        self.assertIn("Missing from the library", actions["B.raw"])
        self.assertFalse(os.path.lexists(self.directory / "B.raw"))


if __name__ == "__main__":
    unittest.main()
