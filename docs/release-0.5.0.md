# Spectarr 0.5.0 acceptance

Validated December 24, 2026. This release replaces ProteoWizard with rawbridge and supersedes the October candidate, which was never published.

## Verification

| Check | Result |
| --- | --- |
| Backend | 233 passed, 89.17% coverage, Ruff and configured mypy checks passed |
| Dashboard | 131 passed, type checks, lint, and production build passed |
| Converter | 45 passed, including the checks that run the real rawbridge executable |
| Extractor, MCP, webhooks | 36, 32, and 20 passed |
| Acquisition agent | 43 passed, one platform-specific check skipped |
| Vendor files | Thermo, large RAW fallback, and Bruker conversions passed, with cancellation, retry, downloads, reclamation, and regeneration |
| Independent counts | Spectrum counts matched the converted XML for all three acquisitions, and the vendor database for Bruker |
| Release rehearsal | Installation, restart, concurrent ingestion, maintenance, backup, and independent restore passed |
| Browser checks | 10 passed locally with 16 opt-in checks skipped, 11 passed in hosted CI with 15 skipped |

The vendor rehearsal passed every stage up to the browser checks. Those could not start because the matching Playwright browser was not installed on the test machine. A second rehearsal of the same image, without vendor files and with an installed headless browser, passed in full.

Tested image, built from `1847a8e54c0c11c279f1c0d35cbe07c3accdcc3f`:

```text
sha256:9fee8829b6bace6341002292dc4c0f7d9cb223f7bc3dd946e04be649f28864ae
```

The release workflow builds its own image from the tagged source, then runs the portable rehearsal against that exact digest before promoting it.

## Comparison with ProteoWizard

The small Thermo file was converted by both rawbridge and the ProteoWizard version used in 0.4.0. All 10 spectra and all 26,390 peaks had identical m/z and intensity values. No ProteoWizard reference from the same source was available for the large RAW or Bruker files. Their spectrum counts match earlier acceptance runs, but their peaks were not compared.

## Problems found and fixed

- Cancelling a running conversion and retrying it at once could let the old worker mark the retried job as failed.
- Storage cleanup or a backup could fail a conversion or metadata job that was already running. Workers now wait for it to finish.

## Security evidence

The image scan reported no fixable findings and no critical findings. It listed 68 low, 74 medium, 53 high, and 19 unknown-severity findings without available fixes. That does not establish that they are harmless. The Python audit reported no known vulnerabilities. Local Spectarr packages are excluded from that lookup.

Checksums, counts, dependency pins, and the scan summary are in [acceptance-0.5.0.json](acceptance-0.5.0.json).

## Limits

These files do not cover every vendor, instrument, or acquisition mode. The opt-in extended GUI and live PRIDE download checks were not run.
