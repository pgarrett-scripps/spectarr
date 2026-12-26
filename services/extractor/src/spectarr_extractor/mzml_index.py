"""Build the standard mzML record index while a file is unpacked."""

from __future__ import annotations

import re

_RECORD = re.compile(rb"<(spectrum|chromatogram)(?=\s)[^>]*>")
_LIST = re.compile(rb"<(spectrum|chromatogram)List(?=\s)[^>]*>")
_ID = re.compile(rb"\sid\s*=\s*(\"[^\"]*\"|'[^']*')")
_COUNT = re.compile(rb"\scount\s*=\s*[\"'](\d+)[\"']")
_KINDS = (b"spectrum", b"chromatogram")
_TAIL_BYTES = 10240


class MzmlIndexFooter:
    """Collect record offsets and write them as an ``indexList`` footer.

    Without one, the mzML reader has to parse the whole file each time it opens it. Nothing
    is added when the file already has an index, or when the records found do not agree with
    the counts it declares.
    """

    def __init__(self) -> None:
        self._pending = b""
        self._pending_offset = 0
        self._tail = b""
        self._size = 0
        self._usable = True
        self._records: dict[bytes, dict[bytes, int]] = {kind: {} for kind in _KINDS}
        self._declared: dict[bytes, int] = {}

    def feed(self, chunk: bytes) -> None:
        self._size += len(chunk)
        self._tail = (self._tail + chunk)[-_TAIL_BYTES:]
        if not self._usable:
            return
        data = self._pending + chunk
        # Keep a tag that continues in the next chunk.
        end = data.rfind(b">") + 1
        complete = data[:end]
        for match in _LIST.finditer(complete):
            count = _COUNT.search(match[0])
            if count:
                self._declared[match[1]] = int(count[1])
        for match in _RECORD.finditer(complete):
            identifier = _ID.search(match[0])
            records = self._records[match[1]]
            if identifier is None or identifier[1] in records:
                self._usable = False
                return
            records[identifier[1]] = self._pending_offset + match.start()
        self._pending = data[end:]
        self._pending_offset += end

    def finish(self) -> bytes:
        spectra = self._records[b"spectrum"]
        if (
            not self._usable
            or not spectra
            or b"<indexListOffset" in self._tail
            or self._declared.get(b"spectrum") != len(spectra)
            or self._declared.get(b"chromatogram", 0) != len(self._records[b"chromatogram"])
        ):
            return b""
        kinds = [kind for kind in _KINDS if self._records[kind]]
        parts = [b'\n<indexList count="%d">\n' % len(kinds)]
        for kind in kinds:
            parts.append(b'<index name="%s">\n' % kind)
            parts.extend(
                b"<offset idRef=%s>%d</offset>\n" % (identifier, offset)
                for identifier, offset in self._records[kind].items()
            )
            parts.append(b"</index>\n")
        parts.append(b"</indexList>\n<indexListOffset>%d</indexListOffset>\n" % (self._size + 1))
        return b"".join(parts)
