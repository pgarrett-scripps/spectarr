from __future__ import annotations

import gzip
import tempfile
import threading
import unittest
from pathlib import Path

from mzmlpy import AccessStrategy, Mzml
from mzmlpy.embedded_indexed_gzip import is_embedded_indexed_gzip

from spectarr_converter.models import OutputFormat, ConversionRequest
from spectarr_converter.recipes import Recipe
from spectarr_converter.service import ConversionService, ProcessReport


class FakeRunner:
    def __init__(
        self,
        content: bytes,
        suffix: str = ".mzML",
        return_code: int = 0,
        cancelled: bool = False,
        stderr: str = "",
    ) -> None:
        self.content = content
        self.suffix = suffix
        self.return_code = return_code
        self.cancelled = cancelled
        self.stderr = stderr
        self.recipe: Recipe | None = None

    def run(
        self,
        source: Path,
        output_dir: Path,
        recipe: Recipe,
        source_name: str | None = None,
        cancel_event=None,
        progress=None,
    ) -> ProcessReport:
        self.recipe = recipe
        (output_dir / f"{source.stem}{self.suffix}").write_bytes(self.content)
        return ProcessReport(
            self.return_code,
            "converter output",
            self.stderr,
            ("rawbridge", "convert"),
            "1.2.0",
            self.cancelled,
        )


class ConversionServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source_root = self.root / "sources"
        self.source_root.mkdir()
        self.source = self.source_root / "sample.raw"
        self.source.write_bytes(b"raw")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_rejects_xml_entities_in_plain_and_compressed_output(self):
        content = b'<!DOCTYPE mzML [<!ENTITY injected "unexpected">]><mzML>&injected</mzML>'
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                path = self.root / ('unsafe.mzML.gz' if compressed else 'unsafe.mzML')
                path.write_bytes(gzip.compress(content) if compressed else content)
                with self.assertRaises(ValueError):
                    ConversionService._validate_file(path, OutputFormat.MZML)
                if compressed:
                    with self.assertRaises(ValueError):
                        ConversionService._validate_indexed_mzml(path)

    def test_returns_validated_structured_result(self) -> None:
        runner = FakeRunner(b'<?xml version="1.0"?><mzML></mzML>')
        service = ConversionService(self.root / "scratch", (self.source_root,), runner=runner)
        result = service.convert(ConversionRequest("job-1", str(self.source), "archival-mzml-v1"))
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.outputs[0].format, "mzML")
        output = Path(result.outputs[0].path)
        self.assertTrue(output.name.endswith(".mzML.gz"))
        self.assertTrue(is_embedded_indexed_gzip(output))
        with gzip.open(output, "rb") as stream:
            self.assertEqual(stream.read(), b'<?xml version="1.0"?><mzML></mzML>')
        with Mzml(output, in_memory=False) as reader:
            self.assertEqual(reader.access_strategy, AccessStrategy.EMBEDDED)
        self.assertEqual(len(result.outputs[0].sha256), 64)
        self.assertEqual(result.converter_version, "1.2.0")
        self.assertEqual(result.command, ["rawbridge", "convert"])

    def test_rejects_source_outside_allowlist(self) -> None:
        outside = self.root / "outside.raw"
        outside.write_bytes(b"raw")
        service = ConversionService(self.root / "scratch", (self.source_root,), runner=FakeRunner(b""))
        result = service.convert(ConversionRequest("job-2", str(outside), "archival-mzml-v1"))
        self.assertEqual(result.status, "failed")
        self.assertIn("outside configured storage roots", result.error or "")

    def test_indexes_gzipped_mzml_from_named_presets_without_double_suffix(self) -> None:
        content = b'<?xml version="1.0"?><mzML></mzML>'
        runner = FakeRunner(gzip.compress(content), suffix=".mzML.gz")
        service = ConversionService(self.root / "scratch", (self.source_root,), runner=runner)
        result = service.convert(ConversionRequest("job-gzip", str(self.source), "archival-mzml-v1"))
        self.assertEqual(result.status, "succeeded", result.error)
        output = Path(result.outputs[0].path)
        self.assertEqual(output.name, "sample.mzML.gz")
        self.assertTrue(is_embedded_indexed_gzip(output))
        with gzip.open(output, "rb") as stream:
            self.assertEqual(stream.read(), content)
        self.assertEqual(result.outputs[0].sha256, service._sha256(output))

    def test_rejects_truncated_gzip_output_before_publication(self) -> None:
        content = gzip.compress(b'<?xml version="1.0"?><mzML></mzML>')[:-4]
        service = ConversionService(self.root / "scratch", (self.source_root,),
                                    runner=FakeRunner(content, suffix=".mzML.gz"))
        result = service.convert(ConversionRequest("job-truncated", str(self.source), "archival-mzml-v1"))
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.outputs, [])

    def test_failed_validation_is_not_published_as_output(self) -> None:
        service = ConversionService(
            self.root / "scratch",
            (self.source_root,),
            runner=FakeRunner(b"not xml"),
        )
        result = service.convert(ConversionRequest("job-3", str(self.source), "archival-mzml-v1"))
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.outputs, [])
        self.assertIn("Invalid mzML", result.error or "")

    def test_failed_converter_includes_stderr_in_error(self) -> None:
        service = ConversionService(
            self.root / "scratch",
            (self.source_root,),
            runner=FakeRunner(b"", return_code=1, stderr="invalid filter syntax"),
        )
        result = service.convert(ConversionRequest("job-failed", str(self.source), "archival-mzml-v1"))
        self.assertEqual(result.status, "failed")
        self.assertIn("invalid filter syntax", result.error or "")

    def test_cancellation_is_reported_and_scratch_is_removed(self) -> None:
        cancel = threading.Event()
        cancel.set()
        service = ConversionService(
            self.root / "scratch",
            (self.source_root,),
            runner=FakeRunner(b"", cancelled=True),
        )
        result = service.convert_with_control(
            ConversionRequest("job-cancel", str(self.source), "archival-mzml-v1"),
            cancel,
        )
        self.assertEqual(result.status, "cancelled")
        self.assertIsNone(result.scratch_path)


if __name__ == "__main__":
    unittest.main()
