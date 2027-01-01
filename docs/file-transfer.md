# Transfer large files

`spectarr push` and `spectarr get` copy files straight between your computer and the storage machine with rsync over SSH. File data does not pass through the web server. An interrupted copy continues where it stopped.

## Send and fetch files

```bash
spectarr push run1.raw run2.d --project Plasma --experiment Pilot
spectarr push /data/today --project Plasma --experiment Pilot --create
spectarr get RUN_ID -o ./data
spectarr get PROJECT_ID --format mzML -o ./data
```

- `push` accepts files, vendor folders such as `.d`, and folders that contain them. Each file or vendor folder becomes one run. Your originals stay where they are.
- A SCIEX run has a `.wiff` file and a `.wiff.scan` file beside it. `push` sends both as one run, with any `.wiff2`, `.wiff.mtd` and `.timeseries.data` files. Name the `.wiff` file or the folder. `get` returns the files side by side.
- `push` can be repeated. It does not send a file again that it already imported into the same experiment, when its name, size and modification time match. A file with the same content as an original in that experiment gives no second run either, also under another name or from another computer. A vendor folder must have kept its name for this.
- `push --set tissue=colon --set dataset=PXD000001` describes the new runs. A run that was already there keeps its values. `spectarr set` changes runs that are already in the library.
- `get` accepts file, run, experiment and project IDs. It fetches the original files unless you choose another format.
- `get` uses the original file names. When two fetched files have the same name, both get the name that they have in the library, which ends in an ID. A different file that is already in the folder is kept and reported.
- Add `--json` for one JSON result per file. The exit code is 1 when any file failed.

## Find runs

`spectarr find` prints one line per run: the run ID, acquisition date, method, instrument, project and name.

```bash
spectarr find human plasma --instrument timsTOF --method DIA
spectarr find --project Plasma --after 2026-01-01 --json
```

- Every word must match something about the run: its name, files, project, dataset, instrument, method, or a [value](describing-runs.md) such as organism, tissue or disease.
- `--after` and `--before` take acquisition days and include them. Runs without a known date are left out.
- Give the run IDs to `spectarr get`.

## Use library files without copying them

`spectarr link` fills a folder with links to a project's original files, under their original names. Scripts that read the folder keep working, and no data is copied. It works on Linux and macOS.

```bash
spectarr link Plasma ./raw --experiment Pilot
```

- The first time, the command connects the library as a read-only folder in `~/.local/share/spectarr/library`. It uses the same login and SSH key as `push` and `get`, and needs no administrator rights. The computer needs `sshfs` (Ubuntu: `sudo apt install sshfs`).
- On Linux with systemd, the library connects again at every login and after a lost connection. Elsewhere, run the command again after a restart. To disconnect it for good, run `systemctl --user disable --now spectarr-library`.
- Run the command again to add new runs, and to repair links after a library file was renamed or the mount moved. The file `.spectarr-links.json` in the folder records which run each link belongs to. Keep it there.
- Other files in the folder stay as they are. A real file, a real folder or a link of your own with the same name is kept and reported.
- When two runs would get the same name, nothing is changed. Choose one experiment.
- `--dry-run` shows what would happen and changes nothing.

`--replace-verified` frees space. It **deletes** a real file or folder that is in the way and puts the link there. Before that, it reads both copies in full and compares the file list, the sizes and the SHA-256 of every file. A copy that differs in any way is kept. Reading takes as long as fetching the files would. Try it with `--dry-run` first, which makes the same comparison. After the replacement, the library holds the only copy unless you have a backup.

### Use a network drive instead

You can also mount the library yourself and name the folder with `--library /mnt/spectarr`. It is the folder with `spectarr-library.json` in it. It is remembered, so later commands can leave it out. `SPECTARR_LIBRARY` sets it for a job script.

Mount `library` from the storage folder, or a folder above it, with the `ro` option. Without it, a program that writes to a link changes the original in Spectarr. For a Windows (SMB) share, add this line to `/etc/fstab`:

```text
//storage.example/spectarr/library /mnt/spectarr cifs ro,credentials=/etc/spectarr-share,uid=1000,_netdev,nofail,x-systemd.automount 0 0
```

For NFS:

```text
storage.example:/mnt/lab-data/spectarr/library /mnt/spectarr nfs ro,_netdev,nofail,x-systemd.automount 0 0
```

Then run `sudo mkdir -p /mnt/spectarr && sudo systemctl daemon-reload && sudo mount /mnt/spectarr`. The credentials file holds `username=` and `password=` lines and should be readable by root only.

The links lead nowhere while the library is not connected. Programs that write into a vendor folder, for example to cache results inside a `.d` folder, fail on a read-only mount. Give those programs a copy from `spectarr get`.

## Install the command

The command needs Python 3.11 or newer, `rsync` 3.2.3 or newer, and `ssh`. Install the wheel from the release archive, then log in:

```bash
pipx install ./spectarr_acquisition_agent-VERSION-py3-none-any.whl
spectarr login https://spectarr.example
```

`login` asks for an API token. Create one in **Settings → API access** with permission to read and write the library. `SPECTARR_URL` and `SPECTARR_API_KEY` replace the saved login, for example in a job script.

## Set up the storage machine

Pushed files land in the `incoming` folder inside `SPECTARR_STORAGE_DIR`. Spectarr reads each file once for its checksum, links it into the library, and removes it from `incoming`. No second copy is made, because both folders are on the same file system.

1. Install `rsync`, which includes `rrsync`, on the machine that holds the storage folder. Copy `scripts/spectarr-rsync-gate` to `/usr/local/bin` there and make it executable.
2. Create a separate SSH key on each client computer.
3. Add each public key to `authorized_keys` of the account that owns the storage folder. The key can then only add files to `incoming` and read the library. For `spectarr link`, the machine must allow unprivileged user namespaces, which most Linux systems do:

   ```text
   restrict,command="/usr/local/bin/spectarr-rsync-gate /mnt/lab-data/spectarr" ssh-ed25519 AAAA... laptop
   ```

4. Tell Spectarr the address of the storage machine in `.env`, then restart it. The final colon is required:

   ```dotenv
   SPECTARR_RSYNC_INCOMING=spectarr@storage.example:
   SPECTARR_RSYNC_LIBRARY=spectarr@storage.example:
   ```

5. On the client, select the key for that host in `~/.ssh/config`, and connect once to accept the host key.

An SSH key gives access to the whole library, not only to the projects its owner can see in Spectarr. Give keys only to people who may read everything.

## Use it from another program

Copy the file to a new folder inside `incoming`, then call `POST /api/v1/incoming/import`:

```json
{"path": "my-job/run1.raw", "experiment_id": "EXPERIMENT_ID", "expected_bytes": 1073741824}
```

For a SCIEX run, put the `.wiff` file and its companions in a folder with the name of the `.wiff` file, such as `my-job/run1.wiff/`, and import that folder.

Send an `Idempotency-Key` header with a UUID so that a repeated request returns the first import. The answer is 404 while the file is missing or incomplete, and 409 with `Retry-After` while it is being imported. `GET /api/v1/incoming` returns the locations. The MCP tools `get_incoming_folder` and `import_incoming_file` do the same. The import tool needs MCP write mode.

Files left in `incoming` are never deleted automatically.
