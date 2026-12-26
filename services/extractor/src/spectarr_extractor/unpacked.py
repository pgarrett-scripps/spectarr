"""A bounded disk cache of unpacked spectrum files."""

from __future__ import annotations

import gzip
import hashlib
import os
import shutil
import tempfile
import zlib
from collections.abc import Generator
from pathlib import Path
from typing import Protocol


CHUNK_BYTES = 2 * 1024 * 1024


class FooterBuilder(Protocol):
    def feed(self, chunk: bytes) -> None: ...
    def finish(self) -> bytes: ...


def is_gzip(path: Path) -> bool:
    with path.open("rb") as stream:
        return stream.read(2) == b"\x1f\x8b"


class UnpackedFiles:
    """Keep the most recently used unpacked files, up to a total size.

    Gzip has no random access, so jumping to one spectrum of a large file is only
    quick once the file is unpacked. Callers serialize requests for the same source.
    """

    def __init__(
        self,
        root: Path | None = None,
        maximum_bytes: int = 20 * 1024**3,
        minimum_free_bytes: int = 2 * 1024**3,
    ) -> None:
        self._temporary = tempfile.TemporaryDirectory(prefix="spectarr-spectra-") if root is None else None
        self.root = Path(self._temporary.name) if self._temporary else root
        assert self.root is not None
        self.maximum_bytes = maximum_bytes
        self.minimum_free_bytes = minimum_free_bytes
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for leftover in self.root.glob("*.part"):
            leftover.unlink(missing_ok=True)

    def cached(self, source: Path, suffix: str) -> Path | None:
        """Return the finished unpacked copy of a source, if there is one."""
        target = self._target(source, suffix)
        try:
            os.utime(target)
        except FileNotFoundError:
            return None
        return target

    def path(self, source: Path, suffix: str, footer: FooterBuilder | None = None) -> Path:
        """Return the unpacked copy of a gzip source, creating it when needed.

        A footer builder sees every chunk and may add bytes after the end of the copy.
        """
        cached = self.cached(source, suffix)
        if cached is not None:
            return cached
        _partial, chunks = self.unpack(source, suffix, footer)
        for _chunk in chunks:
            pass
        return self._target(source, suffix)

    def unpack(
        self, source: Path, suffix: str, footer: FooterBuilder | None = None
    ) -> tuple[Path, Generator[bytes]]:
        """Return a growing copy and the chunks that fill it, unpacked as they are asked for.

        Each chunk is in the copy before it is returned. The copy joins the cache after the
        last chunk. Close the chunks to drop an unfinished copy.
        """
        descriptor, name = tempfile.mkstemp(dir=self.root, suffix=".part")
        partial = Path(name)
        chunks = self._chunks(source, descriptor, partial, self._target(source, suffix), footer)
        next(chunks)  # Enter the try block, so closing always removes the copy.
        return partial, chunks

    def _chunks(
        self,
        source: Path,
        descriptor: int,
        partial: Path,
        target: Path,
        footer: FooterBuilder | None,
    ) -> Generator[bytes]:
        try:
            with os.fdopen(descriptor, "wb") as unpacked:
                yield b""
                with gzip.open(source) as packed:
                    while chunk := packed.read(CHUNK_BYTES):
                        self._make_room(len(chunk))
                        unpacked.write(chunk)
                        unpacked.flush()
                        if footer is not None:
                            footer.feed(chunk)
                        yield chunk
                if footer is not None:
                    unpacked.write(footer.finish())
            os.replace(partial, target)
        except (EOFError, zlib.error) as error:
            raise OSError(f"the gzip file is damaged: {error}") from error
        finally:
            partial.unlink(missing_ok=True)
        self._trim(keep=target)

    def _target(self, source: Path, suffix: str) -> Path:
        stat = source.stat()
        identity = f"{source}\0{stat.st_mtime_ns}\0{stat.st_size}"
        return self.root / f"{hashlib.sha256(identity.encode()).hexdigest()}{suffix}"

    def _make_room(self, needed: int) -> None:
        while shutil.disk_usage(self.root).free - needed < self.minimum_free_bytes:
            files = self._files()
            if not files:
                raise OSError("there is not enough free disk space to unpack the file")
            files[0][0].unlink(missing_ok=True)

    def _trim(self, keep: Path) -> None:
        files = self._files()
        total = sum(size for _path, size in files)
        for path, size in files:
            if total <= self.maximum_bytes:
                return
            if path != keep:
                total -= size
                path.unlink(missing_ok=True)

    def _files(self) -> list[tuple[Path, int]]:
        """Finished files with their sizes, least recently used first."""
        entries = []
        for path in self.root.iterdir():
            if path.suffix != ".part":
                try:
                    stat = path.stat()
                    entries.append((stat.st_mtime_ns, path, stat.st_size))
                except FileNotFoundError:
                    continue
        return [(path, size) for _, path, size in sorted(entries)]
