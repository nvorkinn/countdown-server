# The IP location data the settings page suggests a weather place from (broker/services/geoip.py).
# Data, not code, so it is fetched once on the build machine whatever platform the image is for.
# UV_PYTHON and UV_VERSION are the Python and uv versions in .tool-versions, which the workflows pass in: the ones the
# tests run on.
ARG UV_PYTHON
ARG UV_VERSION
FROM --platform=$BUILDPLATFORM python:${UV_PYTHON}-slim AS fetch
COPY scripts/fetch_geodata.py /

# One stage and one layer per file, each keyed on its version on the server (`fetch_geodata.py versions`, which the
# release and test builds pass in): a build cache keeps a file until it changes there, and the image's layer for it
# with it, so a host pulls the 60 MB DB-IP layer again only when DB-IP publishes a new month. GeoNames' small file
# changes daily. Left empty (a local build), the first download is kept.
FROM fetch AS dbip
ARG DBIP_VERSION
RUN python /fetch_geodata.py dbip /geodata "$DBIP_VERSION"

FROM fetch AS places
ARG PLACES_VERSION
RUN python /fetch_geodata.py places /geodata

# The US ZIP codes' centres, counties and boundaries (the Census's, rarely changed; the boundaries, a 20 MB layer from
# a 66 MB download, only with each census) and New York's subway stations (MTA's static GTFS, a few times a year).
FROM fetch AS zctas
ARG ZCTAS_VERSION
RUN python /fetch_geodata.py zctas /geodata

FROM fetch AS zcta_shapes
ARG ZCTA_SHAPES_VERSION
RUN python /fetch_geodata.py zcta_shapes /geodata

FROM fetch AS mta
ARG MTA_VERSION
RUN python /fetch_geodata.py mta /geodata

# Los Angeles's Metro Rail stations and bus stops (LA Metro's static GTFS): about 650 kB from 24 MB of downloads.
FROM fetch AS lametro
ARG LAMETRO_VERSION
RUN python /fetch_geodata.py lametro /geodata

# The pmtiles CLI (protomaps/go-pmtiles), which the bikes map provider cuts the Bikes tab's maps with
# (broker/services/bikes_map.py): a release's Linux build for the image's architecture, checked against the SHA-256
# GitHub lists for that release's file before it is unpacked. Renovate doesn't bump it: a new version takes both
# digests by hand, from `gh release view v<version> -R protomaps/go-pmtiles --json assets`.
FROM --platform=$BUILDPLATFORM python:${UV_PYTHON}-slim AS pmtiles
ARG TARGETARCH
ARG PMTILES_VERSION=1.31.2
RUN case "$TARGETARCH" in \
      amd64) arch=x86_64 sha256=3ed7dbf4ec2e6dfe5e25b6f70d1ffc932729f93c86db353bf514dd71010a312f ;; \
      arm64) arch=arm64 sha256=f8bd47e7ea866863489cad588fbaf2f31f42e5821f7a03f009b3769f05801cb1 ;; \
      *) echo "No pmtiles build for $TARGETARCH" >&2; exit 1 ;; \
    esac \
    && python -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' \
      "https://github.com/protomaps/go-pmtiles/releases/download/v${PMTILES_VERSION}/go-pmtiles_${PMTILES_VERSION}_Linux_${arch}.tar.gz" \
      /pmtiles.tar.gz \
    && printf '%s  %s\n' "$sha256" /pmtiles.tar.gz > /pmtiles.sha256 \
    && sha256sum --check --strict /pmtiles.sha256 \
    && mkdir /pmtiles \
    && tar -xzf /pmtiles.tar.gz -C /pmtiles pmtiles

FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

# The Python .tool-versions pins (UV_PYTHON, above), which the tests run on.
FROM python:${UV_PYTHON}-slim
# Again in this stage, so uv picks that Python too.
ARG UV_PYTHON

# Debian's security fixes the base image hasn't been rebuilt on yet (`.trivyignore` lists none for it), and no pip: the
# app runs from /app/.venv, which uv fills, so the base interpreter's pip (and the copies of msgpack, setuptools and
# urllib3 inside it, which Trivy flags) is never used.
# APT_UPGRADES (a hash of the base image's pending Debian upgrades, from the workflows) rebuilds this layer when one
# ships: without it the build cache kept an upgrade from before a fix, OpenSSL's 3.5.10 among them.
ARG APT_UPGRADES
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes pip

WORKDIR /app

ENV PYTHONUNBUFFERED=1

# The dependencies as uv.lock pins them (no dev or lint group), in /app/.venv. vendor/countdown-api (the store
# contract) is installed editable, so it has to stay where it is. uv is only mounted and keeps no cache, so neither is
# left behind.
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY vendor/countdown-api/ vendor/countdown-api/
COPY pyproject.toml uv.lock ./
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv uv sync --locked --no-default-groups --no-cache
ENV PATH="/app/.venv/bin:$PATH"

COPY --from=dbip /geodata/ geodata/
COPY --from=places /geodata/ geodata/
COPY --from=zctas /geodata/ geodata/
COPY --from=zcta_shapes /geodata/ geodata/
COPY --from=mta /geodata/ geodata/
COPY --from=lametro /geodata/ geodata/
COPY --from=pmtiles /pmtiles/pmtiles /usr/local/bin/pmtiles
COPY broker/ broker/
COPY wsgi.py gunicorn.conf.py ./

EXPOSE 5000

CMD ["gunicorn", "--bind", "0.0.0.0:5000", "wsgi:app"]
