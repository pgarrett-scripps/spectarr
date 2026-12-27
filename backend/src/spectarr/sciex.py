"""SCIEX runs are a .wiff file with companions beside it, stored as one folder named after the .wiff file."""

from __future__ import annotations

from pathlib import Path

SCAN_SUFFIX = ".wiff.scan"
# The .wiff.scan file holds the spectra. The other companions are optional.
COMPANION_SUFFIXES = (SCAN_SUFFIX, ".wiff.mtd", ".wiff2", ".timeseries.data")


def sciex_files(run: Path) -> list[Path]:
    """List the .wiff file and the companions beside it."""
    names = {f"{run.stem}{suffix}".casefold() for suffix in (".wiff", *COMPANION_SUFFIXES)}
    return sorted(path for path in run.parent.iterdir() if path.name.casefold() in names)


def require_sciex_run(filename: str, manifest: dict | None) -> None:
    """Refuse a part of a SCIEX run, which nothing could open."""
    name = filename.casefold()
    if name.endswith((".wiff.scan", ".wiff.mtd")):
        raise ValueError(f"{filename} is a part of a SCIEX run. Import the .wiff file, which brings it along")
    if not name.endswith(".wiff"):
        return
    names = {str(item["path"]).casefold() for item in (manifest or {}).get("files", [])}
    if not {name, f"{name}.scan"} <= names:
        raise ValueError(f"{filename} is a SCIEX run and needs {filename}.scan. 'spectarr push' sends both")


def require_sciex_source(source: Path) -> None:
    """Check a file or folder on the server before it is read."""
    if source.is_dir():
        files = [path.relative_to(source).as_posix() for path in source.rglob("*")]
    else:
        files = [path.name for path in sciex_files(source)]
    require_sciex_run(source.name, {"files": [{"path": path} for path in files]})


def is_sciex_run(artifact) -> bool:
    return artifact.bundle_manifest is not None and artifact.original_filename.casefold().endswith(".wiff")
