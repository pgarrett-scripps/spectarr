from __future__ import annotations

import gzip
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_reader_upgrade import mzml_fixture

from spectarr_extractor.mgf_spectra import MgfReader
from spectarr_extractor.mzml_index import MzmlIndexFooter
from spectarr_extractor.providers.mgf import MgfProvider
from spectarr_extractor.spectra import (
    SpectrumAccessError,
    SpxtacularSpectrumSource,
    _spxtacular_reader,
)
from spectarr_extractor.spectrum_server import (
    process_catalog_request,
    process_spectrum_request,
)
from spectarr_extractor.unpacked import UnpackedFiles


def payload(scan: int) -> dict:
    return {
        "schema": "spxtacular.spectrum",
        "schema_version": 1,
        "kind": "msn_spectrum",
        "arrays": {
            "mz": [100.0],
            "intensity": [float(scan)],
            "charge": None,
            "im": None,
            "iso_score": None,
        },
        "metadata": {"scan_number": scan, "native_id": f"scan={scan}"},
    }


class FakeSpectrum:
    def __init__(self, scan: int) -> None:
        self.scan_number = scan
        self.ms_level = 1 if scan % 2 else 2
        self.native_id = f"scan={scan}"
        self.rt = float(scan * 10)
        self.total_ion_current = float(scan * 100)
        self.precursors = (
            [SimpleNamespace(mz=400.0 + scan, charge=2)] if self.ms_level == 2 else []
        )
        self.mz = [100.0, 200.0]

    def to_dict(self) -> dict:
        return payload(self.scan_number)


class FakeLookup:
    def __init__(self, spectra: list[FakeSpectrum]) -> None:
        self.spectra = spectra
        self.lookups: list[int | str] = []

    def __iter__(self):
        return iter(self.spectra)

    def __getitem__(self, key: int | str) -> FakeSpectrum:
        self.lookups.append(key)
        if isinstance(key, int):
            return self.spectra[key]
        for spectrum in self.spectra:
            if spectrum.native_id == key:
                return spectrum
        raise KeyError(key)


class FakeReader:
    def __init__(self, _path: Path) -> None:
        self.ms1 = FakeLookup([FakeSpectrum(1), FakeSpectrum(3)])
        self.ms2 = FakeLookup([FakeSpectrum(2), FakeSpectrum(4)])

    def __enter__(self):
        return self

    def __exit__(self, *args: object) -> None:
        return None


class SpectrumSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "sample.mgf").write_text("fixture")
        self.source = SpxtacularSpectrumSource(self.root, FakeReader)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_selects_by_level_and_zero_based_position(self) -> None:
        result = self.source.read("sample.mgf", ms_level=2, index=1)
        self.assertEqual(result["metadata"]["scan_number"], 4)

    def test_selects_by_scan_number_or_native_id(self) -> None:
        by_scan = self.source.read("sample.mgf", ms_level=1, scan_number=3)
        by_native_id = self.source.read("sample.mgf", ms_level=2, native_id="scan=2")
        self.assertEqual(by_scan["metadata"]["scan_number"], 3)
        self.assertEqual(by_native_id["metadata"]["scan_number"], 2)

    def test_native_id_uses_random_access_lookup(self) -> None:
        reader = FakeReader(self.root / "sample.mgf")
        source = SpxtacularSpectrumSource(self.root, lambda _path: reader)

        result = source.read("sample.mgf", ms_level=2, native_id="scan=4")

        self.assertEqual(result["metadata"]["scan_number"], 4)
        self.assertEqual(reader.ms2.lookups, ["scan=4"])

    def test_browses_cached_spectrum_summaries_and_finds_nearest_rt(self) -> None:
        page = self.source.browse("sample.mgf", ms_level=2, limit=10)
        nearest = self.source.browse(
            "sample.mgf", ms_level=2, limit=10, rt_seconds=39.0
        )

        self.assertEqual(page["total"], 2)
        self.assertEqual(page["items"][0]["scan_number"], 2)
        self.assertEqual(page["items"][0]["peak_count"], 2)
        self.assertEqual(nearest["match_index"], 1)
        self.assertEqual(nearest["items"][1]["scan_number"], 4)

    def test_catalog_is_reused_for_unchanged_source(self) -> None:
        calls = 0

        def reader(path: Path) -> FakeReader:
            nonlocal calls
            calls += 1
            return FakeReader(path)

        source = SpxtacularSpectrumSource(self.root, reader)
        source.browse("sample.mgf", ms_level=2)
        source.browse("sample.mgf", ms_level=2, precursor_mz=404.0)

        self.assertEqual(calls, 1)

    def test_rejects_path_escape(self) -> None:
        with self.assertRaisesRegex(SpectrumAccessError, "escapes") as raised:
            self.source.read("../outside.mgf", ms_level=2, index=0)
        self.assertEqual(raised.exception.status, 403)

    def test_reports_missing_spectrum(self) -> None:
        with self.assertRaisesRegex(
            SpectrumAccessError, "No matching spectrum"
        ) as raised:
            self.source.read("sample.mgf", ms_level=2, index=5)
        self.assertEqual(raised.exception.status, 404)

    def test_requires_exactly_one_selector(self) -> None:
        with self.assertRaisesRegex(SpectrumAccessError, "Exactly one"):
            self.source.read("sample.mgf", ms_level=2)
        with self.assertRaisesRegex(SpectrumAccessError, "Exactly one"):
            self.source.read("sample.mgf", ms_level=2, index=0, scan_number=2)

    def test_default_spxtacular_reader_requests_auto_disk_backed_mzml(self) -> None:
        calls = []

        def reader(path: Path, **kwargs: object) -> object:
            calls.append((path, kwargs))
            return object()

        with patch.dict("sys.modules", {"spxtacular": SimpleNamespace(Reader=reader)}):
            result = _spxtacular_reader(self.root / "sample.mgf")

        self.assertIsNotNone(result)
        self.assertEqual(
            calls,
            [
                (
                    self.root / "sample.mgf",
                    {"mzml_gzip_mode": "auto", "mzml_in_memory": False},
                )
            ],
        )

    def test_changed_source_gets_a_new_reader_and_old_ones_are_closed(self) -> None:
        opened: list[ClosingReader] = []

        def factory(path: Path) -> ClosingReader:
            opened.append(ClosingReader(path))
            return opened[-1]

        source = SpxtacularSpectrumSource(self.root, factory, maximum_open_readers=1)
        source.read("sample.mgf", ms_level=2, index=0)
        source.read("sample.mgf", ms_level=2, index=1)
        self.assertEqual(len(opened), 1)
        (self.root / "sample.mgf").write_text("changed fixture")
        source.read("sample.mgf", ms_level=2, index=0)
        self.assertEqual([reader.closed for reader in opened], [True, False])

    def test_failed_reader_is_not_reused(self) -> None:
        opened: list[ClosingReader] = []

        def factory(path: Path) -> ClosingReader:
            opened.append(ClosingReader(path))
            if len(opened) == 1:
                opened[0].ms2 = BrokenLookup()  # type: ignore[assignment]
            return opened[-1]

        source = SpxtacularSpectrumSource(self.root, factory)
        with self.assertRaises(SpectrumAccessError) as raised:
            source.read("sample.mgf", ms_level=2, native_id="scan=2")
        self.assertEqual(raised.exception.status, 422)
        self.assertTrue(opened[0].closed)
        source.read("sample.mgf", ms_level=2, native_id="scan=2")
        self.assertEqual(len(opened), 2)


class ClosingReader(FakeReader):
    closed = False

    def __exit__(self, *args: object) -> None:
        self.closed = True


class BrokenLookup:
    def __getitem__(self, _key: int | str) -> object:
        raise RuntimeError("damaged block")


MGF = (
    "COM=demo\n"
    "BEGIN IONS\nTITLE=one\nPEPMASS=500.2 100\nCHARGE=2+\nRTINSECONDS=60\n100.0 10\n200.0 30\nEND IONS\n"
    "BEGIN IONS\nTITLE=two scan=7\nPEPMASS=600.2\n150.0 5\nEND IONS\n"
    "BEGIN IONS\nTITLE=one\n120.0 8\nEND IONS\n"
)


class MgfTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_gzipped_mgf_without_mgf_in_its_name_uses_the_declared_format(self) -> None:
        (self.root / "stored.gz").write_bytes(gzip.compress(MGF.encode()))
        source = SpxtacularSpectrumSource(self.root)
        result = source.read(
            "stored.gz", ms_level=2, native_id="two scan=7", source_format="MGF"
        )
        self.assertEqual(result["arrays"]["mz"], [150.0])
        self.assertEqual(result["metadata"]["precursors"][0]["precursor_mz"], 600.2)
        page = source.browse("stored.gz", ms_level=2, source_format="MGF")
        self.assertEqual(page["total"], 3)
        self.assertEqual([path.name for path in self.root.iterdir()], ["stored.gz"])

    def test_positions_and_titles_agree_with_the_provider(self) -> None:
        path = self.root / "sample.mgf"
        path.write_text(MGF)
        observations: list = []
        MgfProvider().extract(path, on_spectrum=observations.append)
        source = SpxtacularSpectrumSource(self.root)
        for index, observation in enumerate(observations):
            metadata = source.read("sample.mgf", ms_level=2, index=index)["metadata"]
            self.assertEqual(metadata["native_id"], observation.native_id)
            self.assertEqual(metadata["scan_number"], observation.scan_number)
            self.assertEqual(metadata["rt"], observation.retention_time_seconds)
        with self.assertRaises(SpectrumAccessError) as raised:
            source.read("sample.mgf", ms_level=1, index=0)
        self.assertEqual(raised.exception.status, 404)

    def test_every_chunk_size_finds_the_spectra_the_provider_finds(self) -> None:
        text = (
            "COM=demo\n\nBEGIN IONS\nTITLE=one \nPEPMASS=500.2\n100.0 10\nEND IONS\n"
            "  begin ions\ntitle=two\n150.0 5\n160.0 6\nend ions  \n"
            "BEGIN IONS\nTITLE=not BEGIN IONS\n120.0 8\nEND IONS\n"
            "BEGIN IONS\nTITLE=one\n130.0 9\nEND IONS\n"
            "BEGIN IONS\nTITLE=last\n140.0 1\n141.0 2"
        )
        for ending in ("\n", "\r\n"):
            content = text.replace("\n", ending).encode()
            path = self.root / "sample.mgf"
            path.write_bytes(content)
            observations: list = []
            MgfProvider().extract(path, on_spectrum=observations.append)
            expected = [(item.native_id, item.peak_count) for item in observations]
            self.assertEqual(len(expected), 5)
            for size in (1, 2, 7, 50, len(content)):
                with self.subTest(ending=ending, size=size):
                    chunks = (content[start : start + size] for start in range(0, len(content), size))
                    with MgfReader(path, chunks) as reader:
                        found = [(item.native_id, len(item.mz)) for item in reader.ms2]
                        self.assertEqual(found, expected)
                        self.assertEqual(list(reader.ms2["one"].mz), [100.0])
                        self.assertEqual(list(reader.ms2[3].mz), [130.0])

    def test_unpacks_only_as_far_as_the_requested_spectrum(self) -> None:
        packed = self.root / "sample.mgf.gz"
        packed.write_bytes(gzip.compress(MGF.encode()))
        cache = UnpackedFiles(self.root / "cache", minimum_free_bytes=0)
        with patch("spectarr_extractor.unpacked.CHUNK_BYTES", 40):
            with MgfReader(*cache.unpack(packed, ".MGF")) as reader:
                self.assertEqual(list(reader.ms2[0].mz), [100.0, 200.0])
                self.assertEqual(len(reader.ms2.spans), 1)
                self.assertIsNone(cache.cached(packed, ".MGF"))
            self.assertEqual(list(cache.root.iterdir()), [])
            with MgfReader(*cache.unpack(packed, ".MGF")) as reader:
                self.assertEqual(list(reader.ms2["two scan=7"].mz), [150.0])
                with self.assertRaises(KeyError):
                    reader.ms2["missing"]
                self.assertEqual(list(reader.ms2[2].mz), [120.0])
        cached = cache.cached(packed, ".MGF")
        assert cached is not None
        self.assertEqual(cached.read_text(), MGF)


def mzml_with(count: int, declared: int | None = None) -> str:
    """The one-spectrum fixture with more spectra: scan=1 is MS1, scan=2 is MS2 and so on."""
    head, rest = mzml_fixture().split("<spectrum ", 1)
    record, tail = rest.split("</spectrum>", 1)
    records = "".join(
        "<spectrum "
        + record.replace("scan=42", f"scan={number}")
        .replace('index="0"', f'index="{number - 1}"')
        .replace('"MS:1000511" value="2"', f'"MS:1000511" value="{number}"')
        + "</spectrum>\n"
        for number in range(1, count + 1)
    )
    return head.replace('count="1"', f'count="{declared or count}"') + records + tail


class MzmlIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    @staticmethod
    def footer(text: str, size: int = 64) -> bytes:
        builder = MzmlIndexFooter()
        content = text.encode()
        for start in range(0, len(content), size):
            builder.feed(content[start : start + size])
        return builder.finish()

    def test_offsets_point_at_each_spectrum_for_every_chunk_size(self) -> None:
        text = mzml_with(3)
        for size in (1, 5, 64, len(text)):
            with self.subTest(size=size):
                offsets = re.findall(r'idRef="([^"]+)">(\d+)<', self.footer(text, size).decode())
                self.assertEqual(len(offsets), 3)
                for identifier, offset in offsets:
                    self.assertTrue(text[int(offset) :].startswith(f'<spectrum id="{identifier}"'))

    def test_adds_nothing_when_the_records_cannot_be_trusted(self) -> None:
        self.assertEqual(self.footer(mzml_with(2, declared=3)), b"")
        self.assertEqual(self.footer(mzml_with(2).replace("scan=2", "scan=1")), b"")
        self.assertEqual(self.footer(mzml_with(2) + "<indexListOffset>5</indexListOffset>"), b"")

    def test_an_unpacked_file_opens_with_the_added_index(self) -> None:
        packed = self.root / "sample.mzML.gz"
        packed.write_bytes(gzip.compress(mzml_with(3).encode()))
        source = SpxtacularSpectrumSource(self.root)
        for level in (1, 2, 3):
            with self.subTest(level=level):
                native_id = f"controllerType=0 controllerNumber=1 scan={level}"
                result = source.read("sample.mzML.gz", ms_level=level, native_id=native_id)
                self.assertEqual(result["metadata"]["scan_number"], level)
                self.assertEqual(result["arrays"]["mz"], [100.0, 200.0])
                self.assertEqual(source.browse("sample.mzML.gz", ms_level=level)["total"], 1)
        assert source.unpacked is not None
        (copy,) = source.unpacked.root.iterdir()
        self.assertIn(b"<indexListOffset>", copy.read_bytes())


class UnpackedFilesTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def packed(self, name: str, content: bytes) -> Path:
        path = self.root / name
        path.write_bytes(gzip.compress(content))
        return path

    def test_reuses_copies_and_drops_the_least_recently_used(self) -> None:
        cache = UnpackedFiles(self.root / "cache", maximum_bytes=25, minimum_free_bytes=0)
        first = cache.path(self.packed("a.gz", b"a" * 10), ".mzML")
        os.utime(first, ns=(1, 1))
        second = cache.path(self.packed("b.gz", b"b" * 10), ".mzML")
        os.utime(second, ns=(2, 2))
        self.assertEqual(cache.path(self.root / "a.gz", ".mzML"), first)
        third = cache.path(self.packed("c.gz", b"c" * 10), ".mzML")
        self.assertEqual({first, third}, set((self.root / "cache").iterdir()))

    def test_damaged_or_oversized_files_leave_nothing_behind(self) -> None:
        source = self.packed("a.gz", os.urandom(1000))
        source.write_bytes(source.read_bytes()[:-200])
        cache = UnpackedFiles(self.root / "cache", minimum_free_bytes=0)
        with self.assertRaisesRegex(OSError, "damaged"):
            cache.path(source, ".mzML")
        full = UnpackedFiles(self.root / "cache", minimum_free_bytes=2**62)
        with self.assertRaisesRegex(OSError, "free disk space"):
            full.path(self.packed("b.gz", b"b"), ".mzML")
        self.assertEqual(list((self.root / "cache").iterdir()), [])


class FakeSource:
    def read(self, relative_path: str, **selection: object) -> dict:
        if relative_path != "library/sample.mgf":
            raise AssertionError(relative_path)
        if selection != {
            "ms_level": 2,
            "index": 0,
            "scan_number": None,
            "native_id": None,
            "source_format": "MGF",
        }:
            raise AssertionError(selection)
        return payload(2)

    def browse(self, relative_path: str, **selection: object) -> dict:
        if relative_path != "library/sample.mgf":
            raise AssertionError(relative_path)
        if selection != {
            "ms_level": 2,
            "offset": 0,
            "limit": 25,
            "rt_seconds": 90.0,
            "scan_number": None,
            "native_id": None,
            "precursor_mz": None,
            "source_format": "MGF",
        }:
            raise AssertionError(selection)
        return {
            "schema": "spectarr.spectrum-catalog",
            "schema_version": 1,
            "total": 1,
            "offset": 0,
            "limit": 25,
            "match_index": 0,
            "items": [],
        }


class SpectrumRequestTests(unittest.TestCase):
    def test_requires_worker_authentication(self) -> None:
        with self.assertRaisesRegex(
            SpectrumAccessError, "Valid worker token"
        ) as raised:
            process_spectrum_request(FakeSource(), "test-worker-token", "wrong", {})  # type: ignore[arg-type]
        self.assertEqual(raised.exception.status, 401)

    def test_returns_spxtacular_payload(self) -> None:
        result = process_spectrum_request(
            FakeSource(),  # type: ignore[arg-type]
            "test-worker-token",
            "test-worker-token",
            {
                "relative_path": "library/sample.mgf",
                "ms_level": 2,
                "index": 0,
                "scan_number": None,
                "native_id": None,
                "source_format": "MGF",
            },
        )
        self.assertEqual(result["schema"], "spxtacular.spectrum")
        self.assertEqual(result["metadata"]["scan_number"], 2)

    def test_returns_spectrum_catalog(self) -> None:
        result = process_catalog_request(
            FakeSource(),  # type: ignore[arg-type]
            "test-worker-token",
            "test-worker-token",
            {
                "relative_path": "library/sample.mgf",
                "ms_level": 2,
                "offset": 0,
                "limit": 25,
                "rt_seconds": 90,
                "scan_number": None,
                "native_id": None,
                "precursor_mz": None,
                "source_format": "MGF",
            },
        )
        self.assertEqual(result["schema"], "spectarr.spectrum-catalog")


if __name__ == "__main__":
    unittest.main()
