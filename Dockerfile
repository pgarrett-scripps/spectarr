# syntax=docker/dockerfile:1.7

ARG SPECTARR_NODE_IMAGE=node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33
ARG SPECTARR_RUST_IMAGE=rust:1.97.1-slim-trixie@sha256:8e8cf8f7fd54a2d23d5a743b3a03f56e26b6c774276c33fa0595111704ebb15c
ARG SPECTARR_DOTNET_RUNTIME_IMAGE=mcr.microsoft.com/dotnet/runtime:10.0@sha256:5248d1fe87c7a74753b99db96a1509850cd22329285e614a2b58a21956ab785d
ARG SPECTARR_PYTHON_IMAGE=python:3.14-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0

FROM ${SPECTARR_NODE_IMAGE} AS dashboard-build
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
ARG VITE_API_BASE_URL=/api/v1
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN npm run build

FROM ${SPECTARR_RUST_IMAGE} AS rawbridge-build
WORKDIR /build/rawbridge
COPY --from=rawbridge_source /Cargo.toml /Cargo.lock /LICENSE /NOTICE ./
COPY --from=rawbridge_source /crates ./crates
RUN cargo build --release --locked -p rawbridge-cli --features pwiz-zlib-bytes
# The Python package reads vendor files for the spectrum index and the viewer.
COPY --from=rawbridge_source /scripts ./scripts
COPY --from=rawbridge_source /python ./python
RUN apt-get update \
    && apt-get install --yes --no-install-recommends python3 python3-venv \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /opt/maturin \
    && /opt/maturin/bin/pip install --no-cache-dir maturin==1.17.0
RUN python3 python/scripts/licences.py \
    && cd python \
    && /opt/maturin/bin/maturin build --release --compatibility linux --out /wheels
# The binary statically links these crates, so their notices ship with it.
RUN mkdir -p /licenses/rawbridge /licenses/dependencies \
    && find . \( -path ./target -o -path ./python/target \) -prune -o -type f \( -iname 'LICENSE*' -o -iname 'NOTICE*' -o -iname 'ATTRIBUTION*' \) -print0 \
      | xargs -0 cp --parents --target-directory=/licenses/rawbridge \
    && cd "$CARGO_HOME"/registry/src/*/ \
    && find . -maxdepth 2 -type f \( -iname 'LICENSE*' -o -iname 'LICENCE*' -o -iname 'NOTICE*' -o -iname 'COPYING*' \) -print0 \
      | xargs -0 cp --parents --target-directory=/licenses/dependencies

FROM ${SPECTARR_DOTNET_RUNTIME_IMAGE} AS dotnet-runtime
FROM mzmlpy_source AS mzmlpy-source
FROM spxtacular_source AS spxtacular-source

FROM ${SPECTARR_PYTHON_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DOTNET_ROOT=/usr/share/dotnet \
    PYTHONNET_RUNTIME=coreclr \
    SPECTARR_DATABASE_URL=sqlite:////data/spectarr.db \
    SPECTARR_STORAGE_ROOT=/data/storage \
    SPECTARR_LIBRARY_ROOT=/data/storage/library \
    SPECTARR_MIGRATION_ROOT=/app/backend \
    SPECTARR_DASHBOARD_ROOT=/app/dashboard \
    SPECTARR_API_URL=http://127.0.0.1:8000 \
    SPECTARR_URL=http://127.0.0.1:8000 \
    SPECTARR_SPECTRUM_READER_URL=http://127.0.0.1:8002 \
    SPECTARR_LOCAL_STORAGE_ROOT=/data/storage \
    SPECTARR_SOURCE_ROOTS=/data/storage \
    SPECTARR_SCRATCH_ROOT=/data/scratch \
    SPECTARR_ENVIRONMENT=production \
    SPECTARR_CORS_ORIGINS=[] \
    SPECTARR_MCP_TRANSPORT=http \
    SPECTARR_MCP_HOST=0.0.0.0 \
    SPECTARR_MCP_PORT=8001

RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
      ca-certificates libgcc-s1 libicu76 liblzma5 libssl3t64 libstdc++6 tzdata zlib1g \
    && rm -rf /var/lib/apt/lists/*

COPY --from=rawbridge-build /build/rawbridge/target/release/rawbridge /usr/local/bin/rawbridge
COPY --from=rawbridge-build /licenses /usr/share/doc/rawbridge
COPY --from=dotnet-runtime /usr/share/dotnet /usr/share/dotnet
COPY --from=mzmlpy-source /pyproject.toml /README.md /LICENSE /opt/mzmlpy/
COPY --from=mzmlpy-source /src /opt/mzmlpy/src
COPY --from=spxtacular-source /pyproject.toml /README.md /LICENSE /opt/spxtacular/
COPY --from=spxtacular-source /src /opt/spxtacular/src

WORKDIR /app
COPY backend /app/backend
COPY services/converter /app/services/converter
COPY services/extractor /app/services/extractor
COPY services/mcp /app/services/mcp
COPY services/webhooks /app/services/webhooks
COPY constraints.txt /app/constraints.txt

RUN python -m pip install --no-cache-dir --upgrade pip==26.2.1
RUN --mount=type=bind,from=rawbridge-build,source=/wheels,target=/wheels \
    python -m pip install --no-cache-dir --constraint /app/constraints.txt \
      /wheels/*.whl \
      /opt/mzmlpy \
      '/opt/spxtacular[readers]' \
      '/app/backend[sdrf]' \
      /app/services/converter \
      /app/services/extractor \
      /app/services/mcp \
      /app/services/webhooks
RUN python -m pip check \
    && python -m pip uninstall --yes pip \
    && rm -rf /usr/local/lib/python*/ensurepip
RUN groupadd --system --gid 1000 spectarr \
    && useradd --system --uid 1000 --gid spectarr --home-dir /app spectarr \
    && mkdir -p /data/storage /data/scratch /imports \
    && chown -R spectarr:spectarr /app /data

COPY --from=dashboard-build --chown=spectarr:spectarr /build/frontend/dist /app/dashboard

EXPOSE 8000 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "__import__('urllib.request').request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

ENTRYPOINT ["spectarr-server"]
