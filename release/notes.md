# Spectarr 0.6.2

Spectarr 0.6.2 opens spectra faster and fixes bugs found in a code review.

- **MGF files:** the first spectrum opens in well under a second. A 128 MB compressed file took about ten seconds before.
- **Compressed mzML files without an index** open two to three times faster the first time. A 273 MB file takes 12 seconds instead of 38. Later spectra open at once.
- **MS3 and higher scans** can be selected in the viewer.
- **Extracted metadata** is corrected for MS2, MGF and mzML files.
- **The dashboard** asks before you leave a running import or unsaved project details.

The full list is in the changelog.

## Upgrading

Back up and verify the installation before updating. The `compose.yaml` settings are the same as in 0.6.1.

After the update, every mzML file is indexed again in the background, one at a time. A file's scan list is unavailable until its turn. A test library with 312 mzML files (102 GB) takes about 7 hours.

To return to 0.6.1, restore the backup made before the update.

**API clients:** a failed upload session now answers 410. Start a new upload from the first byte.

## Operational limits

The limits in the 0.5.0 release notes still apply. Vendor reading was tested on real Thermo RAW files only. When two people edit the same project's sample table, the last save wins.
