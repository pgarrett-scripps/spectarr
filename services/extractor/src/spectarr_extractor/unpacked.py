"""A bounded disk cache of unpacked spectrum files."""

from __future__ import annotations

import gzip
import hashlib
import os
import shutil
import tempfile
import zlib
from pathlib import Path


CHUNK_BYTES = 8 * 1024 * 1024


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

    def path(self, source: Path, suffix: str) -> Path:
        """Return the unpacked copy of a gzip source, creating it when needed."""
        stat = source.stat()
        identity = f"{source}\0{stat.st_mtime_ns}\0{stat.st_size}"
        target = self.root / f"{hashlib.sha256(identity.encode()).hexdigest()}{suffix}"
        try:
            os.utime(target)
            return target
        except FileNotFoundError:
            pass
        descriptor, name = tempfile.mkstemp(dir=self.root, suffix=".part")
        partial = Path(name)
        try:
            with gzip.open(source) as packed, os.fdopen(descriptor, "wb") as unpacked:
                while chunk := packed.read(CHUNK_BYTES):
                    self._make_room(len(chunk))
                    unpacked.write(chunk)
            os.replace(partial, target)
        except (EOFError, zlib.error) as error:
            raise OSError(f"the gzip file is damaged: {error}") from error
        finally:
            partial.unlink(missing_ok=True)
        self._trim(keep=target)
        return target

    def _make_room(self, needed: int) -> None:
        while shutil.disk_usage(self.root).free - needed < self.minimum_free_bytes:
            files = self._files()
            if not files:
                raise OSError("there is not enough free disk space to unpack the file")
            files[0].unlink(missing_ok=True)

    def _trim(self, keep: Path) -> None:
        files = self._files()
        total = sum(path.stat().st_size for path in files)
        for path in files:
            if total <= self.maximum_bytes:
                return
            if path != keep:
                total -= path.stat().st_size
                path.unlink(missing_ok=True)

    def _files(self) -> list[Path]:
        """Finished files, least recently used first."""
        entries = []
        for path in self.root.iterdir():
            if path.suffix != ".part":
                try:
                    entries.append((path.stat().st_mtime_ns, path))
                except FileNotFoundError:
                    continue
        return [path for _, path in sorted(entries)]
