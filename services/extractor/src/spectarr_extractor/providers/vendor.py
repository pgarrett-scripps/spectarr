"""Vendor acquisitions, read by rawbridge."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..models import ExtractionResult, SpectrumObservation, SummaryBuilder
from ..vendor_spectra import (
    VENDOR_FORMATS,
    activation_type,
    open_run,
    polarity,
    rawbridge_module,
    scan_number,
)
from .base import ProviderError, ProviderUnavailable, normalized_format


class RawbridgeProvider:
    name = "rawbridge"
    optional = False

    @property
    def version(self) -> str:
        try:
            return str(rawbridge_module().__version__)
        except ProviderUnavailable:
            return "unavailable"

    def supports(self, path: Path, declared_format: str | None = None) -> bool:
        return normalized_format(path, declared_format).lower() in VENDOR_FORMATS

    def extract(
        self,
        path: Path,
        declared_format: str | None = None,
        on_spectrum: Callable[[SpectrumObservation], None] | None = None,
    ) -> ExtractionResult:
        errors = rawbridge_module().Error
        builder = SummaryBuilder(on_spectrum=on_spectrum)
        unreadable = 0
        first_failure: Exception | None = None
        detector_spectra = 0
        try:
            run = open_run(path)
        except (errors, OSError, ValueError) as error:
            raise ProviderError(f"rawbridge could not open the acquisition: {error}") from error
        with run:
            reader_format = run.format
            for index in range(len(run)):
                try:
                    spectrum = run[index]
                except errors as error:
                    unreadable += 1
                    first_failure = first_failure or error
                    continue
                if spectrum.ms_level < 1:
                    detector_spectra += 1
                    continue
                builder.add(_observation(spectrum))
        if unreadable and not builder.spectrum_count:
            raise ProviderError(f"rawbridge could not read any spectrum: {first_failure}")
        summary, warnings = builder.finish()
        if unreadable:
            warnings.append(f"{unreadable} spectra could not be read, first error: {first_failure}")
        if detector_spectra:
            warnings.append(f"Left out {detector_spectra} UV detector spectra")
        return ExtractionResult(
            self.name,
            self.version,
            normalized_format(path, declared_format),
            {"reader_format": reader_format},
            summary,
            warnings,
        )


def _observation(spectrum: Any) -> SpectrumObservation:
    mz, intensity = spectrum.mz, spectrum.intensity
    count = len(mz)
    precursor = spectrum.precursors[0] if spectrum.precursors else None
    peak_mobility, scan_mobility = spectrum.ion_mobility, spectrum.scan_ion_mobility
    mobility = peak_mobility or scan_mobility
    base_peak = int(intensity.argmax()) if count else None
    tic = spectrum.tic
    if tic is None:
        tic = float(intensity.sum(dtype="float64"))
    return SpectrumObservation(
        native_id=spectrum.native_id,
        scan_number=scan_number(spectrum.native_id),
        ms_level=spectrum.ms_level,
        retention_time_seconds=spectrum.rt,
        polarity=polarity(spectrum),
        representation="centroid" if spectrum.centroided else "profile",
        peak_count=count,
        # With ion mobility the peaks can be ordered by mobility, not m/z.
        mz_min=float(mz.min()) if count else None,
        mz_max=float(mz.max()) if count else None,
        tic=tic,
        bpc=float(intensity[base_peak]) if base_peak is not None else None,
        base_peak_mz=float(mz[base_peak]) if base_peak is not None else None,
        precursor_mz=getattr(precursor, "mz", None),
        precursor_charge=getattr(precursor, "charge", None),
        collision_energy=getattr(precursor, "collision_energy", None),
        activation_type=activation_type(precursor),
        ion_mobility=scan_mobility.value if scan_mobility is not None else None,
        ion_mobility_min=float(peak_mobility.values.min()) if peak_mobility is not None and count else None,
        ion_mobility_max=float(peak_mobility.values.max()) if peak_mobility is not None and count else None,
        ion_mobility_unit=mobility.unit if mobility is not None else None,
        ion_mobility_present=mobility is not None,
        isolation_target_mz=getattr(precursor, "isolation_target_mz", None),
        isolation_lower_offset=getattr(precursor, "isolation_lower_offset", None),
        isolation_upper_offset=getattr(precursor, "isolation_upper_offset", None),
    )
