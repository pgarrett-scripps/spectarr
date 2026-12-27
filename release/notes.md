# Spectarr 0.7.1

Spectarr 0.7.1 fixes `spectarr push` for vendor folders that contain read-only folders. The files were imported, but the push reported a server error. It also refuses to send a SCIEX `.wiff` file without its `.wiff.scan` file, which 0.7.0 left out without a message. Update the `spectarr` command on each computer as well as the server.

The new `spectarr link` command fills a folder with links to a project's original files in a mounted library, so scripts can use them without a copy. A newly imported file now appears in `spectarr-project.json` right away instead of after the next import.

Version 0.7.0 added direct transfer for large files:

- **`spectarr push`** sends files and vendor folders straight to the storage machine and imports them. An interrupted copy continues where it stopped.
- **`spectarr get`** fetches the files of a run, experiment or project the same way.
- **No second copy:** pushed files are linked into the library.
- **AI agents** can import transferred files through two new MCP tools.

Setup is described in `file-transfer.md`. The full list is in the changelog.

## Upgrading

Back up and verify the installation before updating. When updating from 0.6.2 or older, `compose.yaml` has two new optional settings, `SPECTARR_RSYNC_INCOMING` and `SPECTARR_RSYNC_LIBRARY`. Replace the old `compose.yaml` to use them. There is no database migration.

When updating from 0.6.1 or older, every mzML file is indexed again in the background, one at a time. A file's scan list is unavailable until its turn. A test library with 312 mzML files (102 GB) takes about 7 hours.

## Operational limits

The limits in the 0.5.0 release notes still apply. Vendor reading was tested on real Thermo RAW files only. When two people edit the same project's sample table, the last save wins.
