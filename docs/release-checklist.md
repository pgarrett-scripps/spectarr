# Release checklist

The [September 25 local candidate](acceptance-2026-09-25.md) adds explicit vendor, agent-discovery, maintenance, and recovery evidence. Use its exact image ID when reproducing that candidate. A public release still requires the hosted gates below.

## Automated gate

Every release tag must satisfy these gates. Component CI and Linux integration must pass before the candidate image is built. Windows packaging and bundle preparation may run in parallel:

1. Validate that the tag and every package surface match `VERSION`.
2. Pass component tests, linting, type checks, dependency consistency checks, and Linux integration. Build a uniquely tagged Linux x86-64 candidate image with SBOM and provenance metadata.
3. Test the acquisition agent on Windows and build its standalone executable.
4. Build the unsigned Windows MSI, test installation and removal, then produce the installer checksum.
5. Prepare the release bundle and checksums, then pull the candidate image by its exact digest into a clean temporary installation.
6. Start the single Spectarr container and verify every supervised process.
7. Bootstrap an administrator through the dashboard HTTP boundary.
8. Create a project, experiment, sample, and run.
9. Upload the bundled MGF fixture and verify its recorded checksum.
10. Download the artifact through the authenticated API and verify the checksum again.
11. Wait for automatic metadata extraction and read a spectrum through the private reader.
12. Convert the fixture to mzML and verify the downloaded derivative checksum.
13. Initialize MCP and verify delivery through the signed webhook worker.
14. Ingest 24 runs through eight concurrent clients.
15. Restart the single container, then verify extraction and every source checksum.
16. Create a coordinated database and storage backup. Verify database integrity and every required artifact checksum, including bundle members.
17. Boot the backup as an independent instance in restore verification mode, with processing and outbound workers disabled. Verify database health and the restored artifact files.
18. Complete the browser workflow from project creation through indexed spectra.
19. Promote the tested candidate digest to the version and `latest` tags only after the rehearsal and Windows checks succeed. Publish the prepared release archive and checksums after promotion.

Windows installers are distributed unsigned. Every release must disclose the expected Windows unknown-publisher warning and publish the MSI checksum.

Run the same rehearsal against already published images from a Docker-capable workstation:

```bash
scripts/release-rehearsal.sh
```

Set `SPECTARR_KEEP_REHEARSAL=true` to retain the temporary installation for inspection after the command exits.

## Vendor conversion acceptance

The portable gate does not include vendor files. Before promoting a release candidate to stable, run this matrix on an x86-64 host that has them:

1. Thermo RAW file conversion to mzML, mzXML, MGF, and MS2
2. One large vendor RAW file, indexed and then opened at its first, middle, and last scan in the viewer
3. One atomic Bruker `.d` directory acquisition, converted to mzML
4. Cancellation of a running conversion, followed by retry
5. Checksum verification after authenticated download
6. Storage reclamation and regeneration of one derivative

Record fixture names, tool and image versions, output checksums, spectrum counts, and any parser warnings in `docs/acceptance-testing.md`.

Run the reusable matrix with `scripts/vendor-acceptance.py`. It fails unless the four Thermo formats, large-RAW fallback, atomic Bruker import and conversion, rawbridge provenance, cancellation and retry, downloads, reclamation, and regeneration all succeed.

## Manual operational review

- Confirm the release archive includes Compose configuration, environment template, acquisition-agent wheel, backup tools, security policy, changelog, license, and smoke fixture.
- Confirm the unsigned Windows MSI and its checksum are attached, and confirm that the release notes identify the installer as unsigned.
- Confirm production ports bind to loopback unless remote exposure was explicitly configured.
- Confirm first startup generates independent, strong application and worker secrets under the durable data directory.
- Confirm the release Compose file does not mount the Docker socket.
- Confirm a restored database and storage tree can be started independently of the active installation.
- Confirm the release archive includes the optional backup Compose override and managed backup guide.
- Confirm the release archive includes the reliability and recovery guide, and that restore verification mode leaves processing and outbound workers stopped.
- Confirm the GitHub release checksum and image digests match the tested artifacts.
- Confirm `DEPENDENCIES.env`, `constraints.txt`, and every Dockerfile base image digest match the tested candidate.
