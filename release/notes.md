# Spectarr 0.5.0

Spectarr 0.5.0 converts vendor files with the open-source rawbridge converter instead of ProteoWizard. It no longer needs the Docker socket. This release also simplifies installation and updates its reader and application dependencies.

## New and improved

- Clearer setup, first-import, HTTPS, storage, update, and troubleshooting guides, with screenshots from the application.
- Consistent Spectarr branding across the dashboard and public documentation.
- Independent loopback binding for MCP, exact reverse-proxy origin configuration, and automatic persistent secrets.
- [rawbridge](https://github.com/pgarrett-scripps/rawbridge) is built into the image and runs every conversion. There is no separate converter image to download and no vendor license prompt.
- The container no longer mounts the Docker socket, which gave the converter control of the host's Docker daemon.
- Each derivative records the rawbridge version, executable checksum, and full conversion report.
- Conversions stop promptly when cancelled and can be retried right away. Jobs also wait out storage cleanup and backups instead of failing.
- Relative intensity thresholds now compile correctly, as a fraction of the base peak.

## Dependency updates

mzMLPy 0.10.1 improves activation metadata, possible precursor charges, chromatogram recognition, and unsupported imzML handling. Spxtacular 0.9.2 corrects MS2 output, native-ID preservation, isotope envelopes, and fragment annotation.

Compatible Python and dashboard dependencies are refreshed, including FastAPI 0.165.0 and HTTPX 0.29.0. The dashboard dependency audit reports no known vulnerabilities. The Node 26, Python 3.14, and .NET 10 base images use refreshed immutable digests. Backend dependency automation now uses uv so manifest and lockfile updates travel together.

## Upgrading

Back up and verify the installation before updating. Image updates do not replace your Compose file, so merge the new deployment configuration while retaining your storage paths and secrets. Remove the Docker socket mount and the `SPECTARR_MSCONVERT_IMAGE`, `SPECTARR_DOCKER_DATA_ROOT`, and `DOCKER_SOCKET` settings.

A database migration moves stored recipes to rawbridge and gives each a new revision. Existing derivatives stay as they are and are not converted again automatically. To return to 0.4.0, restore the backup you made before updating.

**API clients:** `rawbridge` is the only accepted recipe `converter`. Requests that send `msconvert` get a 422 response. Omit the field or send `rawbridge`. A recipe pinned to a ProteoWizard version loses that pin, and queued jobs pinned to one fail with a clear message.

MCP defaults to loopback independently of dashboard access. Configure `SPECTARR_MCP_BIND_ADDRESS` explicitly if you intentionally expose it. Configure exact trusted hosts and HTTPS origins for reverse proxies.

## Operational limits

Linux x86-64 with Docker Engine and Compose v2 remains the tested deployment target. rawbridge is young, and support varies by vendor and acquisition mode. SCIEX `.wiff2` files are not supported. Compare converted files with your current pipeline before switching production work. The application image audit reports no fixable vulnerabilities, but retains OS findings without available fixes. See the acceptance record for the scan scope and exact image.

Instrument completion detection remains a heuristic. Validate actual acquisition behavior before unattended collection. The Windows acquisition-agent installer is unsigned. Verify its attached SHA-256 checksum before installation.
