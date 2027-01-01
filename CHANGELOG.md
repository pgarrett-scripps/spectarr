# Changelog

All notable changes to Spectarr will be documented in this file. Releases follow Semantic Versioning.

## 0.9.2 - 2026-12-31

- `spectarr get` saves files under their original names, without the library's ID. When two fetched files have the same name, both keep the ID. It no longer writes over a different file that is already in the folder.
- Importing a file that the experiment already has does not create a second run, also when the file was renamed. This covers `spectarr push` and the MCP tool `import_incoming_file`.

## 0.9.1 - 2026-12-28

- `spectarr link` connects the library by itself, read-only and with the SSH key that `push` and `get` use. It needs `sshfs`, but no administrator rights, network drive or second password. Copy the new `scripts/spectarr-rsync-gate` to the storage machine to allow it.

## 0.9.0 - 2026-12-27

- Give each run its own description in three layers: what you or an agent set, the rows of its dataset's SDRF file, and what the original file says. The layers never overwrite each other, and the run page shows the source of each value.
- Give runs a dataset ID. Spectarr gets the title and SDRF files of a PRIDE dataset on its own and matches rows to runs by file name. The new Datasets page shows which SDRF file is used and lets you choose or upload another.
- Set values for a selection of runs on the website, with `spectarr set`, with `push --set`, or through the MCP tool `set_run_values`.
- Download any selection of runs as SDRF 2.0.0, checked with the official validator, with a list of what is missing. Also as `spectarr sdrf` and the MCP tool `get_sdrf`.
- Filter runs by dataset, and show organism, tissue and disease in the run list.
- Remove samples, the project SDRF table, the repository package, and the publication fields of a project. Notes such as tissue, donor and condition that agents stored on runs become values.
- `{sample_name}` is no longer a part of library file names. Remove it from `SPECTARR_LIBRARY_FILENAME_TEMPLATE`.

## 0.8.0 - 2026-12-27

- Read the instrument, the acquisition date and the acquisition method (DDA, DIA or PRM) from each original file. Existing runs are read in the background after the update.
- Write these values to the SDRF table as `comment[instrument]`, `comment[acquisition date]` and `comment[proteomics data acquisition method]`. A value that you or an imported SDRF file gave always wins. Only empty cells are filled.
- Search runs by instrument, method and SDRF values such as organism, tissue, disease and label. Every word of a search must match, in any order.
- Filter the run list by instrument and method, and show both on each run.
- Add `spectarr find`, which searches the library from the command line. The REST API and the MCP tool `search_runs` take the same filters for instrument, method and acquisition date.

## 0.7.2 - 2026-12-27

- Store a SCIEX run as one run. `spectarr push` and the instrument agent send the `.wiff` file together with its `.wiff.scan` file and other companions, so the run can be viewed, converted and indexed. Before, each file became its own run and neither could be opened.
- `spectarr get` and `spectarr link` return the files of a SCIEX run side by side under their original names. The repository export does the same.
- Refuse a single part of a SCIEX run in every import, with the name of the missing file.

## 0.7.1 - 2026-12-27

- Add `spectarr link`, which fills a folder with links to a project's original files in a mounted library, under their original names. It can also replace local copies after comparing them with the library.
- List a newly imported file in `spectarr-project.json` and its run manifest right away. Before, the newest import was missing until the next one.
- Fix `spectarr push` for vendor folders that contain read-only folders. The files were imported, but the push reported a server error and left folders behind in `incoming`.
- Refuse to push a SCIEX `.wiff` file without its `.wiff.scan` file, which holds the spectra. Before, a folder push left the `.wiff.scan` file out without a message.
- Report an import as successful when only the clean-up of `incoming` fails.

## 0.7.0 - 2026-12-26

- Add `spectarr push` and `spectarr get`, which copy files straight to and from the storage machine with rsync. Interrupted copies continue, and repeated pushes skip imported files.
- Add an `incoming` folder inside the storage folder. Files placed there are linked into the library without a second copy, then removed from `incoming`.
- Add `GET /api/v1/incoming`, `POST /api/v1/incoming/import`, and the MCP tools `get_incoming_folder` and `import_incoming_file`.
- Show the rsync location of a file in `/artifacts/{artifact_id}/access` and the MCP tool `resolve_artifact`.
- Add `scripts/spectarr-rsync-gate`, which limits an SSH key to adding incoming files and reading the library.

