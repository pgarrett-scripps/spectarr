"""Send files to Spectarr and fetch them back with rsync.

File data goes straight to the storage server. The Spectarr API only handles the import request.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib import parse
from uuid import NAMESPACE_URL, uuid5

from . import __version__
from .api import ApiError, SpectarrAgentApi
from .config import DEFAULT_FILE_SUFFIXES, AgentConfig
from .discovery import AcquisitionChanged, AcquisitionScanner, Candidate, Snapshot, bundle_files, hash_file, sciex_run

TRANSFER_ATTEMPTS = 6
IMPORT_WAIT_SECONDS = 6 * 3600
COMPRESSED_SUFFIXES = (".mzml.gz", ".mgf.gz", ".ms2.gz")
# rsync exit codes that a later attempt can fix: network, timeout, partial transfer.
RETRY_CODES = {10, 11, 12, 23, 24, 30, 35, 255}


class TransferError(RuntimeError):
    """A problem that the person running the command can act on."""


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "spectarr" / "client.json"


def load_settings() -> dict[str, str]:
    path = config_path()
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def load_login() -> tuple[str, str]:
    saved = load_settings()
    url = os.environ.get("SPECTARR_URL") or saved.get("url")
    token = os.environ.get("SPECTARR_API_KEY") or saved.get("token")
    if not url or not token:
        raise TransferError("Not logged in. Run: spectarr login https://your-server")
    return url, token


def save_settings(**values: str) -> Path:
    path = config_path()
    settings = {**load_settings(), **values}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.unlink(missing_ok=True)
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as stream:
        json.dump(settings, stream)
    os.replace(temporary, path)
    return path


class Client:
    """The few API calls that the commands need."""

    def __init__(self, url: str, token: str, timeout_seconds: float = 60.0) -> None:
        self.api = SpectarrAgentApi(url, timeout_seconds)
        self.token = token

    def get(self, path: str, **query: Any) -> Any:
        suffix = f"?{parse.urlencode(query)}" if query else ""
        return self.api._request("GET", f"/api/v1/{path}{suffix}", token=self.token, expect_object=False)[0]

    def patch(self, path: str, payload: dict[str, Any]) -> dict:
        return self.api._request("PATCH", f"/api/v1/{path}", token=self.token, json_body=payload)[0]

    def post(self, path: str, payload: dict[str, Any], key: str | None = None) -> dict:
        headers = {"Idempotency-Key": key} if key else None
        return self.api._request("POST", f"/api/v1/{path}", token=self.token, headers=headers, json_body=payload)[0]

    def all(self, path: str, **query: Any) -> list[dict]:
        items: list[dict] = []
        while True:
            page = self.get(path, **query, offset=len(items), limit=500)
            items.extend(page)
            if len(page) < 500:
                return items

    def find(self, path: str, identifier: str) -> dict | None:
        try:
            return self.get(f"{path}/{parse.quote(identifier, safe='')}")
        except ApiError as error:
            if error.status == 404:
                return None
            raise


def choose(kind: str, items: list[dict], wanted: str | None) -> dict | None:
    """Find an item by ID or name. Without a name, accept the only one there is."""
    if wanted is None:
        if len(items) == 1:
            return items[0]
    else:
        matches = [item for item in items if item["id"] == wanted] or [
            item for item in items if item["name"].casefold() == wanted.casefold()
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise TransferError(f"Several {kind}s are named {wanted!r}. Use the ID: " + ", ".join(m["id"] for m in matches))
    return None


def resolve_experiment(client: Client, project: str | None, experiment: str | None, create: bool) -> dict:
    projects = client.all("projects")
    if project is None and experiment is not None:
        found = client.find("experiments", experiment)
        if found is not None:
            return found
    target = choose("project", projects, project)
    if target is None:
        if not (create and project):
            names = ", ".join(sorted(item["name"] for item in projects)) or "none"
            raise TransferError(f"Choose a project with --project. Projects: {names}. Add --create to make a new one")
        target = client.post("projects", {"name": project})
    experiments = client.all("experiments", project_id=target["id"])
    found = choose("experiment", experiments, experiment)
    if found is None:
        if not (create and experiment):
            names = ", ".join(sorted(item["name"] for item in experiments)) or "none"
            raise TransferError(
                f"Choose an experiment with --experiment. Experiments in {target['name']}: {names}. "
                "Add --create to make a new one"
            )
        found = client.post("experiments", {"project_id": target["id"], "name": experiment})
    return found


def find_acquisitions(paths: list[Path]) -> tuple[AcquisitionScanner, list[Candidate]]:
    config = AgentConfig("http://localhost", (Path("."),), Path("unused"))
    scanner = AcquisitionScanner(replace(config, file_suffixes=(*DEFAULT_FILE_SUFFIXES, ".gz")))
    found: dict[Path, Candidate] = {}
    for path in paths:
        path = path.expanduser()
        if not path.exists():
            raise TransferError(f"Not found: {path}")
        if path.is_file():
            resolved = sciex_run(path.resolve())
            is_sciex = resolved.suffix.lower() == ".wiff"
            found[resolved] = Candidate(resolved, "bundle", "WIFF") if is_sciex else Candidate(resolved, "file", "")
            continue
        # A resolved root lets people name a link to a folder. Links inside it are not followed.
        scanner.config = replace(scanner.config, watch_paths=(path.resolve(),))
        candidates = [
            item for item in scanner.discover()
            if item.path.suffix.lower() != ".gz" or item.path.name.lower().endswith(COMPRESSED_SUFFIXES)
        ]
        if scanner.errors:
            raise TransferError(scanner.errors[0])
        if not candidates:
            raise TransferError(f"No mass spectrometry files in {path}")
        found.update((item.path, item) for item in candidates)
    return scanner, list(found.values())


def run_rsync(arguments: list[str], *, quiet: bool, sleep: Callable[[float], None] = time.sleep) -> None:
    executable = shutil.which("rsync")
    if executable is None:
        raise TransferError("rsync is not installed on this computer")
    command = [
        executable, "-rt", "--timeout=120",
        "-e", "ssh -o BatchMode=yes -o ConnectTimeout=20",
        *([] if quiet else ["--info=progress2"]), *arguments,
    ]
    for attempt in range(1, TRANSFER_ATTEMPTS + 1):
        # rsync progress goes to the terminal, and results alone go to standard output.
        code = subprocess.run(command, stdout=sys.stderr, check=False).returncode
        if code == 0:
            return
        if code not in RETRY_CODES or attempt == TRANSFER_ATTEMPTS:
            raise TransferError(f"rsync failed with exit code {code}")
        sleep(min(60, 2**attempt))


def request_import(
    client: Client, payload: dict[str, Any], key: str, sleep: Callable[[float], None] = time.sleep
) -> dict | None:
    """Ask for the import and wait for it. Returns None when the file still has to be sent."""
    deadline = time.monotonic() + IMPORT_WAIT_SECONDS
    failures = 0
    while True:
        try:
            return client.post("incoming/import", payload, key)
        except ApiError as error:
            if error.status == 404 and "incoming folder" in error.detail:
                return None
            # A proxy may stop waiting for a large file. The same key finds the finished import.
            busy = "retry-after" in error.headers
            failures = 0 if busy else failures + 1
            if not busy and (not error.retryable or failures > 20) or time.monotonic() > deadline:
                raise
            sleep(5)


def read_values(items: list[str]) -> dict[str, Any]:
    """Turn dataset=PXD000001 organism="Homo sapiens" into the fields of an API request."""
    values: dict[str, str] = {}
    for item in items:
        # A factor value may contain an equals sign, but its name cannot.
        name, separator, value = item.partition("=")
        if not separator or not name.strip():
            raise TransferError(f"Write {item!r} as NAME=VALUE, for example organism=\"Homo sapiens\"")
        values[name.strip().casefold()] = value.strip()
    dataset = values.pop("dataset", None)
    return {"values": values, **({} if dataset is None else {"dataset": dataset})}


def push_one(
    client: Client, target: str, experiment: dict, item: Candidate, snapshot: Snapshot, quiet: bool, about: dict[str, Any]
) -> dict:
    name = item.path.name
    identity = json.dumps(["spectarr-push", experiment["id"], name, snapshot.signature])
    key = str(uuid5(NAMESPACE_URL, identity))
    payload = {
        "path": f"{key}/{name}",
        "experiment_id": experiment["id"],
        "expected_bytes": snapshot.byte_size,
        "expected_files": snapshot.file_count,
        **about,
    }
    artifact = request_import(client, payload, key)
    if artifact is not None:
        return artifact
    separator = "" if target.endswith((":", "/")) else "/"
    sources, folder = [item.path], key
    if item.format == "WIFF":
        # The files of a SCIEX run travel in a folder with the name of the run.
        sources, folder = [path for _, path in bundle_files(item.path)], f"{key}/{name}"
    # Each push has its own folder, so a partial file there cannot mix with another transfer.
    # Vendor software can leave read-only folders, which the server could not empty after the import.
    run_rsync(["--partial", "--mkpath", "--chmod=u+w", "--", *map(str, sources), f"{target}{separator}{folder}/"], quiet=quiet)
    artifact = request_import(client, payload, key)
    if artifact is None:
        raise TransferError("The file did not arrive completely. It may have changed while it was sent")
    return artifact


def push(client: Client, arguments: argparse.Namespace) -> int:
    about = read_values(arguments.set)
    scanner, items = find_acquisitions(arguments.paths)
    target = client.get("incoming").get("rsync_incoming")
    if not target:
        raise TransferError("This server has no direct transfer set up (SPECTARR_RSYNC_INCOMING)")
    experiment = resolve_experiment(client, arguments.project, arguments.experiment, arguments.create)
    failed = 0
    for number, item in enumerate(items, 1):
        result: dict[str, Any] = {"file": str(item.path)}
        print(f"[{number}/{len(items)}] {item.path.name}", file=sys.stderr)
        try:
            snapshot = scanner.snapshot(item)
            if snapshot.blocked:
                raise TransferError(snapshot.reason or "The file is still being written")
            artifact = push_one(client, target, experiment, item, snapshot, arguments.quiet, about)
            result.update(artifact_id=artifact["id"], run_id=artifact["run_id"], sha256=artifact["sha256"])
        except (ApiError, TransferError, OSError) as error:
            if isinstance(error, ApiError) and error.status in {401, 403}:
                raise
            failed += 1
            result["error"] = str(error)
        report(result, arguments.json, f"{item.path.name}: " + (result.get("error") or f"in the library as run {result.get('run_id')}"))
    return 1 if failed else 0


def find_artifacts(client: Client, identifier: str) -> list[dict]:
    artifact = client.find("artifacts", identifier)
    if artifact is not None:
        return [artifact]
    if client.find("runs", identifier) is not None:
        runs = [identifier]
    elif client.find("experiments", identifier) is not None:
        runs = [item["id"] for item in client.all("runs", experiment_id=identifier)]
    elif client.find("projects", identifier) is not None:
        runs = [item["id"] for item in client.all("runs", project_id=identifier)]
    else:
        raise TransferError(f"No file, run, experiment or project has the ID {identifier}")
    return [item for run in runs for item in client.get(f"runs/{run}/artifacts")]


def check_way(target: Path, artifact: dict) -> None:
    """Refuse to write over a file that differs from the library. A repeated or interrupted fetch goes on."""
    manifest = artifact["bundle_manifest"]
    wanted = {target / item["path"]: item["sha256"] for item in manifest["files"]} if manifest else {target: artifact["sha256"]}
    for path, checksum in wanted.items():
        if os.path.lexists(path) and not (path.is_file() and hash_file(path)[0] == checksum):
            raise TransferError(f"Kept: {path} is in the way and differs from the library. Choose another folder with -o")


def get(client: Client, arguments: argparse.Namespace) -> int:
    chosen: dict[str, dict] = {}
    for identifier in arguments.ids:
        found = find_artifacts(client, identifier)
        # A file named directly is wanted whatever its role is.
        if len(found) != 1 or found[0]["id"] != identifier:
            wanted = arguments.format
            found = [
                item for item in found
                if item["state"] == "ready"
                and (item["format"].casefold() == wanted.casefold() if wanted else item["role"] == "source")
            ]
        chosen.update((item["id"], item) for item in found)
    if not chosen:
        raise TransferError("No matching files")
    arguments.output.mkdir(parents=True, exist_ok=True)
    output = arguments.output.resolve()
    names = Counter(item["original_filename"].casefold() for item in chosen.values())
    failed = 0
    for number, artifact in enumerate(chosen.values(), 1):
        print(f"[{number}/{len(chosen)}] {artifact['original_filename']}", file=sys.stderr)
        result: dict[str, Any] = {"artifact_id": artifact["id"], "run_id": artifact["run_id"]}
        try:
            source = client.get(f"artifacts/{artifact['id']}/access").get("rsync_source")
            if not source:
                raise TransferError("This file is not in the library, or the server has no direct transfer set up")
            name = artifact["original_filename"]
            if names[name.casefold()] > 1 or Path(name).name != name:
                # The name in the library is unique.
                name = source.rsplit("/", 1)[-1]
            target = folder = output / name
            if artifact["bundle_manifest"]:
                # The slashes make rsync fill the folder under its new name.
                source = f"{source}/"
                if artifact["format"] == "WIFF" and name == artifact["original_filename"]:
                    # A SCIEX run is stored as a folder. Its files only work side by side.
                    folder = output
            check_way(folder, artifact)
            # Library files are read-only. The fetched copy belongs to the user.
            run_rsync(
                ["--partial-dir=.rsync-partial", "--chmod=u+w", "--", source, f"{folder}{os.sep if artifact['bundle_manifest'] else ''}"],
                quiet=arguments.quiet,
            )
            result.update(file=str(target), sha256=artifact["sha256"])
        except (ApiError, AcquisitionChanged, TransferError, OSError) as error:
            failed += 1
            result["error"] = str(error)
        report(result, arguments.json, result.get("error") or result["file"])
    return 1 if failed else 0


def search_runs(client: Client, arguments: argparse.Namespace, words: str) -> list[dict]:
    query = {
        "query": words,
        "dataset": arguments.dataset,
        "instrument": arguments.instrument,
        "method": arguments.method,
        "acquired_after": arguments.after,
        "acquired_before": arguments.before,
    }
    if arguments.project:
        projects = client.all("projects")
        project = choose("project", projects, arguments.project)
        if project is None:
            names = ", ".join(sorted(item["name"] for item in projects)) or "none"
            raise TransferError(f"No project is named {arguments.project!r}. Projects: {names}")
        query["project_id"] = project["id"]
    return client.all("runs", **{key: value for key, value in query.items() if value})


def find(client: Client, arguments: argparse.Namespace) -> int:
    runs = search_runs(client, arguments, " ".join(arguments.words))
    for run in runs:
        files = [item for item in run["artifacts"] if item["role"] == "source"]
        result = {
            "run_id": run["id"],
            "run": run["name"],
            "project": run["projectName"],
            "experiment": run["experimentName"],
            "dataset": run["dataset"],
            **run["about"],
            "instrument": run["instrument"],
            "method": run["acquisitionMethod"],
            "acquired_at": run["acquiredAt"],
            "bytes": sum(item["sizeBytes"] for item in files),
            "files": [item["name"] for item in files],
        }
        date = (result["acquired_at"] or "no date")[:10]
        known = ", ".join(result[key] for key in ("organism", "tissue", "disease") if key in result)
        text = "  ".join([run["id"], date, result["method"] or "-", result["instrument"] or "-", known or "-", run["projectName"], run["name"]])
        report(result, arguments.json, text)
    print(f"{len(runs)} runs", file=sys.stderr)
    return 0


def set_values(client: Client, arguments: argparse.Namespace) -> int:
    about = read_values(arguments.values)
    filters = [arguments.query, arguments.project, arguments.dataset, arguments.instrument, arguments.method, arguments.after, arguments.before]
    if bool(arguments.run) == any(filters):
        raise TransferError("Choose runs with --run, or with --query, --project, --dataset and the other filters")
    chosen = {run: run for run in arguments.run} or {
        run["id"]: f"{run['id']}  {run['projectName']}  {run['name']}" for run in search_runs(client, arguments, arguments.query or "")
    }
    if not chosen:
        raise TransferError("No matching runs")
    if arguments.dry_run:
        print("\n".join(chosen.values()))
        print(f"{len(chosen)} runs would change", file=sys.stderr)
        return 0
    client.patch("runs/values", {"run_ids": list(chosen), **about})
    print(f"{len(chosen)} runs changed", file=sys.stderr)
    return 0


def sdrf(client: Client, arguments: argparse.Namespace) -> int:
    runs = search_runs(client, arguments, " ".join(arguments.words))
    if not runs:
        raise TransferError("No matching runs")
    result = client.post("runs/sdrf", {"run_ids": [run["id"] for run in runs]})
    if arguments.output:
        arguments.output.write_text(result["content"], encoding="utf-8")
    else:
        print(result["content"], end="")
    for item in result["missing"]:
        print(f"Missing in {item['rows']} of {result['rows']} rows: {item['name']}", file=sys.stderr)
    for item in result["messages"]:
        if item["severity"] == "error":
            print(f"Error: {item['message']}", file=sys.stderr)
    print(f"{result['runs']} runs, {'valid' if result['valid'] else 'not valid yet'} SDRF", file=sys.stderr)
    return 0


def report(result: dict, as_json: bool, text: str) -> None:
    print(json.dumps(result) if as_json else text, flush=True)


def login(arguments: argparse.Namespace) -> int:
    url = arguments.url.rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise TransferError("The address must start with http:// or https://")
    token = (getpass.getpass("API token: ") if sys.stdin.isatty() else sys.stdin.readline()).strip()
    if not token:
        raise TransferError("No token given")
    Client(url, token).get("projects", limit=1)
    print(f"Logged in. Saved to {save_settings(url=url, token=token)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="spectarr", description="Send files to Spectarr, describe them, find them, and fetch them back")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    command = commands.add_parser("login", help="Save the server address and an API token")
    command.add_argument("url")

    command = commands.add_parser("push", help="Send files, vendor folders, or a folder that contains them")
    command.add_argument("paths", nargs="+", type=Path)
    command.add_argument("--project", help="Project name or ID")
    command.add_argument("--experiment", help="Experiment name or ID")
    command.add_argument("--create", action="store_true", help="Create the project or experiment if it is missing")
    command.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="What is known about these files, such as dataset=PXD000001 or organism=\"Homo sapiens\". Can be repeated")

    fetch = commands.add_parser("get", help="Fetch files by artifact, run, experiment or project ID")
    fetch.add_argument("ids", nargs="+")
    fetch.add_argument("-o", "--output", type=Path, default=Path("."))
    fetch.add_argument("--format", help="Fetch this format, such as mzML, instead of the original files")

    search = commands.add_parser("find", help="Search the library. Give the printed run IDs to spectarr get")

    change = commands.add_parser("set", help="Set what is known about runs", description=(
        "Set values on chosen runs. Names: dataset, sample, organism, tissue, disease, cell type, cell line, donor, condition, label, "
        "enzyme, fraction, instrument, method, date, or an SDRF column such as characteristics[age]. NAME= removes a value that was set before."
    ))
    change.add_argument("values", nargs="+", metavar="NAME=VALUE")
    change.add_argument("--run", action="append", default=[], metavar="ID", help="Run ID. Can be repeated")
    change.add_argument("--query", metavar="WORDS", help="Words that a run must all match")
    change.add_argument("--dry-run", action="store_true", help="List the runs and change nothing")

    table = commands.add_parser("sdrf", help="Write runs as an SDRF file and say what is still missing")
    table.add_argument("-o", "--output", type=Path, help="File to write. Without it, the table is printed")

    for item in (search, table):
        item.add_argument("words", nargs="*", help="Words that a run must all match: name, file, project, dataset, sample, organism, tissue, instrument")
    for item in (search, change, table):
        item.add_argument("--project", help="Project name or ID")
        item.add_argument("--dataset", help="Dataset ID, such as PXD000001")
        item.add_argument("--instrument", help="Instrument model or a part of it, such as timsTOF")
        item.add_argument("--method", help="Acquisition method: DDA, DIA, PRM or SRM")
        item.add_argument("--after", metavar="YYYY-MM-DD", help="Acquired on this day or later")
        item.add_argument("--before", metavar="YYYY-MM-DD", help="Acquired on this day or earlier")

    links = commands.add_parser("link", help="Link a project's original files into a folder without copying them")
    links.add_argument("project", help="Project name or ID")
    links.add_argument("directory", metavar="DIR", type=Path, help="Folder to fill with links")
    links.add_argument("--experiment", help="Experiment name or ID. Without it, all runs of the project are linked")
    links.add_argument("--library", type=Path, help="Library folder that you mounted yourself. It is remembered. Without it, the library is connected over SSH")
    links.add_argument("--dry-run", action="store_true", help="Show what would happen and change nothing")
    links.add_argument(
        "--replace-verified", action="store_true",
        help="DELETE a real file or folder that is in the way and link it instead, after all its files match the library by name, size and SHA-256",
    )

    for item in (command, fetch, search, links):
        item.add_argument("--json", action="store_true", help="Print one JSON object per line")
    for item in (command, fetch):
        item.add_argument("--quiet", action="store_true", help="Hide the progress display")
    return parser


def main() -> int:
    arguments = build_parser().parse_args()
    try:
        if arguments.command == "login":
            return login(arguments)
        if arguments.command == "link":
            from .link import link

            return link(arguments)
        client = Client(*load_login())
        return {"push": push, "get": get, "find": find, "set": set_values, "sdrf": sdrf}[arguments.command](client, arguments)
    except KeyboardInterrupt:
        return 130
    except ApiError as error:
        hint = ". Run: spectarr login" if error.status == 401 else ""
        print(f"spectarr: {error}{hint}", file=sys.stderr)
        return 1
    except (TransferError, OSError, ValueError) as error:
        print(f"spectarr: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
