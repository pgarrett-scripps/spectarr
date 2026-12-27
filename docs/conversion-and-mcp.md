# Conversion and MCP integration

Set `SPECTARR_MCP_PUBLIC_URL` to the endpoint clients should use when publishing MCP on a custom port or behind a reverse proxy. For example, `http://localhost:8341/mcp` or `https://spectarr.example/agent/mcp`. The API exposes this nonsecret value in system health, and the dashboard displays and copies it. Without an explicit value, the dashboard labels its same-host port 8281 suggestion as the default endpoint.

## Conversion ownership

Spectarr owns job state, artifact records, storage promotion, retention, and provenance. The converter service runs one [rawbridge](https://github.com/pgarrett-scripps/rawbridge) process per job inside the application container and returns a structured result.

The backend should execute conversion jobs in this order:

1. Resolve the source artifact to an allowed local path.
2. Send a typed request with a backend-generated job ID and recipe name.
3. Receive the structured result.
4. Verify the reported checksum while promoting the file into managed artifact storage.
5. Create the derived artifact and provenance records in one database transaction.
6. Delete the scratch data once the job has succeeded, failed, or been cancelled.

The converter only reads the source, and Spectarr checks that a source file did not change during conversion. A failed conversion leaves its error message on the job and no files. Only validated outputs appear in a successful result.

Content-addressed source files may not retain their original extension on disk. The worker links those files into the job directory under the recorded original filename so rawbridge can still identify the vendor format. Directory bundles retain their original root name.

## Current recipes

- `archival-mzml-v1` produces a 64-bit, zlib-compressed mzML.
- `search-mgf-v1` produces centroided MS2 spectra in MGF.
- `search-ms2-v1` produces centroided tandem spectra in MS2.

Recipes are versioned because filter changes can alter scientific results. The service does not accept arbitrary command arguments.

## rawbridge contract

`DEPENDENCIES.env` pins the rawbridge commit, and the image build compiles it from source. For every job, Spectarr:

- Reads the rawbridge version and checksums the executable before and after conversion
- Checks the version when a recipe pins one
- Requires a successful rawbridge report that lists each output and its size
- Validates the output format before promoting the file into managed storage
- Stops the converter process when the job is cancelled

The derivative records the version, executable checksum, command, and full report. The job worker runs one acquisition per rawbridge process.

## MCP boundary

The MCP server calls `/api/v1` and never reads SQLite or artifact paths. Read resources cover projects, runs, artifacts, and jobs. Safe tools search runs and inspect state. Write tools import [transferred files](file-transfer.md), queue derivatives, add annotations, or retry jobs.

Writes are disabled by default. Enabling them still requires a scoped API key and confirmation on each tool call. This boundary is also the integration model for a future Searcharr service or any client written in another language.