## 0.6.2 - 2026-12-26

- Open the first spectrum of an MGF file in well under a second instead of about ten. The reader unpacks only as far as the selected scan.
- Open gzip-compressed mzML files without an index two to three times faster the first time.
- Show MS3 and higher scans in the viewer.
- Show a converted file's own peak counts and m/z ranges in its scan list again.
- Correct extracted metadata: MS2 retention times, charges and scan identities, MGF charges and scan numbers, and mzML activation types, shared parameters and times given in minutes.
- Fix the scan list: it no longer jumps when more scans load, mixes in scans from the previous filter, or shows the indexing state of another file.
- Ask before leaving a running import or unsaved project details.
- Show file and job lists that take longer to load than the refresh interval.
- Fail a job whose worker disappeared during its last attempt, so it can be retried.
- Refuse to demote or disable the last active administrator. Lowering a user's role revokes API tokens that exceed the new role.
- Match SDRF samples within the run's own experiment, and accept repeated modification parameters.
- Shorten long file and project names so they fit the file system.
- Restart an upload from the beginning after its checksum did not match. The API answers 410 for such a session.
- Mark a webhook delivery as failed when its address is invalid, and retry deliveries whose worker stopped.
- Keep the conversion worker running through server errors and dropped connections.
- Return all projects, experiments and processing batches from the MCP list tools, not only the first page.
- Upgrade note: every mzML file is indexed again in the background, one at a time. The scan list of a file is unavailable until its turn. A library with 312 mzML files (102 GB) takes about 7 hours.

## 0.6.1 - 2026-12-25

- Store each file's scan list as one compressed block instead of one database row per scan.
- Stop storing a second scan list for a converted copy that lists the same scans as its source file. The copy then shows the source file's peak counts and m/z ranges in the scan list.
- Leave scan lists out of backups. After a restore, Spectarr rebuilds them from the files in the background.
- Finish database migrations before the API starts, without a time limit. A migration longer than two minutes used to restart the container and begin again.
- Upgrade note: a database migration converts the existing scan lists and then shrinks the database file. Nothing is re-indexed. Spectarr is unavailable while it runs.
- API clients: spectrum `id` values from `POST /artifacts/{artifact_id}/spectra/query` are now the scan's position in the file. Stored ids and cursors from earlier versions no longer work.

## 0.6.0 - 2026-12-25

- Redesign the dashboard. Every page has one purpose, and explanations moved out of the interface into the documentation.
- Rebuild the spectrum viewer: scan list beside the spectrum, chromatogram on top, click a time to jump there, drag to zoom, arrow keys to step through scans. The plot no longer jumps or empties while the next scan loads.
- Show what matters on the Storage page: how full the disk is, what Spectarr uses, and which projects use it.
- Merge Processing and Activity into one Jobs page with search, **Retry all failed**, and **Cancel all queued**. Old links redirect.
- Let a failed job be retried after it has used all its attempts.
- Move API access and webhooks to Settings. Rename Agents to Instruments.
- Merge the run's Processing and Provenance tabs into Overview and Files.
- Replace a run's old spectrum index in small steps. On slow storage this used to block every other change for up to half a minute, and indexing jobs failed with "Extraction lease was lost".
- Keep indexing and conversion jobs alive when one keep-alive request fails.
- Give metadata and conversion workers five minutes to save results instead of one, so large files on slow storage no longer fail with "timed out".
- Write server errors to the container log again. Startup used to silence them.
- Skip storage maintenance while a file is in use on a Windows or NAS share, instead of reporting a permission error.
- API clients: `GET /storage` adds `freeBytes` and `projects`, `GET /overview` adds `attention`, `GET /jobs` accepts `page`, `group`, and `search`, and `POST /jobs/retry-failed` and `POST /jobs/cancel-queued` are new.

## 0.5.2 - 2026-12-24

