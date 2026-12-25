"""Compact storage for the scan list of one file.

Each file has one compressed block that holds its columns separately. A query loads the columns it needs and
filters them in memory, so the database holds no row and no lookup index per scan.
"""

from __future__ import annotations

import heapq
import json
import lzma
import struct
import sys
import threading
from array import array
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from typing import Any

MAGIC = b"SPX1"
PROTON_MASS = 1.007276466621
COLUMNS = (
    "ordinal",
    "ms_level_index",
    "native_id",
    "scan_number",
    "ms_level",
    "retention_time_seconds",
    "precursor_mz",
    "precursor_charge",
    "neutral_mass",
    "isolation_lower_mz",
    "isolation_upper_mz",
    "peak_count",
    "total_ion_current",
    "base_peak_mz",
    "base_peak_intensity",
    "mz_min",
    "mz_max",
    "polarity",
    "representation",
    "collision_energy",
    "activation_type",
    "ion_mobility",
    "ion_mobility_unit",
)
INTEGERS = {"ordinal", "ms_level_index", "scan_number", "ms_level", "precursor_charge", "peak_count"}
TEXT = {"native_id", "polarity", "representation", "activation_type", "ion_mobility_unit"}
RANGES = {
    "scan_number": "scan_number",
    "retention_time": "retention_time_seconds",
    "precursor_mz": "precursor_mz",
    "neutral_mass": "neutral_mass",
    "peak_count": "peak_count",
    "total_ion_current": "total_ion_current",
    "base_peak_mz": "base_peak_mz",
}
# Two indexes with equal values here list the same scans, so either can locate a scan in the other's file.
IDENTITY = ("ordinal", "ms_level_index", "native_id", "scan_number", "ms_level")
TIME_DECIMALS = 4  # 0.1 ms
WINDOW_DECIMALS = 4
WIDTHS = (("B", 1), ("H", 2), ("I", 4), ("Q", 8))
FILTERS: list[dict[str, Any]] = [{"id": lzma.FILTER_LZMA2, "preset": 6, "dict_size": 1 << 20}]


def _pack(values: array) -> bytes:
    """Group equal-significance bytes, which compress better than whole numbers."""
    if sys.byteorder == "big":
        values = values[:]
        values.byteswap()
    raw = values.tobytes()
    grouped = b"".join(raw[offset :: values.itemsize] for offset in range(values.itemsize))
    return lzma.compress(grouped, format=lzma.FORMAT_RAW, filters=FILTERS)


def _unpack(data: bytes, code: str) -> array:
    values = array(code)
    grouped = lzma.decompress(data, format=lzma.FORMAT_RAW, filters=FILTERS)
    count = len(grouped) // values.itemsize
    raw = bytearray(len(grouped))
    for offset in range(values.itemsize):
        raw[offset :: values.itemsize] = grouped[offset * count : (offset + 1) * count]
    values.frombytes(bytes(raw))
    if sys.byteorder == "big":
        values.byteswap()
    return values


def _encode_integers(values: Sequence[int]) -> tuple[dict[str, Any], bytes]:
    best: tuple[dict[str, Any], bytes] | None = None
    for delta in (True, False):
        source = [values[0], *(b - a for a, b in zip(values, values[1:]))] if delta else values
        unsigned = [value * 2 if value >= 0 else -value * 2 - 1 for value in source]
        largest = max(unsigned)
        code = next(code for code, width in WIDTHS if largest < 1 << (8 * width))
        packed = _pack(array(code, unsigned))
        if best is None or len(packed) < len(best[1]):
            best = {"kind": "int", "code": code, "delta": delta}, packed
    assert best is not None
    return best


def _decode_integers(meta: dict[str, Any], data: bytes) -> list[int]:
    values = [value >> 1 if not value & 1 else -(value >> 1) - 1 for value in _unpack(data, meta["code"])]
    if meta["delta"]:
        total = 0
        for position, value in enumerate(values):
            total += value
            values[position] = total
    return values


def _encode_fixed(values: Sequence[float], decimals: int) -> tuple[dict[str, Any], bytes]:
    scale = 10**decimals
    meta, packed = _encode_integers([round(value * scale) for value in values])
    return {**meta, "kind": "fixed", "decimals": decimals}, packed


def _encode_floats(values: Sequence[float]) -> tuple[dict[str, Any], bytes]:
    # Short decimals, as in text formats, stay exact. Vendor values are 32-bit already.
    for decimals in range(6):
        if all(abs(value) < 1e12 and round(value, decimals) == value for value in values):
            return _encode_fixed(values, decimals)
    if max(map(abs, values)) > 3.4e38:
        return {"kind": "float", "code": "d"}, _pack(array("d", values))
    return {"kind": "float", "code": "f"}, _pack(array("f", values))


