"""Read the instrument, acquisition date and method that an original file states about itself."""

from __future__ import annotations

import io
import os
import sqlite3
import subprocess
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote
from xml.parsers import expat

from .providers.base import normalized_format
from .providers.xml_formats import _attrs, _local, _open_binary, _reject_doctype
from .vendor_spectra import VENDOR_FORMATS, acquisition_path

SERIAL_NUMBER = "MS:1000529"
INSTRUMENT_MODEL = "MS:1000031"
# Terms that can stand beside the model in an instrument configuration.
NOT_A_MODEL = {SERIAL_NUMBER, "MS:1000032", "MS:1000236"}
BRUKER_METHODS = {8: "DDA", 9: "DIA", 10: "PRM"}
READ_TIMEOUT_SECONDS = 600


class _HeaderDone(Exception):
    pass


class _Header:
    """Collect the values that come before the first spectrum of an mzML document."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.groups: dict[str, list[dict[str, str]]] = {}
        self.group: list[dict[str, str]] | None = None
        self.in_configuration = False
        self.in_component = False

    def start(self, name: str, attributes: dict[str, str]) -> None:
        element, attrs = _local(name), _attrs(attributes)
        if element == "run":
            if attrs.get("startTimeStamp"):
                self.values["acquired_at"] = attrs["startTimeStamp"]
            raise _HeaderDone
        if element == "referenceableParamGroup":
            self.group = self.groups.setdefault(attrs.get("id", ""), [])
        elif element == "instrumentConfiguration":
            self.in_configuration = True
        elif element == "componentList":
            self.in_component = True
        elif element == "cvParam" and self.group is not None:
            self.group.append(attrs)
        elif self.in_configuration and not self.in_component:
            if element == "cvParam":
                self.parameter(attrs)
            elif element == "referenceableParamGroupRef":
                for shared in self.groups.get(attrs.get("ref", ""), ()):
                    self.parameter(shared)

    def end(self, name: str) -> None:
        element = _local(name)
        if element == "referenceableParamGroup":
            self.group = None
        elif element == "instrumentConfiguration":
            self.in_configuration = False
        elif element == "componentList":
            self.in_component = False

    def parameter(self, attrs: dict[str, str]) -> None:
        accession, name, value = attrs.get("accession", ""), attrs.get("name", ""), attrs.get("value", "")
        if accession == SERIAL_NUMBER and value:
            self.values.setdefault("serial_number", value)
        elif accession not in NOT_A_MODEL:
            # "Thermo Electron instrument model" names a vendor, not an instrument.
            model = value if accession == INSTRUMENT_MODEL or name.endswith("instrument model") else name
            if model:
                self.values.setdefault("instrument", model)


def read_header(stream: BinaryIO) -> dict[str, str]:
    header = _Header()
    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartElementHandler = header.start
    parser.EndElementHandler = header.end
    parser.StartDoctypeDeclHandler = _reject_doctype
    try:
        while chunk := stream.read(65536):
            parser.Parse(chunk, False)
        parser.Parse(b"", True)
    except _HeaderDone:
        pass
    return header.values


def read_bruker(database: Path) -> dict[str, str]:
    """Bruker names the exact model, which mzML only gives as a series."""
    connection = sqlite3.connect(f"file:{quote(str(database.resolve()))}?mode=ro&immutable=1", uri=True)
    try:
        stated = dict(connection.execute("SELECT Key, Value FROM GlobalMetadata"))
        counts = connection.execute(
            "SELECT MsMsType, COUNT(*) FROM Frames WHERE MsMsType > 0 GROUP BY MsMsType ORDER BY COUNT(*) DESC"
        ).fetchall()
    finally:
        connection.close()
    values = {
        "instrument": stated.get("InstrumentName"),
        "serial_number": stated.get("InstrumentSerialNumber"),
        "acquired_at": stated.get("AcquisitionDateTime"),
        "method": BRUKER_METHODS.get(counts[0][0]) if counts else None,
    }
    return {key: str(value).strip() for key, value in values.items() if value and str(value).strip()}


def read_vendor(path: Path) -> dict[str, str]:
    """Convert only the first spectrum, because rawbridge writes the instrument and date into the mzML header."""
    binary = os.getenv("SPECTARR_RAWBRIDGE_BINARY") or "/usr/local/bin/rawbridge"
    command = [binary, "convert", str(path), "--mzML", "--filter", "index 0", "-o", "-"]
    completed = subprocess.run(command, capture_output=True, timeout=READ_TIMEOUT_SECONDS, check=False)
    start = completed.stdout.find(b"<?xml")
    if start < 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"rawbridge could not read the file header: {detail[-1000:] or completed.returncode}")
    return read_header(io.BytesIO(completed.stdout[start:]))


def read_acquisition(path: Path, declared_format: str | None = None) -> dict[str, str]:
    file_format = normalized_format(path, declared_format)
    if file_format == "mzML":
        with _open_binary(path) as stream:
            return read_header(stream)
    if file_format.lower() not in VENDOR_FORMATS:
        return {}
    path = acquisition_path(path)
    for name in ("analysis.tdf", "analysis.tsf"):
        if (path / name).is_file():
            return read_bruker(path / name)
    return read_vendor(path)