- Fix wrong MS levels in vendor files. [rawbridge](https://github.com/pgarrett-scripps/rawbridge) replaces OpenMassSpec for indexing and viewing them. Run summaries built from the old indexes can be wrong too.
- Fix empty indexes for gzip-compressed MGF files.
- Upgrade note: a database migration queues every file indexed by OpenMassSpec, and every empty MGF index, for re-indexing. The jobs run in the background after the upgrade.
- Open spectra anywhere in large files. The viewer goes straight to the selected scan, keeps recent files open, and unpacks large gzip files once into a bounded cache (`SPECTARR_SPECTRUM_CACHE_GB`).
- Load file lists and project libraries without one database query per file.
- API clients: `metadata_json.latest_extraction` on artifacts now holds a summary with large values as null. `GET /artifacts/{artifact_id}/extraction-results` still returns the full payload.
- Stop conversions after `SPECTARR_CONVERSION_TIMEOUT_SECONDS`, four hours by default.
- Give the converter its own directory for vendor bundles, so it cannot add files to the stored original.
- Let conversions queued before 0.5.0 run again, with the current recipe recorded.
- Shorten very large conversion reports instead of failing the upload.
- Convert gzip-compressed MGF files, which rawbridge cannot open directly.
- Delete the partial output of a failed conversion. The job keeps the error message.
- Accept any password that is not empty. The 12-character minimum is gone, and a new password may match the old one.
- Remove the `openmassspec` extra and the `SPECTARR_INSTALL_OPENMASSSPEC` build option.

## 0.5.1 - 2026-12-24

- Load the run list, inbox, and overview without reading full extraction results. On a library of 303 runs, a 50-run page took 0.16 seconds instead of 2.6 and shrank from 7.1 MB to 0.25 MB.
- Store a small summary beside each extraction result. A database migration fills it in for existing runs.
- API clients: run lists return large extraction values, such as chromatogram previews, as null. `GET /runs/{run_id}` still returns the full payload.

## 0.5.0 - 2026-12-24

- Convert every format with [rawbridge](https://github.com/pgarrett-scripps/rawbridge), an open-source converter built into the image. ProteoWizard, the separate converter containers, and the Docker socket mount are gone.
- Breaking for API clients: `rawbridge` is the only accepted recipe converter. Omit `converter`, or send `rawbridge` instead of `msconvert`. Stored recipes are migrated automatically and get a new revision.
- Remove the unreleased `msconvert-rs` recipe settings and the optional native Compose file.
- Record the rawbridge version, executable checksum, and full conversion report with every derivative.
- Stop a running conversion promptly when it is cancelled, and keep its worker from failing the job after a quick retry.
- Make conversion and metadata jobs wait for storage cleanup or a backup to finish instead of failing.
- Compile relative intensity thresholds as a fraction of the base peak.
- Run conversions as the unprivileged application user, without Spectarr's secrets in the converter environment.
- Upgrade mzMLPy to 0.10.1 and Spxtacular to 0.9.2 for metadata, MS2 output, and annotation corrections.
- Refresh compatible Python and dashboard dependencies, fix the source-map-js audit finding, and update immutable runtime image digests.
- Update dashboard dependencies to clear the December 2026 npm audit advisories.
- Update the backend to FastAPI 0.165.0, HTTPX 0.29.0, SQLAlchemy 2.1.9, and Starlette 1.10.0, and refresh pinned CI actions.
- Refresh runtime base images, certifi, and opentelemetry-api to clear fixable image vulnerabilities.
- Use uv-aware dependency updates for the backend lock and update the pinned setup-uv action.

- Use Spectarr consistently in the public introduction, dashboard labels, browser title, and API title.

- Replace the long README with a short project introduction, live demo screenshots, and a documentation index.
- Document the first import, remote server access, HTTPS proxy configuration, storage, updates, and troubleshooting.
- Keep MCP on loopback independently of the dashboard's network bind address.
- Allow exact HTTPS origins through Compose configuration for reverse proxies.
- Keep automatic secret generation when copying either environment example, and validate release Compose without requiring an environment file.

## 0.4.0 - 2026-09-25

- Use loopback for isolated backup restore checks so production hostname restrictions do not reject valid backups.

- Migrate Python to 3.14, SQLAlchemy to 2.1, TypeScript to 7, Vitest to 5, Node to 26, and the reader runtime to .NET 10.
- Pin the September stable ProteoWizard build, verify vendor conversions and read-only discovery, and close SQLite backup connections explicitly.

- Upgrade Spxtacular to 0.9 and mzMLPy to 0.10 with schema 2 support and rapidgzip access.
- Harden browser request boundaries, webhook DNS handling, converter isolation, XML parsing, and concurrent administrator setup.
- Refresh dependency locks and container images, remove runtime installer tooling, and pin CI actions to commits.

- Added local external inventory with explicit folder registration, project permissions, coverage-aware scans, content revisions, confirmed relocations, and selected resumable imports
- Added read-only MCP external search and host-scoped location resolution without changing managed artifact access
- Added optional producer publication markers and safer source reads, with consistent bundle checksum ordering
- Added read-only Docker inventory rehearsals and a small local TimSim fixture generator

- Added an isolated simulated instrument rehearsal with real agent processes, resumable HTTP fault injection, native bundle replay and a portable CI gate
- Thermo RAW and Bruker TDF spectrum viewing uses the extraction reader when available, preserving catalog native IDs, profile or centroid representation, and peak arrays
- Documented the acquisition completion heuristic and reproduced its unmarked-pause limitation without uploading incomplete data

- Simplified run processing with primary formats, stored output links, live job details, and collapsed completed history
- Unavailable artifacts are rejected as explicit conversion inputs
- Idle converter workers retry temporary maintenance responses without restarting the application
- Real-file release rehearsals now verify reimported mzML, MCP pagination and file resolution, independent scientific counts, project renaming, maintenance, restart, and restore
- Captured source archives include exact dependency changes and checksums. CI applies the pinned Sage centroiding correction and uses the tested dependency revisions

- Rebranded the workspace as MassSpec with compatible existing configuration and storage identifiers
- Replaced the wide SDRF grid with searchable entries, focused field groups, and collapsible project details and column management

- Named conversion presets now recognize gzipped outputs and index mzML without adding a duplicate gzip suffix
- RAW extraction preserves nested OpenMassSpec precursor m/z, charge, isolation windows, collision energy, and activation metadata
- The integrations page displays and copies a configured public MCP endpoint for custom ports and reverse proxies

- Long dialogs remain scrollable when profile or experiment lists exceed the viewport
- Activity queued-job cancellation with atomic server state checks, viewer write restrictions, and accurate cancelled status
- Retry controls for cancelled processing batches and recovery from transient polling failures without discarding unsaved backup settings
- Extended GUI verification of webhook controls, repository package checksums, derived-file reclamation, populated experiment deletion, navigation, and session expiry

- GUI hardening for dialog keyboard navigation, pending submissions, readable API errors, download session expiry, viewer permissions, and settings navigation
- SDRF validation and export save current edits, column editing keeps keyboard focus, and repeated imports can retry the same file
- Processing previews discard stale results, metadata-only automation stays selected, advanced profile filters survive editing, and expanded batches refresh with live progress
- Dedicated browser regression coverage for imports, spectra, SDRF, processing, settings, accounts, project membership, agent enrollment, storage previews, and experiment deletion

- Public PRIDE dataset lookup and selected acquisition downloads with a persistent server queue, configurable parallel transfers, restart recovery, cancellation, retry, integrity checks, and repository provenance
- Available PRIDE SDRF preview and import for selected acquisitions, preserving existing annotations and multiplexed sample labels
- Administrator download concurrency settings that apply without restarting, plus filename search, bulk selection, and progressive file listing for large PRIDE datasets
- Gzipped MGF and MS2 metadata extraction now streams compressed input and detects gzip content in immutable objects

## 0.3.0 - 2026-09-04

### Fixed

- Project membership filters now cover collection endpoints, overview totals, processing batches, events, and webhook delivery listings
- Viewers and read-scoped API clients can query spectrum catalogs without write access
- Run browsing and search use server-side filters and pagination, and CSV export includes every matching run
- Project, experiment, and job selectors fetch all available pages
- Completed agent uploads release their staging copy, expired uploads resume with the same retry key, and interrupted verification reuses any already committed artifact
- Periodic storage maintenance reclaims abandoned upload payloads and old unreferenced objects while preserving active work
- Backup snapshots coordinate database and storage access and verify every ready artifact and vendor-directory member
- Restore rehearsals explicitly isolate their mounts and disable processing and outbound workers
- Stable image tags are promoted from the tested candidate digest only after release gates pass
- Production API dependency constraints match the backend lock, including current Starlette security fixes
- Blocking API operations and downloads run outside the event loop, token activity writes are throttled, and run pages load related data with bounded query counts

### Added

- Administrator backup settings with persisted schedules, on-demand backups, retention, destination identity checks, and visible verification and failure status
- Periodic isolated restore checks that verify extracted acquisitions, boot the restored API, and enforce read-only recovery mode
- Optional Compose backup mount, with missing-mount protection and independent verification and restore instructions

- Browser batch import with shared project and experiment assignment, filename-based naming previews, editable samples, per-file progress, and retries that reuse already committed runs and artifacts
- Multiple allowlisted server paths can be queued together, including atomic vendor directories
- `SPECTARR_STORAGE_DIR` in the release Compose file mounts bulk artifact storage separately from the data directory, so the SQLite database can stay on local disk while artifacts live on large or network storage
- Conversion side-cars now translate paths using every mount of the Spectarr container (longest prefix wins), so a separately mounted storage root converts correctly
- The storage root is stamped with an identity marker at startup; Spectarr refuses to start when the expected marker is missing or belongs to another instance, so an unmounted storage share fails loudly instead of writing artifacts to the wrong disk
- Startup now warns when the SQLite database sits on a network filesystem (CIFS, NFS, and similar), where SQLite locking is unsafe

## 0.2.0 - 2026-08-31

### Added

- Zero-configuration production startup with persistent, automatically generated application and worker secrets
- Automatic discovery of bind mounts and named volumes used by nested conversion containers
- Release-readiness validation, clean-room rehearsal tooling, and production smoke coverage
- Public conversion-library contracts for reproducible ProteoWizard execution
- Security reporting and release governance documentation
- Unsigned Windows acquisition-agent MSI packaging with native service registration, rotating logs, and lifecycle scripts
- Dashboard controls for agent disablement and one-time token rotation
- Concurrent SQLite restart soak testing and reusable real-vendor acceptance tooling

### Changed

- The published image now starts with one Docker command and the standalone Compose file requires no environment file
- Backups now include persistent runtime secrets and work with bind mounts or named volumes
- The full local and release stack now runs as one container with one published image
- SQLite is now the only application database, with WAL mode, integrity checks, and online backups
- The dashboard and REST API now share one HTTP port
- Dashboard navigation now follows Projects to Runs to Run details, with experiments acting as project-level filters
- Run details now separate Summary, Spectra, Files, Processing, and Provenance into stable routes
- Project and run routes now reload on identifier changes and repair stale project, experiment, legacy, and tab URLs
- Loading, empty, filtered-empty, and unavailable states are now distinct throughout the project workflow
- Imports launched from a project preserve that destination and suggest its existing experiments
- Dashboard-only image rebuilds now reuse the installed backend and worker dependency layers
- OpenMassSpec is now limited to vendor acquisitions, leaving open formats to their native streaming parsers without fallback noise
- Forced metadata extraction now refreshes the stored result and removes stale warnings
- Spectrum details selected from the catalog now preserve the catalog scan identity
- Running processing jobs now honor batch cancellation through the converter worker
- Version consistency is validated against the canonical `VERSION` file
- Acquisition identity now preserves distinct occurrences with identical content while retaining checksum-based storage deduplication
- Scientific source dependencies, Python runtime packages, and base container images are now pinned for release builds
- ProteoWizard peak-picking levels now compile as valid ranges, and failed conversions preserve stderr in job errors
- Backup validation now boots and checks an independent restored Spectarr instance
- Container shutdown now cancels named ProteoWizard jobs cleanly and leaves leased work recoverable after restart

## 0.1.0

Initial release candidate for the self-hosted mass spectrometry library, processing, extraction, acquisition, webhook, dashboard, REST, and MCP services.
