# Spectarr 0.6.0

Spectarr 0.6.0 is a redesign of the whole dashboard.

- **One purpose per page.** Explanations moved out of the interface into the documentation.
- **Spectrum viewer:** the scan list sits beside the spectrum with the chromatogram on top. Click a time to jump there, drag to zoom, and use the arrow keys to step through scans. The plot stays in place while the next scan loads.
- **Storage** shows how full the disk is, what Spectarr uses, and which projects use it.
- **Jobs** replaces Processing and Activity. Search jobs, retry everything that failed, or cancel everything that is queued.
- **Settings** now holds API access and webhooks. Agents are called Instruments.
- **Indexing on slow storage:** jobs no longer fail with "timed out" or "Extraction lease was lost", and replacing an old spectrum index no longer blocks other changes.
- **Server errors** appear in the container log again. Startup used to silence them.
- **Windows and NAS shares:** storage maintenance waits while a file is in use, instead of reporting a permission error.

## Upgrading

Back up and verify the installation before updating. The `compose.yaml` settings are the same as in 0.5.2. Old dashboard links redirect to the new pages.

After updating, open **Jobs** and choose **Failed**, then **Retry all failed**, if any indexing job failed before.

To return to 0.5.2, set `SPECTARR_VERSION=0.5.2` and recreate the container. When updating from 0.5.1 or earlier, also follow the [0.5.2 release notes](https://github.com/pgarrett-scripps/spectarr/releases/tag/v0.5.2).

**API clients:** `GET /api/v1/storage`, `/overview`, and `/jobs` return additional fields. Existing fields are unchanged.

## Operational limits

The limits in the 0.5.0 release notes still apply. Vendor reading was tested on real Thermo RAW files only. The viewer opens MS1 and MS2 spectra, not MS3 and higher. When two people edit the same project's sample table, the last save wins.
