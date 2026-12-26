"""Random access to MGF spectra by title or position."""

from __future__ import annotations

import heapq
import re
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import Any, BinaryIO

from .providers.mgf import MgfProvider
from .unpacked import CHUNK_BYTES

_BEGIN, _END, _TITLE = b"BEGIN IONS", b"END IONS", b"TITLE="
_LINE_END = re.compile(rb"[\r\n]")
_BLANKS = b" \t\v\f"
_LINE_BREAKS = b"\r\n"


class MgfReader:
    """Find spectrum blocks as they are asked for, reading no further into the file than needed.

    ``chunks`` is the content of ``path`` in order, for a file that is still being unpacked.
    """

    def __init__(self, path: Path, chunks: Generator[bytes] | None = None) -> None:
        # Kept open, so the file stays readable if the unpack cache drops it.
        self.stream = path.open("rb")
        self.chunks = chunks if chunks is not None else _file_chunks(path)
        self.ms1: MgfLookup | tuple[()] = ()
        self.ms2 = MgfLookup(self.stream, self.chunks)

    def __enter__(self) -> MgfReader:
        return self

    def __exit__(self, *_args: object) -> None:
        self.chunks.close()
        self.stream.close()


def _file_chunks(path: Path) -> Generator[bytes]:
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_BYTES):
            yield chunk


class MgfLookup:
    """Positions and titles agree with the entries written by MgfProvider."""

    positional = True

    def __init__(self, stream: BinaryIO, chunks: Iterator[bytes]) -> None:
        self.stream = stream
        self.chunks = chunks
        self.spans: list[tuple[int, int]] = []
        self.titles: dict[str, int] = {}
        self._complete = False
        self._pending = b""
        self._pending_offset = 0
        self._start: int | None = None
        self._title: str | None = None

    def _advance(self) -> bool:
        """Scan the next chunk. False when the whole file was already scanned."""
        if self._complete:
            return False
        chunk = next(self.chunks, None)
        if chunk is None:
            self._complete = True
            self._scan(self._pending)
            self._pending_offset += len(self._pending)
            self._pending = b""
            self._add(self._pending_offset)
            return True
        data = self._pending + chunk
        # Keep a line that continues in the next chunk.
        end = max(data.rfind(b"\n"), data.rfind(b"\r")) + 1
        self._scan(data[:end])
        self._pending = data[end:]
        self._pending_offset += end
        return True

    def _scan(self, data: bytes) -> None:
        # Nearly all of the file is peaks. Searching for the few lines that matter is much
        # faster than looking at every line.
        upper = data.upper()
        for position, token in heapq.merge(*(_positions(upper, token) for token in (_BEGIN, _END, _TITLE))):
            line_start = position
            while line_start and upper[line_start - 1] in _BLANKS:
                line_start -= 1
            if line_start and upper[line_start - 1] not in _LINE_BREAKS:
                continue
            match = _LINE_END.search(data, position)
            line_end = match.start() if match else len(data)
            line = data[position:line_end].rstrip()
            if token == _TITLE:
                if self._start is not None:
                    self._title = line[len(_TITLE) :].decode("utf-8", errors="replace")
            elif len(line) != len(token):
                continue
            elif token == _BEGIN:
                self._start, self._title = self._pending_offset + line_start, None
            else:
                self._add(self._pending_offset + line_end)

    def _add(self, end: int) -> None:
        if self._start is None:
            return
        if self._title is not None:
            self.titles.setdefault(self._title, len(self.spans))
        self.spans.append((self._start, end))
        self._start = None

    def __getitem__(self, key: int | str) -> Any:
        if isinstance(key, str):
            while key not in self.titles and self._advance():
                pass
            key = self.titles[key]
        while key >= len(self.spans) and self._advance():
            pass
        return self._read(*self.spans[key])

    def __iter__(self) -> Iterator[Any]:
        position = 0
        while True:
            while position >= len(self.spans):
                if not self._advance():
                    return
            yield self._read(*self.spans[position])
            position += 1

    def _read(self, start: int, end: int) -> Any:
        from spxtacular import MsnSpectrum, Precursor

        fields: dict[str, object] = {}
        mz: list[float] = []
        intensity: list[float] = []
        self.stream.seek(start)
        for raw_line in self.stream.read(end - start).splitlines()[1:]:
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


def _positions(data: bytes, token: bytes) -> Iterator[tuple[int, bytes]]:
    position = data.find(token)
    while position >= 0:
        yield position, token
        position = data.find(token, position + len(token))
