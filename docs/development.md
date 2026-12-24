# Development

For a normal installation, use the [published container](../release/README.md). The root `compose.yaml` is for building from source.

## Build from source

Source builds require sibling `rawbridge`, `mzmlpy`, and `spxtacular` repositories at the revisions listed in `DEPENDENCIES.env`. The image build compiles rawbridge, so no Rust toolchain is needed on the host.

```text
Repos/
├── spectarr/
├── rawbridge/
├── mzmlpy/
└── spxtacular/
```

With those dependencies prepared:

```bash
make up
```

Open [http://localhost:3280](http://localhost:3280). Configuration is optional. Start from `.env.example` when you need different ports or paths. Keep generated secrets blank to use persistent automatic secrets.

## Checks

Install the locked backend development environment and dashboard dependencies:

```bash
uv sync --project backend --locked --extra dev --extra sdrf
npm ci --prefix frontend
make test
```

`make test` includes component tests, type checks, linting, the dashboard build, version checks, and production dependency consistency. Services use the sibling source checkouts.

Validate release Compose configuration without creating an environment file:

```bash
make release-check
```

Run the container integration workflow on a Docker-capable host:

```bash
SPECTARR_RUN_E2E=true scripts/ci-integration.sh
```

This creates a separate test installation. The [release checklist](release-checklist.md) covers packaging, vendor acceptance, backup restoration, and promotion of a tested image.

The container checks convert with the rawbridge built into the image. To include real conversions in the converter service tests, set `SPECTARR_RAWBRIDGE_TEST_BINARY` to the absolute path of a rawbridge executable.

After dependency updates, run `uv lock --project backend` and `python3 scripts/check_dependencies.py --write`, then repeat the checks above. `DEPENDENCIES.env` pins the exact converter and reader sources. Supply matching checkout paths through `MZMLPY_SOURCE` and `SPXTACULAR_SOURCE` for `make test`. Docker builds use `SPECTARR_RAWBRIDGE_SOURCE`, `SPECTARR_MZMLPY_SOURCE`, and `SPECTARR_SPXTACULAR_SOURCE`.

## Endpoints

| Surface | Default URL |
| --- | --- |
| Dashboard | http://localhost:3280 |
| REST API | http://localhost:3280/api/v1 |
| API explorer | http://localhost:3280/docs |
| MCP | http://localhost:8281/mcp |

MCP has its own loopback bind setting, `SPECTARR_MCP_BIND_ADDRESS`. Changing dashboard access does not need to expose MCP.
