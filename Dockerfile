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
COPY broker/ broker/
COPY wsgi.py gunicorn.conf.py ./

EXPOSE 5000

CMD ["gunicorn", "--bind", "0.0.0.0:5000", "wsgi:app"]
