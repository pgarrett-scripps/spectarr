# Spectarr 0.7.2

Spectarr 0.7.2 stores a SCIEX run as one run. The `.wiff` file and its `.wiff.scan` file now stay together, so SCIEX data can be viewed, converted and fetched back. Before, each file became its own run and neither could be opened. SCIEX runs imported by an older version have to be imported again. Update the `spectarr` command on each computer as well as the server.

Version 0.7.1 added `spectarr link`, which fills a folder with links to a project's original files in a mounted library, so scripts can use them without a copy. It also fixed `spectarr push` for vendor folders that contain read-only folders.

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

The limits in the 0.5.0 release notes still apply. Vendor reading was tested on real Thermo RAW, Bruker timsTOF and SCIEX `.wiff` files. When two people edit the same project's sample table, the last save wins.
