"""Versioned and allowlisted conversion recipes."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .models import OutputFormat


CONVERTER = "rawbridge"
# Jobs queued before rawbridge replaced ProteoWizard carry this name in their snapshot.
LEGACY_CONVERTER = "msconvert"


@dataclass(frozen=True)
class Recipe:
    """A normalized conversion recipe."""

    name: str
    version: int
    output_format: OutputFormat
    arguments: tuple[str, ...]
    converter_version: str | None = None


RECIPES: dict[str, Recipe] = {
    "archival-mzml-v1": Recipe(
        name="archival-mzml-v1",
        version=1,
        output_format=OutputFormat.MZML,
        arguments=("--mzML", "--64", "--zlib"),
    ),
    "search-mgf-v1": Recipe(
        name="search-mgf-v1",
        version=1,
        output_format=OutputFormat.MGF,
        arguments=("--mgf", "--filter", "peakPicking vendor msLevel=1-", "--filter", "msLevel 2"),
    ),
    "search-ms2-v1": Recipe(
        name="search-ms2-v1",
        version=1,
        output_format=OutputFormat.MS2,
        arguments=("--ms2", "--filter", "peakPicking vendor msLevel=1-", "--filter", "msLevel 2"),
    ),
}


@dataclass(frozen=True)
class Preset:
    """Fixed settings for one search engine."""

    output_format: OutputFormat
    arguments: tuple[str, ...]


def _preset(output_format: OutputFormat, flags: tuple[str, ...], filters: tuple[str, ...]) -> Preset:
    arguments = [f"--{output_format.value}", *flags]
    for value in filters:
        arguments.extend(["--filter", value])
    return Preset(output_format, tuple(arguments))


_COMPACT_MZML = ("--32", "--mz32", "--inten32", "--zlib", "--gzip")
_CASANOVO_FILTERS = (
    "peakPicking vendor msLevel=1",
    "msLevel 2",
    "mzWindow [50,2500]",
    "MS2Denoise",
    "threshold count 200 most-intense",
    "metadataFixer",
)

PRESETS: dict[str, Preset] = {
    "sage": _preset(
        OutputFormat.MZML,
        _COMPACT_MZML,
        ("peakPicking vendor msLevel=1-", "zeroSamples removeExtra", "metadataFixer"),
    ),
    "biosaur": _preset(
        OutputFormat.MZML,
        (),
        (
            "peakPicking true 1-",
            "msLevel 1",
            "MS2Deisotope",
            "zeroSamples removeExtra",
            "threshold absolute 1 most-intense",
        ),
    ),
    "blitzff": _preset(
        OutputFormat.MZML,
        _COMPACT_MZML,
        ("peakPicking vendor msLevel=1", "msLevel 1", "zeroSamples removeExtra"),
    ),
    "casanovo": _preset(OutputFormat.MZML, ("--32",), _CASANOVO_FILTERS),
    "casanovo_mgf": _preset(OutputFormat.MGF, (), _CASANOVO_FILTERS),
}

# Settings of the retired msconvert-rs backend. Ignoring one would change what the recipe asks for.
_RETIRED_PARAMETERS = frozenset(
    {
        "stored_centroids",
        "allow_experimental",
        "allow_approximate_calibration",
        "mobility_collapse",
        "bruker_frames",
        "require_retention_time",
        "require_mobility",
        "timeout_seconds",
        "max_memory_mb",
        "max_temp_bytes",
        "max_decompressed_bytes",
        "max_peaks_per_spectrum",
    }
)


def get_recipe(name: str) -> Recipe:
    """Resolve a recipe without accepting arbitrary command arguments."""

    try:
        return RECIPES[name]
    except KeyError as error:
        choices = ", ".join(sorted(RECIPES))
        raise ValueError(f"Unknown recipe {name!r}. Available recipes: {choices}") from error


def compile_recipe(definition: dict[str, Any], overrides: dict[str, Any] | None = None) -> Recipe:
    """Compile the backend's typed recipe schema into safe rawbridge arguments."""

    if definition.get("converter") not in {CONVERTER, LEGACY_CONVERTER}:
        raise ValueError(
            f"Unsupported converter {definition.get('converter')!r}. Spectarr converts with rawbridge. "
            "Queue this job again to use the current recipe"
        )
    raw_format = str(definition.get("output_format", ""))
    formats = {value.value.lower(): value for value in OutputFormat}
    try:
        output_format = formats[raw_format.lower()]
    except KeyError as error:
        raise ValueError(f"Unsupported output format: {raw_format}") from error
    parameters = dict(definition.get("parameters") or {})
    retired = sorted(name for name in _RETIRED_PARAMETERS if parameters.get(name))
    if parameters.get("compression_level") is not None:
        retired.append("compression_level")
    if any((parameters.get("loss_policy") or {}).values()):
        retired.append("loss_policy")
    if retired:
        raise ValueError(f"Recipe uses settings that are no longer supported: {', '.join(retired)}")
    updates = dict(overrides or {})
    unknown = set(updates) - {"filters", "mz_precision", "intensity_precision", "compression", "indexed"}
    if unknown:
        raise ValueError(f"Unsupported recipe override fields: {', '.join(sorted(unknown))}")
    parameters.update(updates)
    preset_name = parameters.get("preset")
    if preset_name:
        preset = PRESETS.get(str(preset_name))
        if preset is None:
            raise ValueError(f"Unknown preset: {preset_name}")
        if preset.output_format != output_format:
            raise ValueError(f"{preset_name} produces {preset.output_format.value}, not {output_format.value}")
        return Recipe(
            name=str(definition.get("name") or preset_name),
            version=int(definition.get("revision") or 1),
            output_format=output_format,
            arguments=preset.arguments,
            converter_version=_converter_version(definition),
        )
    arguments = [f"--{output_format.value}"]
    mz_precision = _precision(parameters.get("mz_precision", 64), "m/z")
    intensity_precision = _precision(parameters.get("intensity_precision", 32), "intensity")
    arguments.extend([f"--mz{mz_precision}", f"--inten{intensity_precision}"])
    compression = parameters.get("compression", "zlib")
    if compression == "zlib":
        arguments.append("--zlib")
    elif compression == "numpress":
        arguments.extend(["--numpressLinear", "--numpressSlof"])
    elif compression != "none":
        raise ValueError(f"Unsupported compression: {compression}")
    if parameters.get("indexed", True) is False:
        arguments.append("--noindex")
    for filter_value in parameters.get("filters", []):
        arguments.extend(["--filter", _compile_filter(filter_value)])
    return Recipe(
        name=str(definition.get("name") or "api-recipe"),
        version=int(definition.get("revision") or 1),
        output_format=output_format,
        arguments=tuple(arguments),
        converter_version=_converter_version(definition),
    )


