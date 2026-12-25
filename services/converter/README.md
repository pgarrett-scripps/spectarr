# Spectarr converter

This service turns a typed Spectarr job into one [rawbridge](https://github.com/pgarrett-scripps/rawbridge) process. rawbridge is an open-source converter with its own readers for vendor files. It is built into the Spectarr image, so conversion needs no ProteoWizard, vendor libraries, or Docker access.

For each job, the service:

- Accepts one source acquisition and one allowlisted, versioned recipe
- Works in a new scratch directory and never changes the source
- Runs rawbridge without Spectarr's settings or secrets in its environment
- Stops a conversion after `SPECTARR_CONVERSION_TIMEOUT_SECONDS` (four hours by default, `0` for no limit)
- Validates the outputs and records checksums, logs, and timings
- Rewrites mzML as a self-indexed `.mzML.gz` through Spxtacular and mzMLPy

## Recipes

Recipes support mzML, mzXML, MGF, and MS2. Parameters are typed, and arbitrary command arguments are not accepted:

```json
{
  "name": "Centroided MS2",
  "output_format": "MGF",
  "parameters": {
    "filters": [
      {"kind": "peak_picking", "algorithm": "vendor", "ms_levels": [1, 2]},
      {"kind": "ms_level", "levels": [2]},
      {"kind": "threshold", "threshold_type": "count", "value": 200}
    ]
  }
}
```

| Parameter | Values | Default |
| --- | --- | --- |
| `mz_precision` | `32`, `64` | `64` |
| `intensity_precision` | `32`, `64` | `32` |
| `compression` | `zlib`, `numpress`, `none` | `zlib` |
| `indexed` | `true`, `false` | `true` |
| `filters` | `peak_picking`, `ms_level`, `threshold` | none |

A `relative` threshold is a fraction of the base peak intensity. The `sage`, `biosaur`, `blitzff`, `casanovo`, and `casanovo_mgf` presets hold fixed settings for those tools.

`converter` is optional and only accepts `rawbridge`. Set `converter_version` to make jobs fail unless the worker has that exact rawbridge version.

When a source has no stored centroids that vendor peak picking can use, rawbridge falls back to its own peak picker and logs a warning.

## Provenance

Each derivative records the recipe snapshot, rawbridge version, executable SHA-256, command, and full rawbridge report. The report lists source details, spectrum counts, and warnings. For mzML, it describes the intermediate file. The artifact record holds the checksum of the final `.mzML.gz`.

The image includes the license and notice files for rawbridge and the crates it links in `/usr/share/doc/rawbridge`.

## Run it

Install the package in a worker environment, and set `SPECTARR_RAWBRIDGE_BINARY` if rawbridge is not at `/usr/local/bin/rawbridge`:

```bash
python -m pip install -e services/converter
```

Run one job:

```bash
spectarr-convert request.json \
  --source-root /srv/spectarr/library \
  --scratch-root /srv/spectarr/scratch
```

Run the API-backed worker:

```bash
spectarr-converter-worker
```

The worker claims queued jobs one at a time, converts them, and uploads the output through the API. It must share the managed storage volume with the API for directory-based vendor sources. Set `SPECTARR_WORKER_TOKEN` to the value configured for the API.

## Tests

Set `SPECTARR_RAWBRIDGE_TEST_BINARY` to include real conversions:

```bash
PYTHONPATH=services/converter/src \
SPECTARR_RAWBRIDGE_TEST_BINARY=/absolute/path/to/rawbridge \
services/.venv/bin/python -m unittest discover -s services/converter/tests
```
