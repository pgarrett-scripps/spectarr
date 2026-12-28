from __future__ import annotations

import io
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from spectarr_extractor.acquisition import read_acquisition, read_header
from spectarr_extractor.worker import ApiError, MetadataExtractionWorker

HEADER = """<?xml version="1.0" encoding="utf-8"?>
<mzML xmlns="http://psi.hupo.org/ms/mzml">
  <referenceableParamGroupList count="1"><referenceableParamGroup id="Common">
    <cvParam accession="MS:1000494" name="Thermo Scientific instrument model" value=""/>
    <cvParam accession="MS:1002416" name="Orbitrap Fusion" value=""/>
    <cvParam accession="MS:1000529" name="instrument serial number" value="FSN1"/>
  </referenceableParamGroup></referenceableParamGroupList>
  <softwareList count="1"><software id="s" version="1"><cvParam accession="MS:1000532" name="Xcalibur" value=""/></software></softwareList>
  <instrumentConfigurationList count="1"><instrumentConfiguration id="IC1">
    <referenceableParamGroupRef ref="Common"/>
    <componentList count="1"><analyzer order="1"><cvParam accession="MS:1000484" name="orbitrap" value=""/></analyzer></componentList>
  </instrumentConfiguration></instrumentConfigurationList>
  <run id="r" startTimeStamp="2022-06-03T13:32:24Z"><spectrumList count="1"><spectrum id="broken">"""
EXPECTED = {"instrument": "Orbitrap Fusion", "serial_number": "FSN1", "acquired_at": "2022-06-03T13:32:24Z"}


class AcquisitionTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_header_ends_before_the_spectra(self) -> None:
        self.assertEqual(read_header(io.BytesIO(HEADER.encode())), EXPECTED)

    def test_vendor_file_goes_through_rawbridge(self) -> None:
        binary = self.root / "rawbridge"
        binary.write_text(f"#!/bin/sh\necho 'writing output'\ncat <<'END'\n{HEADER}\nEND\n")
        binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
        source = self.root / "a.raw"
        source.write_bytes(b"data")
        with patch.dict("os.environ", {"SPECTARR_RAWBRIDGE_BINARY": str(binary)}):
            self.assertEqual(read_acquisition(source, "RAW"), EXPECTED)
            binary.write_text("#!/bin/sh\necho 'unknown format' >&2\nexit 1\n")
            with self.assertRaisesRegex(RuntimeError, "unknown format"):
                read_acquisition(source, "RAW")

    def test_bruker_folder_states_model_and_method(self) -> None:
        folder = self.root / "run.d"
        folder.mkdir()
        with sqlite3.connect(folder / "analysis.tdf") as database:
            database.execute("CREATE TABLE GlobalMetadata (Key TEXT, Value TEXT)")
            database.executemany("INSERT INTO GlobalMetadata VALUES (?, ?)", [
                ("InstrumentName", "timsTOF HT"), ("InstrumentSerialNumber", "18.1"),
                ("AcquisitionDateTime", "2023-01-19T22:18:54.243-08:00"),
            ])
            database.execute("CREATE TABLE Frames (Id INTEGER, MsMsType INTEGER)")
            database.executemany("INSERT INTO Frames VALUES (?, ?)", [(1, 0), (2, 9), (3, 9)])
        database.close()
        self.assertEqual(read_acquisition(folder, "vendor_directory"), {
            "instrument": "timsTOF HT", "serial_number": "18.1",
            "acquired_at": "2023-01-19T22:18:54.243-08:00", "method": "DIA",
        })

    def test_worker_stores_values_and_skips_files_it_cannot_reach(self) -> None:
        (self.root / "good.mzML").write_text(HEADER)
        stored: dict[str, Any] = {}

        class Api:
            def get(self, path: str, query: Any = None) -> Any:
                if path == "/api/v1/acquisition-queue":
                    return [{"id": item, "format": "mzML"} for item in ("gone", "good", "broken") if item not in stored]
                if "gone" in path:
                    raise ApiError(410, "Artifact library content is missing")
                return {"relative_path": "good.mzML" if "good" in path else "broken.mzML"}

            def put(self, path: str, payload: Any) -> None:
                stored[path.split("/")[-2]] = payload

        (self.root / "broken.mzML").write_text("not xml")
        worker = MetadataExtractionWorker(Api(), None, self.root)  # type: ignore[arg-type]
        while worker.read_one_acquisition():
            pass
        self.assertEqual(stored["good"], EXPECTED)
        self.assertIn("error", stored["broken"])
        self.assertNotIn("gone", stored)


if __name__ == "__main__":
    unittest.main()
