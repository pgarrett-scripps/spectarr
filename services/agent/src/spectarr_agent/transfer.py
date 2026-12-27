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
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib import parse
from uuid import NAMESPACE_URL, uuid5

from . import __version__
from .api import ApiError, SpectarrAgentApi
from .config import DEFAULT_FILE_SUFFIXES, AgentConfig
from .discovery import AcquisitionScanner, Candidate, Snapshot

TRANSFER_ATTEMPTS = 6
IMPORT_WAIT_SECONDS = 6 * 3600
# SCIEX keeps the spectra in files beside the .wiff file.
SCIEX_SUFFIXES = {".wiff", ".wiff2"}
SCIEX_FILES = (".wiff", ".wiff2", ".wiff.scan", ".wiff.mtd", ".timeseries.data")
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
            resolved = path.resolve()
            found[resolved] = Candidate(resolved, "file", "")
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


def push_one(client: Client, target: str, experiment: dict, item: Candidate, snapshot: Snapshot, quiet: bool) -> dict:
    name = item.path.name
    identity = json.dumps(["spectarr-push", experiment["id"], name, snapshot.signature])
    key = str(uuid5(NAMESPACE_URL, identity))
    payload = {
        "path": f"{key}/{name}",
        "experiment_id": experiment["id"],
        "expected_bytes": snapshot.byte_size,
        "expected_files": snapshot.file_count,
    }
    artifact = request_import(client, payload, key)
    if artifact is not None:
        return artifact
    separator = "" if target.endswith((":", "/")) else "/"
    # Each push has its own folder, so a partial file there cannot mix with another transfer.
    # Vendor software can leave read-only folders, which the server could not empty after the import.
    run_rsync(["--partial", "--mkpath", "--chmod=u+w", "--", str(item.path), f"{target}{separator}{key}/"], quiet=quiet)
    artifact = request_import(client, payload, key)
    if artifact is None:
        raise TransferError("The file did not arrive completely. It may have changed while it was sent")
    return artifact


def missing_companions(path: Path, sent: set[Path]) -> list[str]:
    """Name the files that belong to a SCIEX run but are not part of this push."""
    if path.suffix.lower() not in SCIEX_SUFFIXES:
        return []
    names = {f"{path.stem}{suffix}".casefold() for suffix in SCIEX_FILES}
    return sorted(
        item.name for item in path.parent.iterdir()
        if item.name.casefold() in names and item.resolve() not in sent
    )


def push(client: Client, arguments: argparse.Namespace) -> int:
    scanner, items = find_acquisitions(arguments.paths)
    sent = {item.path for item in items}
    target = client.get("incoming").get("rsync_incoming")
    if not target:
        raise TransferError("This server has no direct transfer set up (SPECTARR_RSYNC_INCOMING)")
    experiment = resolve_experiment(client, arguments.project, arguments.experiment, arguments.create)
    failed = 0
    for number, item in enumerate(items, 1):
        result: dict[str, Any] = {"file": str(item.path)}
        print(f"[{number}/{len(items)}] {item.path.name}", file=sys.stderr)
        try:
            missing = missing_companions(item.path, sent)
            if missing:
                raise TransferError(f"Not sent: this SCIEX run also needs {', '.join(missing)}. Name those files too")
            snapshot = scanner.snapshot(item)
            if snapshot.blocked:
                raise TransferError(snapshot.reason or "The file is still being written")
            artifact = push_one(client, target, experiment, item, snapshot, arguments.quiet)
            result.update(artifact_id=artifact["id"], run_id=artifact["run_id"], sha256=artifact["sha256"])
        except (ApiError, TransferError, OSError) as error:
            if isinstance(error, ApiError) and error.status in {401, 403}:
                raise
            failed += 1
            result["error"] = str(error)
        report(result, arguments.json, f"{item.path.name}: " + (result.get("error") or f"imported as run {result.get('run_id')}"))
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
    failed = 0
    for number, artifact in enumerate(chosen.values(), 1):
        print(f"[{number}/{len(chosen)}] {artifact['original_filename']}", file=sys.stderr)
        result: dict[str, Any] = {"artifact_id": artifact["id"], "run_id": artifact["run_id"]}
        try:
            source = client.get(f"artifacts/{artifact['id']}/access").get("rsync_source")
            if not source:
                raise TransferError("This file is not in the library, or the server has no direct transfer set up")
            # The trailing slash makes rsync write into the folder and never replace it.
            # Library files are read-only. The fetched copy belongs to the user.
            run_rsync(["--partial-dir=.rsync-partial", "--chmod=u+w", "--", source, f"{arguments.output.resolve()}{os.sep}"], quiet=arguments.quiet)
            result.update(file=str(arguments.output.resolve() / source.rsplit("/", 1)[-1]), sha256=artifact["sha256"])
        except (ApiError, TransferError, OSError) as error:
            failed += 1
            result["error"] = str(error)
        report(result, arguments.json, result.get("error") or result["file"])
    return 1 if failed else 0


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
    parser = argparse.ArgumentParser(prog="spectarr", description="Send files to Spectarr and fetch them back")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    command = commands.add_parser("login", help="Save the server address and an API token")
    command.add_argument("url")

    command = commands.add_parser("push", help="Send files, vendor folders, or a folder that contains them")
    command.add_argument("paths", nargs="+", type=Path)
    command.add_argument("--project", help="Project name or ID")
    command.add_argument("--experiment", help="Experiment name or ID")
    command.add_argument("--create", action="store_true", help="Create the project or experiment if it is missing")

    fetch = commands.add_parser("get", help="Fetch files by artifact, run, experiment or project ID")
    fetch.add_argument("ids", nargs="+")
    fetch.add_argument("-o", "--output", type=Path, default=Path("."))
    fetch.add_argument("--format", help="Fetch this format, such as mzML, instead of the original files")

    links = commands.add_parser("link", help="Link a project's original files from a mounted library into a folder")
    links.add_argument("project", help="Project name or ID")
    links.add_argument("directory", metavar="DIR", type=Path, help="Folder to fill with links")
    links.add_argument("--experiment", help="Experiment name or ID. Without it, all runs of the project are linked")
    links.add_argument("--library", type=Path, help="Mounted library folder. It is remembered for the next time")
    links.add_argument("--dry-run", action="store_true", help="Show what would happen and change nothing")
    links.add_argument(
        "--replace-verified", action="store_true",
        help="DELETE a real file or folder that is in the way and link it instead, after all its files match the library by name, size and SHA-256",
    )

    for item in (command, fetch, links):
        item.add_argument("--json", action="store_true", help="Print one JSON object per file")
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
        return (push if arguments.command == "push" else get)(client, arguments)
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
