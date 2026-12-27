from __future__ import annotations

import gzip
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from spectarr_converter.models import ConversionRequest
from spectarr_converter.rawbridge import RawbridgeRunner
from spectarr_converter.recipes import PRESETS, compile_recipe
from spectarr_converter.service import ConversionService


# Behaves like `rawbridge convert` and records what it was given.
FAKE_RAWBRIDGE = r'''#!{python}
import json, os, sys
from pathlib import Path
if sys.argv[1:] == ["--version"]:
    print("rawbridge 0.1.0")
    raise SystemExit(0)
arguments = sys.argv[1:]
source = Path(arguments[1])
report = Path(arguments[arguments.index("--report") + 1])
output = Path(arguments[arguments.index("-o") + 1]) / (source.stem + ".mgf")
content = source.read_bytes() if source.is_file() else b"directory"
output.write_text("BEGIN IONS\nTITLE=" + content.decode() + "\nEND IONS\n")
files = [{{
    "input": {{"path": str(source)}},
    "outputs": [{{"path": str(output), "size_bytes": output.stat().st_size}}],
    "status": "ok",
    "error": None,
    "environment": sorted(os.environ),
}}]
{extra}
report.write_text(json.dumps({{"schema": "msconvert-report/1", "files": files}}))
'''


def definition(output_format="MGF", converter="rawbridge", converter_version=None, **parameters):
    return {
        "name": "test",
        "converter": converter,
        "converter_version": converter_version,
        "output_format": output_format,
        "parameters": parameters,
    }


class RawbridgeRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / "job" / "output"
        self.output.mkdir(parents=True)
        self.source = self.root / "0a1b2c"
        self.source.write_bytes(b"raw")

    def runner(self, extra: str = "") -> RawbridgeRunner:
        binary = self.root / "rawbridge"
        binary.write_text(FAKE_RAWBRIDGE.format(python=sys.executable, extra=extra))
        binary.chmod(0o700)
        return RawbridgeRunner(binary)

    def test_converts_under_the_scientific_name_and_records_provenance(self) -> None:
        report = self.runner().run(self.source, self.output, compile_recipe(definition()), "sample.raw")
        self.assertEqual(report.return_code, 0)
        self.assertEqual([path.name for path in self.output.iterdir()], ["sample.mgf"])
        self.assertEqual(report.tool_version, "0.1.0")
        self.assertRegex(report.execution_identity or "", r"^rawbridge@sha256:[0-9a-f]{64}$")
        self.assertIn("--stripLocationFromSourceFiles", report.command)
        self.assertEqual(report.conversion_report["source_name"], "sample.raw")
        self.assertEqual(report.conversion_report["conversion"]["status"], "ok")
        self.assertEqual(self.source.read_bytes(), b"raw")
        self.assertEqual([path.name for path in self.output.parent.iterdir()], ["output"])

    def test_presents_a_stored_bundle_under_its_scientific_name(self) -> None:
        bundle = self.root / "bundle"
        bundle.mkdir()
        (bundle / "analysis.tdf").write_bytes(b"tdf")
        self.runner().run(bundle, self.output, compile_recipe(definition()), "sample.d")
        self.assertEqual([path.name for path in self.output.iterdir()], ["sample.mgf"])
        self.assertEqual((bundle / "analysis.tdf").read_bytes(), b"tdf")

    def test_opens_the_wiff_file_inside_a_stored_sciex_run(self) -> None:
        run = self.root / "sample__1.wiff"
        run.mkdir()
        for name in ("sample.wiff", "sample.wiff.scan"):
            (run / name).write_bytes(b"x")
        report = self.runner("assert source.is_file() and Path(str(source) + '.scan').is_file()").run(
            run, self.output, compile_recipe(definition()), "sample.wiff"
        )
        self.assertEqual(report.return_code, 0, report.stderr)
        self.assertEqual([path.name for path in self.output.iterdir()], ["sample.mgf"])

    def test_keeps_files_a_reader_creates_out_of_a_stored_bundle(self) -> None:
        bundle = self.root / "sample.d"
        (bundle / "1.m").mkdir(parents=True)
        (bundle / "analysis.tdf").write_bytes(b"tdf")
        (bundle / "1.m" / "method").write_bytes(b"method")
        journal = '(source / "analysis.tdf-journal").write_text("x"); assert (source / "1.m" / "method").is_file()'
        self.runner(journal).run(bundle, self.output, compile_recipe(definition()), "sample.d")
        self.assertEqual(sorted(path.name for path in bundle.iterdir()), ["1.m", "analysis.tdf"])

    def test_detects_a_bundle_that_changes_during_conversion(self) -> None:
        bundle = self.root / "bundle"
        bundle.mkdir()
        (bundle / "analysis.tdf").write_bytes(b"tdf")
        changing = f"Path({str(bundle / 'analysis.tdf')!r}).write_bytes(b'longer')"
        with self.assertRaisesRegex(ValueError, "source directory changed"):
            self.runner(changing).run(bundle, self.output, compile_recipe(definition()), "sample.d")

    def test_stops_a_conversion_that_runs_too_long(self) -> None:
        runner = RawbridgeRunner(self.runner("import time; time.sleep(30)").binary, timeout_seconds=1)
        report = runner.run(self.source, self.output, compile_recipe(definition()), "sample.raw")
        self.assertEqual(report.return_code, 124)
        self.assertIn("did not finish within 1 seconds", report.stderr)

    def test_copies_the_source_when_it_cannot_be_linked(self) -> None:
        with patch("spectarr_converter.rawbridge.os.link", side_effect=OSError):
            self.runner().run(self.source, self.output, compile_recipe(definition()), "sample.raw")
        self.assertIn("raw", (self.output / "sample.mgf").read_text())

    def test_unpacks_gzipped_mgf_for_the_converter(self) -> None:
        self.source.write_bytes(gzip.compress(b"spectra"))
        report = self.runner().run(self.source, self.output, compile_recipe(definition()), "sample.mgf.gz")
        self.assertEqual([path.name for path in self.output.iterdir()], ["sample.mgf"])
        self.assertIn("TITLE=spectra", (self.output / "sample.mgf").read_text())
        self.assertEqual(report.conversion_report["source_name"], "sample.mgf.gz")

    def test_does_not_pass_spectarr_secrets_to_the_converter(self) -> None:
        with patch.dict(os.environ, {"SPECTARR_WORKER_TOKEN": "secret", "SPECTARR_SECRET_KEY": "secret"}):
            report = self.runner().run(self.source, self.output, compile_recipe(definition()), "sample.raw")
        names = report.conversion_report["conversion"]["environment"]
        self.assertFalse([name for name in names if name.startswith("SPECTARR")])

    def test_rejects_names_that_are_not_plain_filenames(self) -> None:
        for name in ("../sample.raw", "a/b.raw", "a\\b.raw", ".."):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "plain filename"):
                self.runner().run(self.source, self.output, compile_recipe(definition()), name)

    def test_version_mismatch_stops_before_conversion(self) -> None:
        recipe = compile_recipe(definition(converter_version="99.0.0"))
        with self.assertRaisesRegex(ValueError, "requires rawbridge 99.0.0"):
            self.runner().run(self.source, self.output, recipe, "sample.raw")
        self.assertEqual(list(self.output.iterdir()), [])

    def test_rejects_reports_that_do_not_describe_one_good_output(self) -> None:
        cases = {
            "files.append(files[0])": "exactly one source",
            'files[0]["status"] = "error"': "successful conversion",
            'files[0]["outputs"] = []': "output file",
            'files[0]["outputs"][0]["size_bytes"] += 1': "does not match",
            'files[0]["outputs"][0]["path"] = str(source)': "outside the job directory",
            "raise SystemExit(0)": "did not write",
        }
        for extra, message in cases.items():
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, message):
                self.runner(extra).run(self.source, self.output, compile_recipe(definition()), "sample.raw")

    def test_detects_a_source_that_changes_during_conversion(self) -> None:
        changing = f"Path({str(self.source)!r}).write_bytes(b'new')"
        with self.assertRaisesRegex(ValueError, "source file changed"):
            self.runner(changing).run(self.source, self.output, compile_recipe(definition()), "sample.raw")

    def test_failure_returns_the_converter_message(self) -> None:
        failing = 'print("unreadable file", file=sys.stderr); raise SystemExit(1)'
        report = self.runner(failing).run(self.source, self.output, compile_recipe(definition()), "sample.raw")
        self.assertEqual(report.return_code, 1)
        self.assertIn("unreadable file", report.stderr)

    def test_missing_binary_is_explained(self) -> None:
        with self.assertRaisesRegex(ValueError, "SPECTARR_RAWBRIDGE_BINARY"):
            RawbridgeRunner(self.root / "missing").run(self.source, self.output, compile_recipe(definition()))

    def test_process_output_is_bounded(self) -> None:
        for stream, amount, expected in (
            ("stdout", 8 * 1024 * 1024, "stdout exceeded"),
            ("stderr", 1024 * 1024, "stderr line exceeded"),
        ):
            code = f"import sys, time\nsys.{stream}.write('x' * {amount})\nsys.{stream}.flush()\ntime.sleep(30)\n"
            started = time.monotonic()
            with self.subTest(stream=stream), self.assertRaisesRegex(RuntimeError, expected):
                RawbridgeRunner._execute([sys.executable, "-c", code], None)
            self.assertLess(time.monotonic() - started, 10)

    def test_cancellation_and_deadline_stop_the_process(self) -> None:
        command = [sys.executable, "-c", "import time; time.sleep(30)"]
        cancelled = threading.Event()
        timer = threading.Timer(0.2, cancelled.set)
        timer.start()
        self.addCleanup(timer.cancel)
        result = RawbridgeRunner._execute(command, cancelled)
        self.assertTrue(result.cancelled)
        self.assertNotEqual(result.return_code, 0)
        self.assertEqual(RawbridgeRunner._execute(command, None, deadline=0.2).return_code, 124)


