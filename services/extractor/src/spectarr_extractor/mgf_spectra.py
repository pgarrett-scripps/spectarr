"""Random access to MGF spectra by title or position."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO

from .providers.mgf import MgfProvider


class MgfReader:
    """Index the spectrum blocks of a plain MGF file once, then read them on demand."""

    def __init__(self, path: Path) -> None:
        # Kept open, so the file stays readable if the unpack cache drops it.
        self.stream = path.open("rb")
        self.ms1: MgfLookup | tuple[()] = ()
        self.ms2 = MgfLookup(self.stream)

    def __enter__(self) -> MgfReader:
        return self

    def __exit__(self, *_args: object) -> None:
        self.stream.close()


class MgfLookup:
    """Positions and titles agree with the entries written by MgfProvider."""

    positional = True

    def __init__(self, stream: BinaryIO) -> None:
        self.stream = stream
        self.offsets: list[int] = []
        self.titles: dict[str, int] = {}
        start: int | None = None
        title: str | None = None
        position = 0
        for raw_line in stream:
            line_start, position = position, position + len(raw_line)
            line = raw_line.strip()
            # Peak lines start with a digit. Skip them without further work.
            if line[:1] not in {b"B", b"b", b"E", b"e", b"T", b"t"}:
                continue
            upper = line.upper()
            if upper == b"BEGIN IONS":
                start, title = line_start, None
            elif upper == b"END IONS":
                self._add(start, title)
                start = None
            elif start is not None and upper.partition(b"=")[0] == b"TITLE":
                title = line.decode("utf-8", errors="replace").partition("=")[2]
        self._add(start, title)

    def _add(self, start: int | None, title: str | None) -> None:
        if start is None:
            return
        if title is not None:
            self.titles.setdefault(title, len(self.offsets))
        self.offsets.append(start)

    def __getitem__(self, key: int | str) -> Any:
        return self._read(self.offsets[self.titles[key] if isinstance(key, str) else key])

    def __iter__(self) -> Iterator[Any]:
        return (self._read(offset) for offset in self.offsets)

    def _read(self, offset: int) -> Any:
        from spxtacular import MsnSpectrum, Precursor

        fields: dict[str, object] = {}
        mz: list[float] = []
        intensity: list[float] = []
        self.stream.seek(offset)
        next(self.stream)
        for raw_line in self.stream:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if line.upper() == "END IONS":
                break
            if "=" in line:
                name, value = line.split("=", 1)
                fields[name.upper()] = value
                continue
            pieces = line.split()
            try:
                values = float(pieces[0]), float(pieces[1])
            except (ValueError, IndexError):
                continue
            mz.append(values[0])
            intensity.append(values[1])
        summary = MgfProvider._observation({**fields, "peak_count": len(mz), "tic": sum(intensity)})
        precursors = None
        if summary.precursor_mz is not None:
            pieces = str(fields["PEPMASS"]).replace(",", " ").split()
            try:
                precursor_intensity = float(pieces[1])
            except (ValueError, IndexError):
                precursor_intensity = 0.0
            precursors = [
                Precursor(
                    precursor_mz=summary.precursor_mz,
                    intensity=precursor_intensity,
                    charge=summary.precursor_charge,
                )
            ]
        return MsnSpectrum(
            mz=mz,
            intensity=intensity,
            spectrum_type="centroid",
            scan_number=summary.scan_number,
            native_id=summary.native_id,
            ms_level=2,
            rt=summary.retention_time_seconds,
            total_ion_current=summary.tic,
            precursors=precursors,
        )