def _encode_text(values: Sequence[str], scans: Sequence[int | None]) -> tuple[dict[str, Any], bytes]:
    if None not in scans and str(scans[0]) in values[0]:
        prefix, _, suffix = values[0].rpartition(str(scans[0]))
        if all(value == f"{prefix}{scan}{suffix}" for value, scan in zip(values, scans)):
            return {"kind": "scan", "prefix": prefix, "suffix": suffix}, b""
    choices = sorted(set(values))
    if len(choices) <= 256:
        codes = {value: code for code, value in enumerate(choices)}
        return {"kind": "choice", "choices": choices}, _pack(array("B", [codes[value] for value in values]))
    return {"kind": "text"}, lzma.compress(json.dumps(values).encode(), format=lzma.FORMAT_RAW, filters=FILTERS)


def _level_positions(levels: Iterable[int]) -> list[int]:
    seen: dict[int, int] = {}
    positions = []
    for level in levels:
        positions.append(seen.get(level, 0))
        seen[level] = positions[-1] + 1
    return positions


def _neutral_mass(mz: float | None, charge: int | None, polarity: str | None) -> float | None:
    if mz is None or not charge:
        return None
    size = abs(charge)
    negative = charge < 0 or (polarity or "").lower() == "negative"
    return mz * size + PROTON_MASS * size if negative else mz * size - PROTON_MASS * size


def _is_derived_mass(columns: dict[str, list]) -> bool:
    for stored, *source in zip(
        columns["neutral_mass"], columns["precursor_mz"], columns["precursor_charge"], columns["polarity"]
    ):
        expected = _neutral_mass(*source)
        if (stored is None) != (expected is None):
            return False
        if stored is not None and expected is not None and abs(stored - expected) > 1e-6 * max(1.0, abs(stored)):
            return False
    return True


def _encode_column(name: str, columns: dict[str, list], present: list) -> tuple[dict[str, Any], bytes]:
    if name == "ms_level_index" and columns[name] == _level_positions(columns["ms_level"]):
        return {"kind": "level_position"}, b""
    if name == "neutral_mass" and _is_derived_mass(columns):
        return {"kind": "neutral_mass"}, b""
    if name in TEXT:
        scans = [scan for scan, value in zip(columns["scan_number"], columns[name]) if value is not None]
        return _encode_text(present, scans)
    if name in INTEGERS:
        return _encode_integers(present)
    if name == "retention_time_seconds":
        return _encode_fixed(present, TIME_DECIMALS)
    if name in {"isolation_lower_mz", "isolation_upper_mz"}:
        precursors = [mz for mz, value in zip(columns["precursor_mz"], columns[name]) if value is not None]
        if None not in precursors:
            meta, packed = _encode_fixed([a - b for a, b in zip(present, precursors)], WINDOW_DECIMALS)
            return {**meta, "kind": "window"}, packed
    return _encode_floats(present)


def encode(columns: dict[str, list]) -> bytes:
    """Compress columns of equal length. Absent columns count as empty."""
    count = len(columns["ordinal"])
    columns = {name: list(columns.get(name) or [None] * count) for name in COLUMNS}
    header: dict[str, Any] = {"count": count, "columns": {}}
    body = bytearray()
    for name in COLUMNS:
        present = [value for value in columns[name] if value is not None]
        if not present:
            continue
        meta, packed = _encode_column(name, columns, present)
        meta["at"] = [len(body), len(packed)]
        body += packed
        # Derived columns rebuild their own empty values.
        if len(present) < count and meta["kind"] != "neutral_mass":
            empty = _pack(array("B", [value is None for value in columns[name]]))
            meta["empty"] = [len(body), len(empty)]
            body += empty
        header["columns"][name] = meta
    encoded = json.dumps(header, separators=(",", ":")).encode()
    return MAGIC + struct.pack("<I", len(encoded)) + encoded + bytes(body)


