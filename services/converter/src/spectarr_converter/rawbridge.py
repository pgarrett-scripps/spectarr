"""Runs the local rawbridge executable for one conversion job."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .recipes import Recipe
from .service import ProcessReport


DEFAULT_BINARY = "/usr/local/bin/rawbridge"
REPORT_SCHEMA = "msconvert-report/1"
STDOUT_LIMIT = 4 * 1024 * 1024
STDERR_LINE_LIMIT = 64 * 1024
REPORT_LIMIT = 16 * 1024 * 1024
VERSION_TIMEOUT_SECONDS = 15
DEFAULT_TIMEOUT_SECONDS = 4 * 60 * 60


class RawbridgeRunner:
    """Run rawbridge without a shell, supervise it and check what it reports."""

    def __init__(self, binary: Path | None = None, timeout_seconds: float | None = None) -> None:
        self.binary = Path(binary or os.getenv("SPECTARR_RAWBRIDGE_BINARY") or DEFAULT_BINARY)
        if timeout_seconds is None:
            timeout_seconds = float(os.getenv("SPECTARR_CONVERSION_TIMEOUT_SECONDS") or DEFAULT_TIMEOUT_SECONDS)
        # Zero turns the limit off.
        self.timeout_seconds = max(0.0, timeout_seconds)

    def run(
        self,
        source: Path,
        output_dir: Path,
        recipe: Recipe,
        source_name: str | None = None,
        cancel_event: threading.Event | None = None,
        progress: Callable[[str, float], None] | None = None,
    ) -> ProcessReport:
        if cancel_event and cancel_event.is_set():
            return ProcessReport(130, "", "Conversion cancelled before it started", cancelled=True)
        binary = self._resolve_binary()
        scientific_name = self._scientific_name(source_name or source.name)
        binary_hash = self._sha256(binary)
        identity = f"rawbridge@sha256:{binary_hash}"
        source_hash = self._sha256(source, cancel_event) if source.is_file() else None
        source_listing = self._listing(source) if source.is_dir() else None

        with tempfile.TemporaryDirectory(prefix="rawbridge-", dir=output_dir.parent) as staging_name:
            staging = Path(staging_name)
            environment = self._environment(staging)
            version_check = self._execute(
                [str(binary), "--version"], cancel_event, environment, deadline=VERSION_TIMEOUT_SECONDS
            )
            if version_check.cancelled:
                return version_check
            version = self._parse_version(version_check)
            if recipe.converter_version and recipe.converter_version != version:
                raise ValueError(
                    f"The recipe requires rawbridge {recipe.converter_version}, but this worker has {version}"
                )

            staged_source = self._stage_source(source, scientific_name, staging)
            report_path = staging / "report.json"
            command = [
                str(binary),
                "convert",
                str(staged_source),
                *recipe.arguments,
                "--stripLocationFromSourceFiles",
                "--report",
                str(report_path),
                "-o",
                str(output_dir),
            ]
            if progress:
                progress("converting", 0.05)
            completed = self._execute(command, cancel_event, environment, deadline=self.timeout_seconds)
            if completed.cancelled or completed.return_code:
                return ProcessReport(
                    completed.return_code,
                    completed.stdout,
                    completed.stderr,
                    tuple(command),
                    version,
                    completed.cancelled,
                    identity,
                )
            file_report = self._read_report(report_path)
            self._check_outputs(file_report, output_dir)

        if source_hash is not None and self._sha256(source, cancel_event) != source_hash:
            raise ValueError("The source file changed during conversion")
        if source_listing is not None and self._listing(source) != source_listing:
            raise ValueError("The source directory changed during conversion")
        if self._sha256(binary) != binary_hash:
            raise ValueError("The rawbridge executable changed during conversion")
        return ProcessReport(
            0,
            completed.stdout,
            completed.stderr,
            tuple(command),
            version,
            False,
            identity,
            {
                "schema": REPORT_SCHEMA,
                "conversion": file_report,
                "binary_sha256": binary_hash,
                "source_name": scientific_name,
                "source_sha256": source_hash,
            },
        )

    def _resolve_binary(self) -> Path:
        try:
            binary = self.binary.resolve(strict=True)
        except OSError as error:
            raise ValueError(
                f"rawbridge was not found at {self.binary}. Set SPECTARR_RAWBRIDGE_BINARY to its path"
            ) from error
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise ValueError(f"{binary} is not an executable file")
        return binary

    @staticmethod
    def _scientific_name(name: str) -> str:
        if Path(name).name != name or name in {"", ".", ".."} or "\\" in name or "\0" in name:
            raise ValueError("Source name must be a plain filename")
        return name

    @staticmethod
    def _environment(staging: Path) -> dict[str, str]:
        """Keep Spectarr's own settings and secrets out of the converter process."""

        return {
            "PATH": os.defpath,
            "HOME": str(staging),
            "TMPDIR": str(staging),
            "LANG": "C.UTF-8",
        }

    @staticmethod
    def _stage_source(source: Path, scientific_name: str, staging: Path) -> Path:
        """Present a stored source under its scientific filename without changing it."""

        inputs = staging / "input"
        if source.is_dir():
            # Readers can create files beside the data, such as SQLite journals. Give them their own directory.
            inputs.mkdir(mode=0o700)
            staged = inputs / scientific_name
            for directory, _names, files in os.walk(source):
                target = staged / Path(directory).relative_to(source)
                target.mkdir(mode=0o700)
                for name in files:
                    RawbridgeRunner._link_or_copy(Path(directory) / name, target / name)
            # A SCIEX run is stored as a folder that holds its .wiff file and the companions.
            return next((item for item in staged.iterdir() if item.suffix.lower() == ".wiff" and item.is_file()), staged)
        if scientific_name.lower().endswith(".mgf.gz"):
            # rawbridge opens gzipped mzML and mzXML itself, but not gzipped MGF.
            inputs.mkdir(mode=0o700)
            staged = inputs / scientific_name[: -len(".gz")]
            with gzip.open(source, "rb") as packed, staged.open("wb") as unpacked:
                shutil.copyfileobj(packed, unpacked, 1024 * 1024)
            return staged
        if source.name == scientific_name:
            return source
        inputs.mkdir(mode=0o700)
        staged = inputs / scientific_name
        RawbridgeRunner._link_or_copy(source, staged)
        return staged

    @staticmethod
    def _link_or_copy(source: Path, target: Path) -> None:
        try:
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)

    @staticmethod
    def _listing(source: Path) -> dict[str, tuple[int, int]]:
        """Describe a bundle cheaply enough to compare it before and after a conversion."""

        listing = {}
        for directory, _names, files in os.walk(source):
            for name in files:
                path = Path(directory) / name
                details = path.stat()
                listing[path.relative_to(source).as_posix()] = (details.st_size, details.st_mtime_ns)
        return listing

    @staticmethod
    def _parse_version(completed: ProcessReport) -> str:
        fields = completed.stdout.split()
        if completed.return_code or len(fields) < 2 or fields[0] != "rawbridge":
            detail = completed.stderr[-2000:] or completed.stdout[-2000:]
            raise ValueError(f"Could not read the rawbridge version: {detail}")
        return fields[1]

    @staticmethod
    def _read_report(path: Path) -> dict[str, Any]:
        if path.is_symlink() or not path.is_file():
            raise ValueError("rawbridge did not write a conversion report")
        if path.stat().st_size > REPORT_LIMIT:
            raise ValueError("The rawbridge conversion report exceeded the size limit")
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ValueError("rawbridge wrote an invalid conversion report") from error
        if not isinstance(report, dict) or report.get("schema") != REPORT_SCHEMA:
            raise ValueError("rawbridge wrote an unsupported conversion report")
        files = report.get("files")
        if not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], dict):
            raise ValueError("rawbridge did not report exactly one source")
        if files[0].get("status") != "ok":
            raise ValueError(f"rawbridge did not report a successful conversion: {files[0].get('error')}")
        return files[0]

    @staticmethod
    def _check_outputs(file_report: dict[str, Any], output_dir: Path) -> None:
        outputs = file_report.get("outputs")
        if not isinstance(outputs, list) or not outputs:
            raise ValueError("rawbridge did not report an output file")
        root = output_dir.resolve()
        for item in outputs:
            reported = Path(item["path"])
            resolved = reported.resolve(strict=True)
            if reported.is_symlink() or not resolved.is_relative_to(root):
                raise ValueError("A reported output is outside the job directory")
            if resolved.stat().st_size != item.get("size_bytes"):
                raise ValueError("An output does not match the rawbridge conversion report")

    @staticmethod
    def _sha256(path: Path, cancel_event: threading.Event | None = None) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("Conversion cancelled during checksum verification")
                digest.update(block)
        return digest.hexdigest()

    @staticmethod
    def _execute(
        command: list[str],
        cancel_event: threading.Event | None,
        environment: dict[str, str] | None = None,
        deadline: float = 0,
    ) -> ProcessReport:
        started = time.monotonic()
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
            start_new_session=True,
        )
        tail: list[str] = []
        errors: list[Exception] = []
        content = bytearray()

        def drain_stdout() -> None:
            try:
                assert process.stdout is not None
                overflow = False
                while chunk := process.stdout.read1(65536):
                    if overflow:
                        continue
                    if len(content) + len(chunk) > STDOUT_LIMIT:
                        errors.append(ValueError("rawbridge stdout exceeded the size limit"))
                        overflow = True
                    else:
                        content.extend(chunk)
            except OSError as error:
                errors.append(error)

        def drain_stderr() -> None:
            try:
                assert process.stderr is not None
                pending = bytearray()
                overflow = False
                while chunk := process.stderr.read1(4096):
                    if overflow:
                        continue
                    pending.extend(chunk)
                    *lines, rest = pending.split(b"\n")
                    if any(len(line) > STDERR_LINE_LIMIT for line in (*lines, rest)):
                        errors.append(ValueError("A rawbridge stderr line exceeded the size limit"))
                        overflow = True
                        continue
                    tail.extend(line.decode("utf-8", errors="replace") + "\n" for line in lines)
                    del tail[:-64]
                    pending = bytearray(rest)
                if pending and not overflow:
                    tail.append(pending.decode("utf-8", errors="replace"))
            except OSError as error:
                errors.append(error)

        threads = [
            threading.Thread(target=drain_stdout, daemon=True),
            threading.Thread(target=drain_stderr, daemon=True),
        ]
        for thread in threads:
            thread.start()
        cancelled = False
        timed_out = False
        try:
            while process.poll() is None:
                cancelled = bool(cancel_event and cancel_event.is_set())
                timed_out = bool(deadline and time.monotonic() - started > deadline)
                if cancelled or timed_out or errors:
                    RawbridgeRunner._stop(process)
                    break
                time.sleep(0.05)
            process.wait()
        finally:
            if process.poll() is None:
                RawbridgeRunner._stop(process)
            for thread in threads:
                thread.join(timeout=5)
            for pipe, thread in zip((process.stdout, process.stderr), threads, strict=True):
                if thread.is_alive():
                    errors.append(RuntimeError("A rawbridge child process kept an output pipe open"))
                elif pipe:
                    pipe.close()
        if errors:
            raise RuntimeError(f"rawbridge supervision failed: {errors[0]}")
        if timed_out:
            tail.append(f"rawbridge did not finish within {deadline:g} seconds")
        return ProcessReport(
            124 if timed_out else process.returncode,
            content.decode("utf-8", errors="replace"),
            "".join(tail),
            tuple(command),
            cancelled=cancelled,
        )

    @staticmethod
    def _stop(process: subprocess.Popen) -> None:
        try:
            os.killpg(process.pid, signal.SIGINT)
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        except ProcessLookupError:
            process.wait()
