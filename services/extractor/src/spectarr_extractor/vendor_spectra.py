"""Read vendor acquisitions through rawbridge, for extraction and viewing alike."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

from .providers.base import ProviderUnavailable


VENDOR_FORMATS = frozenset(
    {"raw", "wiff", "wiff2", "d", "tdf", "lcd", "uimf", "mbi", "vendor_directory"}
)
_THERMO_MAGIC = b"\x01\xa1" + "Finnigan".encode("utf-16-le")
_SCAN_NUMBER = re.compile(r"(?:^|\s)scan=(\d+)(?!\S)")
_ACTIVATION_NAMES = {"ethcd": "EThcD", "etcid": "ETciD"}


def rawbridge_module() -> ModuleType:
    try:
        import rawbridge
    except ImportError as error:
        raise ProviderUnavailable(
            f"Reading vendor files needs the rawbridge Python package: {error}"
        ) from error
    return rawbridge


def acquisition_path(path: Path) -> Path:
    if path.is_dir():
        # A SCIEX run is stored as a folder that holds its .wiff file and the companions.
        return next((item for item in path.iterdir() if item.suffix.lower() == ".wiff" and item.is_file()), path)
    return path


def open_run(path: Path) -> Any:
    """Open an acquisition with the settings shared by the index and the viewer."""
    settings: dict[str, Any] = {}
    path = acquisition_path(path)
    if path.is_file():
        with path.open("rb") as stream:
            if stream.read(len(_THERMO_MAGIC)) == _THERMO_MAGIC:
                # Thermo stores centroids beside most profiles. Picking covers the
                # few scans without them, which would otherwise come back empty.
                settings = {"peak_picking": {"enabled": True}}
    return rawbridge_module().open(path, settings=settings)


def scan_number(native_id: str | None) -> int | None:
    match = _SCAN_NUMBER.search(native_id or "")
    return int(match.group(1)) if match else None


def activation_type(precursor: Any) -> str | None:
    methods = getattr(precursor, "activation", None) or ()
    return "+".join(_ACTIVATION_NAMES.get(name, name.upper()) for name in methods) or None


def polarity(spectrum: Any) -> str | None:
    return spectrum.polarity if spectrum.polarity in {"positive", "negative"} else None


class VendorSpectrumReader:
    """Adapt a rawbridge run to the application's spectrum transport."""

    def __init__(self, path: Path) -> None:
        self.errors = rawbridge_module().Error
        try:
            self.run = open_run(path)
        except self.errors as error:
            raise RuntimeError(str(error)) from error
        self.ms1 = VendorSpectrumLookup(self, 1)
        self.ms2 = VendorSpectrumLookup(self, 2)

    def __enter__(self) -> VendorSpectrumReader:
        return self

    def __exit__(self, *_args: object) -> None:
        self.run.close()


class VendorSpectrumLookup:
    """Spectra of one MS level, by native ID or by position within the level."""

    positional = True

    def __init__(self, reader: VendorSpectrumReader, ms_level: int) -> None:
        self.reader = reader
        self.ms_level = ms_level
        self._indices: list[int] | None = None

    def __getitem__(self, key: int | str) -> Any:
        run = self.reader.run
        try:
            if isinstance(key, str):
                index = run.find(key)
                if index is None:
                    raise KeyError(key)
            else:
                if self._indices is None:
                    self._indices = [
                        header.index for header in run.headers() if header.ms_level == self.ms_level
                    ]
                index = self._indices[key]
            spectrum = run[index]
        except self.reader.errors as error:
            raise RuntimeError(str(error)) from error
        if spectrum.ms_level != self.ms_level:
            raise KeyError(key)
        return to_spectrum(spectrum)

    def __iter__(self) -> Iterator[Any]:
        try:
            for spectrum in self.reader.run.ms_level(self.ms_level):
                yield to_spectrum(spectrum)
        except self.reader.errors as error:
            raise RuntimeError(str(error)) from error


def _mobility_type(mobility: Any) -> str | None:
    if mobility is None:
        return None
    return "ook0" if mobility.unit == "inverse_k0_vs_per_cm2" else "drift_time_ms"


def to_spectrum(record: Any) -> Any:
    """Preserve identity and arrays without aggregating frames or precursors."""
    from spxtacular import MsnSpectrum, Precursor

    mobility = record.ion_mobility
    precursors = [
        Precursor(
            precursor_mz=precursor.mz,
            intensity=precursor.intensity or 0.0,
            charge=precursor.charge,
            im=precursor.ion_mobility.value if precursor.ion_mobility else None,
            im_type=_mobility_type(precursor.ion_mobility),
            is_monoisotopic=None,
        )
        for precursor in record.precursors
        if precursor.mz is not None
    ]
    first = record.precursors[0] if record.precursors else None
    return MsnSpectrum(
        mz=record.mz,
        intensity=record.intensity,
        im=mobility.values if mobility is not None else None,
        im_type=_mobility_type(mobility),
        scan_number=scan_number(record.native_id),
        native_id=record.native_id,
        ms_level=record.ms_level,
        rt=record.rt,
        spectrum_type="centroid" if record.centroided else "profile",
        polarity=polarity(record),
        injection_time=record.injection_time_ms,
        total_ion_current=record.tic,
        mz_range=record.scan_window,
        precursors=precursors or None,
        collision_energy=getattr(first, "collision_energy", None),
        activation_type=activation_type(first),
        isolation_mz_range=getattr(first, "isolation_window", None),
    )
