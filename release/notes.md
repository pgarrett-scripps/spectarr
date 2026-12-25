# Spectarr 0.6.1

Spectarr 0.6.1 makes the database and its backups much smaller.

- **Database:** each file's scan list is now one compressed block instead of one row per scan. A test library with 20.7 million scans shrank from 15.7 GB to 0.43 GB. Searching the largest file in it, with 117,000 scans, takes about 0.15 seconds the first time.
- **Converted copies** no longer store a second scan list when they list the same scans as their source file. The scan list of such a copy shows the source file's peak counts and m/z ranges.
- **Backups** leave out the scan lists. After a restore, Spectarr rebuilds them from the files in the background.

## Upgrading

Back up and verify the installation before updating. The `compose.yaml` settings are the same as in 0.6.0.

The first start converts the existing scan lists and shrinks the database file. Spectarr is unavailable while this runs: 16 minutes for the 15.7 GB test database on an SSD, longer on slower disks. The container can report `unhealthy` during that time. Leave it running. If it is interrupted, it starts again at the next start. Files are not indexed again.

To return to 0.6.0, restore the backup made before the update.

**API clients:** the `id` of a spectrum from `POST /api/v1/artifacts/{artifact_id}/spectra/query` is now its position in the file. Ids and cursors saved from earlier versions no longer work.

## Operational limits

The limits in the 0.5.0 release notes still apply. Vendor reading was tested on real Thermo RAW files only. The viewer opens MS1 and MS2 spectra, not MS3 and higher. When two people edit the same project's sample table, the last save wins.