def _converter_version(definition: dict[str, Any]) -> str | None:
    if definition.get("converter") == LEGACY_CONVERTER:
        # An msconvert version says nothing about the rawbridge release that runs the job now.
        return None
    value = definition.get("converter_version")
    return str(value) if value else None


def _precision(value: Any, label: str) -> int:
    if value not in {32, 64}:
        raise ValueError(f"{label} precision must be 32 or 64")
    return int(value)


def _compile_filter(filter_value: Any) -> str:
    if not isinstance(filter_value, dict):
        raise ValueError("Conversion filters must be typed objects")
    kind = filter_value.get("kind")
    if kind == "peak_picking":
        algorithm = str(filter_value.get("algorithm", "vendor"))
        if not algorithm.replace("_", "").replace("-", "").isalnum():
            raise ValueError("Invalid peak picking algorithm")
        levels = _levels(filter_value.get("ms_levels", [1, 2]))
        return f"peakPicking {algorithm} msLevel={levels}"
    if kind == "ms_level":
        return f"msLevel {_levels(filter_value.get('levels'))}"
    if kind == "threshold":
        threshold_type = filter_value.get("threshold_type")
        orientation = filter_value.get("orientation", "most-intense")
        if threshold_type not in {"count", "absolute", "relative"}:
            raise ValueError("Invalid threshold type")
        if orientation not in {"most-intense", "least-intense"}:
            raise ValueError("Invalid threshold orientation")
        value = float(filter_value["value"])
        if not math.isfinite(value) or value < 0:
            raise ValueError("Threshold value must be finite and nonnegative")
        # A relative threshold is a fraction of the base peak intensity.
        threshold_name = "bpi-relative" if threshold_type == "relative" else threshold_type
        return f"threshold {threshold_name} {value:g} {orientation}"
    raise ValueError(f"Unsupported conversion filter: {kind}")


def _levels(value: Any) -> str:
    if not isinstance(value, list) or not value:
        raise ValueError("MS levels must be a nonempty list")
    levels = sorted({int(level) for level in value})
    if any(level < 1 or level > 10 for level in levels):
        raise ValueError("MS levels must be between 1 and 10")
    if len(levels) == 1:
        return str(levels[0])
    if levels != list(range(levels[0], levels[-1] + 1)):
        raise ValueError("MS levels must form a continuous range")
    return f"{levels[0]}-{levels[-1]}"
