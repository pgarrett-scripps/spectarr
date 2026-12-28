"""Connect the library as a read-only folder, with the SSH key that push and get use."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .transfer import Client, TransferError, load_login, save_settings

CATALOG = "spectarr-library.json"
SERVICE = "spectarr-library.service"
OPTIONS = "ro,reconnect,BatchMode=yes,ConnectTimeout=20,ServerAliveInterval=15,ServerAliveCountMax=3"
WAIT_SECONDS = 30


def mount_point() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "spectarr" / "library"


def is_connected(library: Path) -> bool:
    try:
        return (library / CATALOG).is_file()
    except OSError:
        # A lost connection leaves a folder that cannot be read.
        return False


def run(*command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def disconnect_command(folder: Path) -> list[str]:
    program = shutil.which("fusermount3") or shutil.which("fusermount")
    return [program, "-uz", str(folder)] if program else ["umount", str(folder)]


def quoted(words: list[str]) -> str:
    """Write a command for a systemd unit, where % and $ have a meaning."""
    escaped = (word.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") for word in words)
    return " ".join(f'"{word}"' for word in escaped)


def keep_connected(command: list[str], folder: Path) -> bool:
    """Connect now and at every login. Returns False on a system without systemd user services."""
    if not shutil.which("systemctl") or run("systemctl", "--user", "show-environment").returncode:
        return False
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    unit = Path(base) / "systemd" / "user" / SERVICE
    unit.parent.mkdir(parents=True, exist_ok=True)
    disconnect = quoted(disconnect_command(folder))
    unit.write_text(
        "[Unit]\nDescription=Spectarr library, read-only\n\n"
        f"[Service]\nExecStartPre=-{disconnect}\nExecStart={quoted(command)}\nExecStopPost=-{disconnect}\n"
        "Restart=always\nRestartSec=10\n\n[Install]\nWantedBy=default.target\n",
        encoding="utf-8",
    )
    run(*disconnect_command(folder))
    for action in (["daemon-reload"], ["enable", SERVICE], ["restart", SERVICE]):
        result = run("systemctl", "--user", *action)
        if result.returncode:
            raise TransferError(f"The library could not be connected: {result.stderr.strip()}")
    return True


def connect_library() -> Path:
    folder = mount_point()
    if is_connected(folder):
        return folder
    program = shutil.which("sshfs")
    if program is None:
        raise TransferError("Install sshfs first (Ubuntu: sudo apt install sshfs). Or mount the library yourself and add --library PATH")
    source = Client(*load_login()).get("incoming").get("rsync_library") or ""
    if ":" not in source or "::" in source or "://" in source or source.startswith("-"):
        raise TransferError("This server has no SSH address for its library. Mount the library yourself and add --library PATH")
    print(f"spectarr: connecting the library at {folder}", file=sys.stderr)
    run(*disconnect_command(folder))
    folder.mkdir(parents=True, exist_ok=True)
    # The first connection is made directly, because a service would hide why it failed.
    result = run(program, source, str(folder), "-o", OPTIONS)
    if result.returncode:
        raise TransferError(f"The library could not be connected: {result.stderr.strip() or 'sshfs failed'}")
    if not is_connected(folder):
        run(*disconnect_command(folder))
        raise TransferError(f"{source} is not a Spectarr library ({CATALOG} is missing)")
    if not keep_connected([program, "-f", source, str(folder), "-o", OPTIONS], folder):
        print("spectarr: run this command again after a restart to connect the library", file=sys.stderr)
    deadline = time.monotonic() + WAIT_SECONDS
    while not is_connected(folder):
        if time.monotonic() > deadline:
            raise TransferError(f"The library did not connect. See: journalctl --user -u {SERVICE}")
        time.sleep(0.2)
    save_settings(library=str(folder))
    return folder