@unittest.skipUnless(os.getenv("SPECTARR_RAWBRIDGE_TEST_BINARY"), "Set a rawbridge binary for real conversions")
class RawbridgeIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sources = self.root / "sources"
        self.sources.mkdir()
        self.source = self.sources / "0a1b2c"
        self.source.write_text(
            "BEGIN IONS\nTITLE=one\nPEPMASS=500.25 1000\nCHARGE=2+\nRTINSECONDS=60\n"
            "100.0 10\n200.0 20\n300.0 5\nEND IONS\n"
        )
        self.service = ConversionService(
            self.root / "scratch",
            (self.sources,),
            runner=RawbridgeRunner(Path(os.environ["SPECTARR_RAWBRIDGE_TEST_BINARY"])),
        )

    def convert(self, job_id: str, recipe: dict):
        return self.service.convert(
            ConversionRequest(job_id, str(self.source), "test", source_name="sample.mgf", recipe_definition=recipe)
        )

    def test_every_output_format_is_valid(self) -> None:
        for output_format in ("mzML", "mzXML", "MGF", "MS2"):
            with self.subTest(output_format=output_format):
                result = self.convert(f"format-{output_format}", definition(output_format))
                self.assertEqual(result.status, "succeeded", result.error)
                self.assertTrue(Path(result.outputs[0].path).name.startswith("sample."))
                stats = result.converter_report["conversion"]["stats"]
                self.assertEqual(stats["spectra"]["total"], 1)
                json.dumps(result.to_dict())

    def test_every_preset_and_filter_is_accepted(self) -> None:
        for name, preset in PRESETS.items():
            if name in {"biosaur", "blitzff"}:
                continue  # These keep MS1 only, and MGF has none.
            with self.subTest(preset=name):
                result = self.convert(f"preset-{name}", definition(preset.output_format.value, preset=name))
                self.assertEqual(result.status, "succeeded", result.error)
        for index, threshold_type in enumerate(("count", "absolute", "relative")):
            item = {"kind": "threshold", "threshold_type": threshold_type, "value": 1}
            with self.subTest(threshold=threshold_type):
                result = self.convert(f"threshold-{index}", definition("mzML", filters=[item]))
                self.assertEqual(result.status, "succeeded", result.error)

    def test_an_unreadable_source_fails_without_an_output(self) -> None:
        self.source.write_bytes(b"not a spectrum file")
        request = ConversionRequest(
            "broken", str(self.source), "test", source_name="broken.raw", recipe_definition=definition("mzML")
        )
        result = self.service.convert(request)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.outputs, [])
        self.assertIn("rawbridge exited with status 1", result.error or "")


if __name__ == "__main__":
    unittest.main()
