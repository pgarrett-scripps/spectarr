# Spectarr 0.5.1

Spectarr 0.5.1 fixes slow run lists.

The run list, inbox, and overview loaded every run's complete extraction results, including chromatogram previews, and sent them to the browser. They now use a small stored summary. On a library of 303 runs, a 50-run page took 0.16 seconds instead of 2.6 and shrank from 7.1 MB to 0.25 MB.

## Upgrading

Back up and verify the installation before updating. From 0.5.0, only the image version changes. The first start runs a database migration that adds the summaries. It took under 30 seconds for 635 extraction results on a small home server. To return to 0.5.0, restore the backup you made before updating.

When updating from 0.4.0 or earlier, also follow the [0.5.0 release notes](https://github.com/pgarrett-scripps/spectarr/releases/tag/v0.5.0), which describe the move to rawbridge and the required Compose changes.

**API clients:** run lists now return large extraction values, such as chromatogram previews and DIA window lists, as `null`. `GET /api/v1/runs/{run_id}` still returns the full payload.

## Operational limits

The limits in the 0.5.0 release notes still apply. The vendor file acceptance tests were not repeated for this release, because conversion and extraction are unchanged.
