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
- A SCIEX run has a `.wiff` file and a `.wiff.scan` file. `push` refuses the first without the second. Name both files to store them. They become two separate runs, and Spectarr cannot open them yet.
- `push` can be repeated. It skips files that it already imported into the same experiment. A file counts as the same when its name, size and modification time match.
- `get` accepts file, run, experiment and project IDs. It fetches the original files unless you choose another format.
- Add `--json` for one JSON result per file. The exit code is 1 when any file failed.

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
3. Add each public key to `authorized_keys` of the account that owns the storage folder. The key can then only add files to `incoming` and read the library:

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

Send an `Idempotency-Key` header with a UUID so that a repeated request returns the first import. The answer is 404 while the file is missing or incomplete, and 409 with `Retry-After` while it is being imported. `GET /api/v1/incoming` returns the locations. The MCP tools `get_incoming_folder` and `import_incoming_file` do the same. The import tool needs MCP write mode.

Files left in `incoming` are never deleted automatically.
