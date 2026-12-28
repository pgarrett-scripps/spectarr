# Spectarr 0.8.0

Spectarr 0.8.0 reads the instrument, the acquisition date and the method (DDA, DIA or PRM) from each original file, and makes them searchable.

- **Search** covers instrument, method, organism, tissue, disease and label, besides names and files. Every word must match.
- **SDRF tables** are always current. Every project has one, and uploads, moves and edits show up in it right away. Values read from files go into the standard columns and never replace values that you entered or imported.
- **Several SDRF files** can be imported into one project, one per dataset. Each fills in only the runs whose file names match, and rows without a file wait until it arrives.
- **`spectarr find`** searches the library from the command line, and the MCP tool `search_runs` takes the same filters.

Some files do not state every value. Spectarr leaves those empty and never guesses. The date is the one the instrument showed when the run started.

Version 0.7.2 stores a SCIEX run as one run. SCIEX runs imported by an older version have to be imported again.

Version 0.7.1 added `spectarr link`, which fills a folder with links to a project's original files in a mounted library, so scripts can use them without a copy. It also fixed `spectarr push` for vendor folders that contain read-only folders.

Version 0.7.0 added direct transfer for large files:

- **`spectarr push`** sends files and vendor folders straight to the storage machine and imports them. An interrupted copy continues where it stopped.
- **`spectarr get`** fetches the files of a run, experiment or project the same way.
- **No second copy:** pushed files are linked into the library.
- **AI agents** can import transferred files through two new MCP tools.

Setup is described in `file-transfer.md`. The full list is in the changelog.

## Upgrading

Back up and verify the installation before updating. When updating from 0.6.2 or older, `compose.yaml` has two new optional settings, `SPECTARR_RSYNC_INCOMING` and `SPECTARR_RSYNC_LIBRARY`. Replace the old `compose.yaml` to use them.

The database changes at the first start. Existing SDRF tables move into the runs and samples they describe, and their validation has to be run again. Existing runs are then read in the background, which takes a few seconds per file.

When updating from 0.6.1 or older, every mzML file is indexed again in the background, one at a time. A file's scan list is unavailable until its turn. A test library with 312 mzML files (102 GB) takes about 7 hours.

## Operational limits

The limits in the 0.5.0 release notes still apply. Vendor reading was tested on real Thermo RAW, Bruker timsTOF and SCIEX `.wiff` files. When two people edit the same project's sample table, the last save wins.