class SpectrumIndex:
    """Read columns of one encoded scan list. Columns decode on first use."""

    def __init__(self, data: bytes) -> None:
        if data[:4] != MAGIC:
            raise ValueError("Unsupported spectrum index format")
        size = struct.unpack("<I", data[4:8])[0]
        header = json.loads(data[8 : 8 + size])
        self.count: int = header["count"]
        self._meta: dict[str, dict[str, Any]] = header["columns"]
        self._body = data[8 + size :]
        self._columns: dict[str, list] = {}

    def column(self, name: str) -> list:
        values = self._columns.get(name)
        if values is None:
            values = self._decode(name)
            self._columns[name] = values
        return values

    def columns(self) -> dict[str, list]:
        return {name: self.column(name) for name in COLUMNS}

    def row(self, position: int) -> dict[str, Any]:
        return {name: self.column(name)[position] for name in COLUMNS}

    def find(self, ordinal: int) -> dict[str, Any] | None:
        ordinals = self.column("ordinal")
        # Files number their scans from zero, so the position is usually the ordinal itself.
        if 0 <= ordinal < self.count and ordinals[ordinal] == ordinal:
            return self.row(ordinal)
        return self.row(ordinals.index(ordinal)) if ordinal in ordinals else None

    def lists_same_scans(self, other: SpectrumIndex) -> bool:
        return self.count == other.count and all(self.column(name) == other.column(name) for name in IDENTITY)

    def _slice(self, at: list[int]) -> bytes:
        return self._body[at[0] : at[0] + at[1]]

    def _decode(self, name: str) -> list:
        meta = self._meta.get(name)
        if meta is None:
            return [None] * self.count
        kind = meta["kind"]
        if kind == "level_position":
            return _level_positions(self.column("ms_level"))
        if kind == "neutral_mass":
            return list(
                map(_neutral_mass, self.column("precursor_mz"), self.column("precursor_charge"), self.column("polarity"))
            )
        empty = _unpack(self._slice(meta["empty"]), "B") if "empty" in meta else None
        data = self._slice(meta["at"])

        def filled(source: list) -> list:
            return source if empty is None else [value for value, skip in zip(source, empty) if not skip]

        values: list
        if kind == "scan":
            values = [f"{meta['prefix']}{scan}{meta['suffix']}" for scan in filled(self.column("scan_number"))]
        elif kind == "choice":
            values = [meta["choices"][code] for code in _unpack(data, "B")]
        elif kind == "text":
            values = json.loads(lzma.decompress(data, format=lzma.FORMAT_RAW, filters=FILTERS))
        elif kind == "float":
            values = _unpack(data, meta["code"]).tolist()
        else:
            values = _decode_integers(meta, data)
            if kind != "int":
                scale = 10 ** meta["decimals"]
                values = [value / scale for value in values]
            if kind == "window":
                values = [mz + offset for mz, offset in zip(filled(self.column("precursor_mz")), values)]
        if empty is None:
            return values
        remaining = iter(values)
        return [None if skip else next(remaining) for skip in empty]


def merge(blocks: Iterable[bytes]) -> bytes:
    combined: dict[str, list] = {name: [] for name in COLUMNS}
    for block in blocks:
        for name, values in SpectrumIndex(block).columns().items():
            combined[name].extend(values)
    return encode(combined)


def search(
    index: SpectrumIndex,
    *,
    choices: dict[str, list],
    ranges: dict[str, tuple[float | None, float | None]],
    native_id: str | None,
    sort: str,
    descending: bool,
    after: tuple[float | None, int] | None,
    limit: int,
) -> tuple[int, list[int]]:
    """Return the number of matches and the first positions after the cursor, in sort order."""
    matches: Iterable[int] = range(index.count)

    def keep(name: str, test: Callable[[Any], bool]) -> None:
        nonlocal matches
        values = index.column(name)
        matches = [position for position in matches if values[position] is not None and test(values[position])]

    for name, allowed in choices.items():
        if allowed:
            keep(name, set(allowed).__contains__)
    for name, (minimum, maximum) in ranges.items():
        if minimum is not None:
            keep(name, lambda value, low=minimum: value >= low)
        if maximum is not None:
            keep(name, lambda value, high=maximum: value <= high)
    if native_id:
        wanted = native_id.casefold()
        keep("native_id", lambda value: wanted in value.casefold())
    found = list(matches)
    values = index.column(sort)
    ordinals = index.column("ordinal")

    def order(value: float | None, ordinal: int) -> tuple[bool, float, int]:
        return (True, 0, ordinal) if value is None else (False, -value if descending else value, ordinal)

    keys = ((*order(values[position], ordinals[position]), position) for position in found)
    if after is not None:
        start = order(*after)
        keys = (key for key in keys if key[:3] > start)
    return len(found), [key[3] for key in heapq.nsmallest(limit, keys)]


class IndexCache:
    """Keep the last few indexes, because paging and stepping through scans reads the same one again."""

    def __init__(self, size: int = 4) -> None:
        self.size = size
        self._items: OrderedDict[str, SpectrumIndex] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str, load: Callable[[], bytes | None]) -> SpectrumIndex | None:
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
        data = load()
        if data is None:
            return None
        index = SpectrumIndex(data)
        with self._lock:
            self._items[key] = index
            while len(self._items) > self.size:
                self._items.popitem(last=False)
        return index
