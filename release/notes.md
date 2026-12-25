# Spectarr 0.5.2

Spectarr 0.5.2 fixes wrong MS levels in vendor files and spectra that would not open.

- **Wrong MS levels:** OpenMassSpec indexed some RAW files with wrong MS levels. On a library with 298 runs that had both a RAW file and an mzML, 76 disagreed. [rawbridge](https://github.com/pgarrett-scripps/rawbridge) now indexes and displays vendor files, as it already did for conversions.
- **Large files:** scans in the middle or at the end of a large file no longer time out.
- **Gzipped MGF:** these files are indexed and converted correctly. Earlier indexes could be empty.
- **File lists and project libraries** load without one database query per file.
- **Passwords:** the 12-character minimum is gone. Any password that is not empty works.
- **Conversions** stop after four hours by default and no longer leave partial output behind when they fail.

## Upgrading

Back up and verify the installation before updating. Use the 0.5.2 `compose.yaml`. It raises the spectrum reader timeout to 120 seconds and adds two optional settings, `SPECTARR_SPECTRUM_CACHE_GB` (20) and `SPECTARR_CONVERSION_TIMEOUT_SECONDS` (14400).

The first start queues re-indexing for every file OpenMassSpec indexed and every empty MGF index. The jobs run in the background and read each file in full, so a large library can take hours. Until a file is done, its old index and run summary stay visible and can be wrong.

The viewer unpacks some gzip files into `scratch/spectra` in the data directory. Allow up to 20 GB there, or lower `SPECTARR_SPECTRUM_CACHE_GB`.

To return to 0.5.1, restore the backup you made before updating. When updating from 0.4.0 or earlier, also follow the [0.5.0 release notes](https://github.com/pgarrett-scripps/spectarr/releases/tag/v0.5.0).

**API clients:** `metadata_json.latest_extraction` on artifacts is now a summary with large values as `null`. `GET /api/v1/artifacts/{artifact_id}/extraction-results` still returns the full payload.

## Operational limits

The limits in the 0.5.0 release notes still apply. Vendor reading was tested on real Thermo RAW files only. The viewer opens MS1 and MS2 spectra, not MS3 and higher.
