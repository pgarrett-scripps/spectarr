"""Fill a folder with links to a project's original files in the Spectarr library.

The library holds everything this needs. The server is only asked where the library is, to connect it the first time.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import Any

from .library_mount import CATALOG, connect_library, is_connected
from .transfer import TransferError, choose, load_settings, report, save_settings

LIBRARY_SCHEMA = "spectarr.library/v2"
# Remembers which run each link belongs to, so that a later run can repair it.
RECORD = ".spectarr-links.json"
BLOCK = 4 * 1024 * 1024
Files = dict[str, tuple[int, int]]


def read_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != LIBRARY_SCHEMA:
        raise TransferError(f"{path} has an unknown layout. Update the spectarr command")
    return data


def find_library(wanted: Path | None) -> Path:
    chosen = wanted or os.environ.get("SPECTARR_LIBRARY")
    if not chosen:
        saved = load_settings().get("library")
        return Path(saved) if saved and is_connected(Path(saved)) else connect_library()
    # A link that names the mount stays in use, so only the dots are removed here.
    library = Path(os.path.abspath(Path(chosen).expanduser()))
    if not is_connected(library):
        raise TransferError(f"The Spectarr library is not mounted at {library} ({CATALOG} is missing)")
    return library


def pick(kind: str, items: list[dict], wanted: str) -> dict:
    found = choose(kind, items, wanted)
    if found is None:
        names = ", ".join(sorted(item["name"] for item in items)) or "none"
        raise TransferError(f"No {kind} {wanted!r} in the library. There is: {names}")
    return found


def library_path(library: Path, relative: str) -> Path:
    parts = PurePosixPath(relative)
    if parts.is_absolute() or ".." in parts.parts or not parts.parts:
        raise TransferError(f"The library lists an unsafe path: {relative!r}")
    return library / parts


def original_files(library: Path, item: dict) -> list[tuple[str, Path, bool]]:
    """Give the name, place and kind of each original. A stored SCIEX folder is several files side by side."""
    target = library_path(library, item["library_path"])
    if item["is_directory"] and item["format"] == "WIFF" and target.is_dir():
        return [(path.name, path, False) for path in sorted(target.iterdir())]
    return [(item["original_filename"], target, item["is_directory"])]


def plan_links(library: Path, manifest: dict, experiment: str | None) -> list[dict]:
    """List the wanted links, and stop when two runs need the same name."""
    runs = manifest["runs"]
    if experiment is not None:
        chosen = pick("experiment", manifest["experiments"], experiment)["id"]
        runs = [run for run in runs if run["experiment_id"] == chosen]
    links: dict[str, dict] = {}
    for run in runs:
        originals = [item for item in run["artifacts"] if item["role"] == "source"]
        if not originals:
            print(f"spectarr: {run['name']} has no original file in the library", file=sys.stderr)
        for name, target, is_directory in (entry for item in originals for entry in original_files(library, item)):
            if name in {"", ".", "..", RECORD} or Path(name).name != name:
                raise TransferError(f"Run {run['id']} has an unsafe file name: {name!r}")
            if name in links:
                raise TransferError(
                    f"Two runs would both be linked as {name}: {links[name]['run_id']} and {run['id']}. "
                    "Nothing was changed. Choose one experiment with --experiment"
                )
            links[name] = {
                "name": name, "run_id": run["id"], "is_directory": is_directory, "target": target,
            }
    if not links:
        raise TransferError("No original files to link")
    return list(links.values())


def list_files(root: Path) -> Files:
    """Map each file to its size and modification time. Links and special files are refused."""
    if not root.is_dir():
        found = root.lstat()
        if not stat.S_ISREG(found.st_mode):
            raise TransferError(f"{root} is not a regular file")
        return {"": (found.st_size, found.st_mtime_ns)}

    def stop(error: OSError) -> None:
        raise error

    files: Files = {}
    for folder, folders, names in os.walk(root, onerror=stop):
        for name in (*folders, *names):
            path = Path(folder, name)
            found = path.lstat()
            if stat.S_ISREG(found.st_mode):
                files[path.relative_to(root).as_posix()] = (found.st_size, found.st_mtime_ns)
            elif not stat.S_ISDIR(found.st_mode):
                raise TransferError(f"{path} is a link or a special file")
    return files


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(BLOCK):
            digest.update(block)
    return digest.hexdigest()


def some(names: list[str]) -> str:
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def verify_copy(path: Path, target: Path) -> Files:
    """Read both copies in full and compare them. Returns the files that were compared."""
    if path.is_dir() != target.is_dir():
        raise TransferError("Kept: one copy is a file and the other is a folder")
    if os.path.samefile(path, target):
        raise TransferError("Kept: this is the library copy itself")
    files, wanted = list_files(path), list_files(target)
    problems = {
        "only here": sorted(files.keys() - wanted.keys()),
        "only in the library": sorted(wanted.keys() - files.keys()),
        "different size": sorted(name for name in files.keys() & wanted.keys() if files[name][0] != wanted[name][0]),
    }
    found = [f"{reason}: {some(names)}" for reason, names in problems.items() if names]
    if found:
        raise TransferError("Kept: it does not match the library copy. " + ". ".join(found))
    with ThreadPoolExecutor(2) as pool:
        for name in files:
            here, there = pool.map(sha256, (path / name, target / name) if name else (path, target))
            if here != there:
                raise TransferError(f"Kept: it does not match the library copy. Different SHA-256: {name or path.name}")
    return files


def delete_copy(path: Path) -> None:
    if not path.is_dir():
        path.unlink()
        return
    # Vendor software can leave read-only folders, which cannot be emptied.
    path.chmod(path.stat().st_mode | stat.S_IRWXU)
    for folder, _, _ in os.walk(path):
        for name in os.listdir(folder):
            item = Path(folder, name)
            if item.is_dir() and not item.is_symlink():
                item.chmod(item.stat().st_mode | stat.S_IRWXU)
    shutil.rmtree(path)


def set_link(path: Path, target: Path) -> None:
    """Create or change a link in one step. Anything other than a link stays in place."""
    if not path.is_symlink():
        path.symlink_to(target)
        return
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".spectarr-") as folder:
        fresh = Path(folder, "link")
        fresh.symlink_to(target)
        os.replace(fresh, path)


def replace_copy(path: Path, aside: Path, target: Path, files: Files) -> None:
    """Swap a verified copy for a link. The copy is deleted only after the link works."""
    path.rename(aside)
    try:
        if list_files(aside) != files:
            raise TransferError("Kept: it changed while it was being compared")
        path.symlink_to(target)
        if not os.path.samefile(path, target):
            raise TransferError("Kept: the new link does not lead to the library copy")
    except BaseException:
        if path.is_symlink():
            path.unlink()
        aside.rename(path)
        raise
    try:
        delete_copy(aside)
    except OSError as error:
        raise TransferError(f"Linked, but the old copy could not be deleted completely. Delete {aside}: {error}") from error


def link_one(directory: Path, item: dict, record: dict[str, dict], replace: bool, dry_run: bool) -> str:
    """Bring one link up to date and return what was done."""
    path, target = directory / item["name"], item["target"]
    aside = directory / f".{item['name']}.spectarr-old"
    if os.path.lexists(aside):
        raise TransferError(f"An earlier replacement was interrupted and left {aside}. Check it, then delete it")
    if not (target.is_dir() if item["is_directory"] else target.is_file()):
        raise TransferError(f"Missing from the library: {target}")
    action = "linked"
    if path.is_symlink():
        current = os.readlink(path)
        if current == str(target):
            return "unchanged"
        known = record.get(item["name"])
        if known is None or known["target"] != current:
            raise TransferError(f"Kept: this command did not make this link. It leads to {current}")
        if known["run_id"] != item["run_id"]:
            raise TransferError(f"Kept: it links to another run ({known['run_id']}). Delete the link to use {item['run_id']}")
        action = "repaired"
    elif path.exists():
        if not replace:
            raise TransferError(f"Kept: a real {'folder' if path.is_dir() else 'file'} is in the way. --replace-verified can replace it")
        files = verify_copy(path, target)
        if not dry_run:
            replace_copy(path, aside, target, files)
        return "replaced"
    if not dry_run:
        set_link(path, target)
    return action


def load_record(directory: Path) -> dict[str, dict]:
    path = directory / RECORD
    return json.loads(path.read_text(encoding="utf-8"))["links"] if path.is_file() else {}


def save_record(directory: Path, record: dict[str, dict]) -> None:
    text = json.dumps({"links": record}, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    temporary = directory / f"{RECORD}.tmp"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, directory / RECORD)


def link(arguments: argparse.Namespace) -> int:
    if os.name != "posix":
        raise TransferError("spectarr link works on Linux and macOS only")
    library = find_library(arguments.library)
    project = pick("project", read_json(library / CATALOG)["projects"], arguments.project)
    items = plan_links(library, read_json(library_path(library, project["manifest"])), arguments.experiment)
    directory = Path(os.path.abspath(arguments.directory.expanduser()))
    if directory.resolve().is_relative_to(library.resolve()):
        raise TransferError("Choose a folder outside the library")
    if directory.exists() and not directory.is_dir():
        raise TransferError(f"Not a folder: {directory}")
    if not os.statvfs(library).f_flag & os.ST_RDONLY:
        print("spectarr: the library is mounted with write access. Programs can change the originals through these links", file=sys.stderr)
    record = load_record(directory)
    if not arguments.dry_run:
        directory.mkdir(parents=True, exist_ok=True)
        if arguments.library:
            save_settings(library=str(library))
    failed = 0
    for number, item in enumerate(items, 1):
        name = item["name"]
        result: dict[str, Any] = {"link": str(directory / name), "target": str(item["target"]), "run_id": item["run_id"]}
        if arguments.replace_verified:
            print(f"[{number}/{len(items)}] {name}", file=sys.stderr)
        try:
            action = link_one(directory, item, record, arguments.replace_verified, arguments.dry_run)
            result["action"] = action
        except (TransferError, OSError) as error:
            failed += 1
            result["error"] = action = str(error)
        if arguments.dry_run:
            result["dry_run"] = True
            if "error" not in result and action != "unchanged":
                action = f"would be {action}"
        elif os.path.islink(directory / name) and os.readlink(directory / name) == str(item["target"]):
            entry = {"run_id": item["run_id"], "target": str(item["target"])}
            if record.get(name) != entry:
                record[name] = entry
                save_record(directory, record)
        report(result, arguments.json, f"{name}: {action}")
    return 1 if failed else 0
