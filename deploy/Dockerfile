# syntax=docker/dockerfile:1.29.0@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183

# An empty stage unless the build names a local pinned-package mirror for it
# (--build-context apt-mirror=<dir>, scripts/deployment/apt_mirror.py).  The apt RUNs
# read /apt-mirror/<snapshot host> when it is there and put the snapshot URI back
# before the layer is committed, so the image is the same from either source.
FROM scratch AS apt-mirror

# Capture: `docker buildx build --target apt-capture --output type=local,dest=<dir>`
# exports what apt fetched for the builder and runtime-tree installs below (same base, same
# sources rewrite, same package arguments, --download-only) for apt_mirror.py capture.
# The base image stores indexes recompressed (GzipIndexes); the capture keeps
# them as fetched or decompressed, so each matches a hash its InRelease lists.
# The default target is the last stage, so release builds never run this.
FROM python:3.15.3-slim-trixie@sha256:3d798c82cc312c95993cb79b1b22b02c838fc5fa6f43beb5cffe75d067cadc4e AS apt-capture-work
ARG DEBIAN_SNAPSHOT=20261208T173612Z
RUN sed -i \
        -e "s|http://deb.debian.org/debian-security|https://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}|" \
        -e "s|http://deb.debian.org/debian|https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}|" \
        /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Check-Valid-Until=false -o Acquire::GzipIndexes=false update \
    && apt-get install --yes --no-install-recommends --download-only build-essential \
    && apt-get install --yes --no-install-recommends --download-only \
        zlib1g=1:1.3.dfsg+really1.3.1-1+deb13u1 \
        libssl3t64=3.5.10-1~deb13u1 \
        libzstd1=1.5.7+dfsg-1+deb13u1 \
        tzdata=2026f-0+deb13u1 \
        libc6=2.41-12+deb13u6

FROM scratch AS apt-capture
COPY --from=apt-capture-work /var/lib/apt/lists /lists
COPY --from=apt-capture-work /var/cache/apt/archives /archives

FROM python:3.15.3-slim-trixie@sha256:3d798c82cc312c95993cb79b1b22b02c838fc5fa6f43beb5cffe75d067cadc4e AS builder

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Keep compiler-produced archives in this stage independent of wall-clock time.
# The image's own timestamps come from the SOURCE_DATE_EPOCH build argument
# (the revision's commit time, which build_release_image.py passes), not from
# this stage-local environment.
ENV SOURCE_DATE_EPOCH="0" \
    PIP_DISABLE_PIP_VERSION_CHECK="1" \
    PIP_NO_CACHE_DIR="1" \
    PYTHONDONTWRITEBYTECODE="1"

# pyswisseph is built without its swephelp (contrib) part, which holds every C++
# translation unit, so the extension is plain C: compile and link it with gcc
# (linking through g++ would add libstdc++ to its DT_NEEDED entries for nothing),
# and the runtime tree carries no libstdc++.
ENV CC="gcc" \
    LDSHARED="gcc -shared" \
    CFLAGS="-g0"
# pip builds in a randomly named temporary directory, and debug information would carry that path
# into the extension, so two clean builds of one revision would differ. -g0 leaves generated code unchanged.

WORKDIR /build

# Install the toolchain from the same Debian snapshot the pinned base
# image records in its sources (the commented snapshot URIs of its
# /etc/apt/sources.list.d/debian.sources), or a later one, not from whatever the
# mirror serves on build day.  The base records 20261123T000000Z (Debian 13.8);
# this one is 20261208T173612Z (still Debian 13.8; debian-security holds
# libssl3t64 3.5.10-1~deb13u1 (advisory 6682-1) and libzstd1 1.5.7+dfsg-1+deb13u1
# (advisory 6657-1) from 20261204T051318Z, and libc6 2.41-12+deb13u6 (advisory
# 6693-1) from 20261208T173612Z), which the base predates, besides zlib
# 1:1.3.dfsg+really1.3.1-1+deb13u1 (CVE-2026-85091, from 20261107T144357Z); the
# runtime-tree stage pins those versions from the same snapshot.  The
# snapshot's Release files are past their Valid-Until, so that check is off;
# they are fetched over HTTPS so a party on the path cannot replay an older,
# still validly signed Release.  pyswisseph is built without swephelp, so it
# needs neither libsqlite3-dev nor pkg-config.
ARG DEBIAN_SNAPSHOT=20261208T173612Z
RUN --mount=type=bind,from=apt-mirror,target=/apt-mirror sed -i \
        -e "s|http://deb.debian.org/debian-security|https://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}|" \
        -e "s|http://deb.debian.org/debian|https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}|" \
        /etc/apt/sources.list.d/debian.sources \
    && grep -q "https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}" /etc/apt/sources.list.d/debian.sources \
    && ! grep -q 'deb.debian.org' /etc/apt/sources.list.d/debian.sources \
    && ! grep -q '^URIs: http:' /etc/apt/sources.list.d/debian.sources \
    && apt_base=https://snapshot.debian.org/ \
    && if [ -d /apt-mirror/snapshot.debian.org ]; then apt_base=file:/apt-mirror/snapshot.debian.org/; fi \
    && sed -i "s|https://snapshot.debian.org/|${apt_base}|" /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Check-Valid-Until=false update \
    && apt-get install --yes --no-install-recommends build-essential \
    && sed -i "s|${apt_base}|https://snapshot.debian.org/|" /etc/apt/sources.list.d/debian.sources \
    && rm -rf /var/lib/apt/lists/*

COPY deploy/requirements.lock /build/requirements.lock
COPY deploy/build-requirements.lock /build/build-requirements.lock
COPY third_party/pyswisseph/pyswisseph-2.10.3.2.tar.gz /source/pyswisseph-2.10.3.2.tar.gz
COPY third_party/pyswisseph/patches /source/pyswisseph-patches
# The locked wheels, downloaded and hash-checked by build_release_image before
# the build; pip below reads only this directory, in a step with no network.
COPY wheelhouse /wheelhouse

# The image build needs only pyswisseph's build backend (setuptools and
# wheel), so only those two pinned entries of build-requirements.lock are
# installed, and every other distribution must arrive as a wheel.
#
# pyswisseph is the one distribution built here, from the retained sdist, and
# without swephelp: its setup.py hard-codes `use_swephelp = True`, which compiles
# the swephelp C++ sources (and links libstdc++ and libsqlite3) for the
# `swisseph.contrib` submodule the service never imports.  The sdist's SHA-256
# is checked BEFORE it is unpacked and patched; pip cannot check a hash on a
# directory, so the other locked distributions are installed from a copy of
# requirements.lock without the pyswisseph block, each by its own hash.  The
# patch must change exactly that one line, and the built extension must carry no
# libstdc++, no libsqlite3 and no `contrib` submodule.
#
# After unpacking, and before the setup.py edit, the Swiss Ephemeris sources
# under libswe/ receive the upstream fixes in third_party/pyswisseph/patches:
# the directory must hold exactly the files MANIFEST.json lists, each with its
# recorded SHA-256, and each applies in order with no fuzz and no offset guess
# (patch --fuzz=0 --forward --batch fails on any reject).
RUN --network=none python -c 'import re,sys; from pathlib import Path; blocks=re.findall(r"^((?:setuptools|wheel)==[^\n]*(?:\n[ \t]+[^\n]*)*)", Path("/build/build-requirements.lock").read_text(), flags=re.M); names=sorted(b.split("==")[0] for b in blocks); names==["setuptools","wheel"] or sys.exit("image build lock subset is not exactly setuptools and wheel"); Path("/build/image-build.lock").write_text("\n".join(re.sub(r"\n[ \t]+#.*", "", b) for b in blocks)+"\n")' \
    && python -c 'import re,sys; from pathlib import Path; blocks=re.findall(r"^([A-Za-z0-9_.-]+==[^\n]*(?:\n[ \t]+[^\n]*)*)", Path("/build/requirements.lock").read_text(), flags=re.M); kept=[b for b in blocks if not b.startswith("pyswisseph==")]; len(kept)==len(blocks)-1 or sys.exit("requirements.lock does not hold exactly one pyswisseph block"); Path("/build/wheel-requirements.lock").write_text("\n".join(re.sub(r"\n[ \t]+#.*", "", b) for b in kept)+"\n")' \
    && python -m venv /opt/venv \
    && mkdir --parents /wheels \
    && python -m pip install \
        --disable-pip-version-check \
        --no-index \
        --find-links /wheelhouse \
        --require-hashes \
        --no-deps \
        --requirement /build/image-build.lock \
    && python -m pip wheel \
        --disable-pip-version-check \
        --no-index \
        --find-links /wheelhouse \
        --require-hashes \
        --no-build-isolation \
        --only-binary=:all: \
        --wheel-dir /wheels \
        --requirement /build/wheel-requirements.lock \
    && printf '%s  %s\n' c54c305e83dbd5d2b71e58d8a69d8ee41de24c4d3328ce09e2af860a3537624d /source/pyswisseph-2.10.3.2.tar.gz \
        | sha256sum --check --strict \
    && mkdir --parents /build/pyswisseph \
    && tar --extract --gzip --strip-components=1 --directory /build/pyswisseph --file /source/pyswisseph-2.10.3.2.tar.gz \
    && python -c 'import hashlib,json,sys; from pathlib import Path; d=Path("/source/pyswisseph-patches"); m=json.loads((d/"MANIFEST.json").read_text()); names=[p["file"] for p in m["patches"]]; on_disk=sorted(f.name for f in d.iterdir() if f.name!="MANIFEST.json"); (names and on_disk==sorted(names) and names==sorted(names)) or sys.exit("pyswisseph patches directory is not exactly the manifest"); bad=[p["file"] for p in m["patches"] if hashlib.sha256((d/p["file"]).read_bytes()).hexdigest()!=p["sha256"]]; bad and sys.exit(f"pyswisseph patch hash mismatch: {bad}"); Path("/build/pyswisseph-patches.series").write_text("".join(str(d/n)+"\n" for n in names))' \
    && while read -r patch_file; do patch --directory=/build/pyswisseph --strip=1 --forward --batch --fuzz=0 --input="$patch_file" || exit 1; done < /build/pyswisseph-patches.series \
    && sed -i 's/^use_swephelp = True$/use_swephelp = False/' /build/pyswisseph/setup.py \
    && [ "$(grep -c '^use_swephelp = False$' /build/pyswisseph/setup.py)" = 1 ] \
    && ! grep -q 'use_swephelp = True' /build/pyswisseph/setup.py \
    && python -m pip wheel \
        --disable-pip-version-check \
        --no-index \
        --no-build-isolation \
        --no-deps \
        --wheel-dir /wheels \
        /build/pyswisseph \
    && find /wheels -type f -name '*.whl' -exec \
        /opt/venv/bin/python -m pip install \
        --disable-pip-version-check \
        --no-index \
        --no-deps \
        {} + \
    && /opt/venv/bin/python -c \
        'import platform,sys,swisseph; ok=platform.python_version()=="3.15.3" and swisseph.version=="2.10.03" and not hasattr(swisseph,"contrib"); sys.exit(0 if ok else "Python or Swiss Ephemeris version mismatch, or swephelp is still built in")' \
    && readelf -d /opt/venv/lib/python3.15/site-packages/swisseph.*.so | grep -q 'NEEDED.*libc\.so\.6' \
    && ! readelf -d /opt/venv/lib/python3.15/site-packages/swisseph.*.so | grep -Eq 'NEEDED.*(libstdc\+\+|libsqlite3)' \
    && /opt/venv/bin/python -m pip uninstall --yes pip \
    && find /opt/venv -depth -type d -name __pycache__ -exec rm --recursive {} +

# The licence texts of what the extension compiles, taken from the exact sdist
# the builder compiles: the runtime image's THIRD_PARTY_NOTICES.md names them.
# A stage of its own, so the application layers can be built without the builder
# (and so without apt).
FROM python:3.15.3-slim-trixie@sha256:3d798c82cc312c95993cb79b1b22b02c838fc5fa6f43beb5cffe75d067cadc4e AS licenses

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

COPY third_party/pyswisseph/pyswisseph-2.10.3.2.tar.gz /source/pyswisseph-2.10.3.2.tar.gz

RUN --network=none mkdir --parents /licenses \
    && tar --extract --gzip --to-stdout --file /source/pyswisseph-2.10.3.2.tar.gz \
        pyswisseph-2.10.3.2/LICENSE.txt > /licenses/LICENSE.txt \
    && tar --extract --gzip --to-stdout --file /source/pyswisseph-2.10.3.2.tar.gz \
        pyswisseph-2.10.3.2/libswe/LICENSE > /licenses/SWISS_EPHEMERIS_LICENSE \
    && tar --extract --gzip --to-stdout --file /source/pyswisseph-2.10.3.2.tar.gz \
        pyswisseph-2.10.3.2/swephelp/LICENSE.txt > /licenses/SWEPHELP_LICENSE \
    && grep -q 'GNU AFFERO GENERAL PUBLIC LICENSE' /licenses/LICENSE.txt \
    && grep -q 'This file is part of Swiss Ephemeris' /licenses/SWISS_EPHEMERIS_LICENSE \
    && grep -q 'GNU GENERAL PUBLIC LICENSE' /licenses/SWEPHELP_LICENSE

# The application layers: the data and code layers of the image, built from the
# pinned base alone with no network, so they can be rebuilt without apt (see
# build_release_image.py --reuse-system-layer).  The bytecode is compiled here
# under the same prefix and flags the system layer's was, which keeps the cache
# paths and bytes what a full build produces.
FROM python:3.15.3-slim-trixie@sha256:3d798c82cc312c95993cb79b1b22b02c838fc5fa6f43beb5cffe75d067cadc4e AS app-tree

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

ENV PYTHONDONTWRITEBYTECODE="1" \
    PYTHONPYCACHEPREFIX="/opt/pycache"

WORKDIR /app

COPY backend/place_data /app/backend/place_data
COPY backend/ephe /app/backend/ephe
COPY backend/app /app/backend/app
COPY deploy/ephemeris.sha256 /app/deploy/ephemeris.sha256
COPY deploy/frontend-contract.json /app/deploy/frontend-contract.json
COPY deploy/entrypoint.py /app/deploy/entrypoint.py
COPY deploy/container_healthcheck.py /app/deploy/container_healthcheck.py
COPY scripts/verification/verify_ephemeris_integrity.py /app/scripts/verification/verify_ephemeris_integrity.py
COPY scripts/verification/verify_place_catalog.py /app/scripts/verification/verify_place_catalog.py
COPY LICENSE /app/LICENSE
COPY --from=licenses /licenses/LICENSE.txt /app/third_party/pyswisseph/LICENSE.txt
COPY --from=licenses /licenses/SWISS_EPHEMERIS_LICENSE /app/third_party/pyswisseph/SWISS_EPHEMERIS_LICENSE
COPY --from=licenses /licenses/SWEPHELP_LICENSE /app/third_party/pyswisseph/SWEPHELP_LICENSE

RUN --network=none --mount=type=bind,target=/build-context,readonly \
    if [ -f /build-context/THIRD_PARTY_NOTICES.md ]; then \
        install -m 0444 /build-context/THIRD_PARTY_NOTICES.md \
            /app/THIRD_PARTY_NOTICES.md; \
    elif [ -f /build-context/publication/public_overlay/THIRD_PARTY_NOTICES.md ]; then \
        install -m 0444 \
            /build-context/publication/public_overlay/THIRD_PARTY_NOTICES.md \
            /app/THIRD_PARTY_NOTICES.md; \
    else \
        echo "missing THIRD_PARTY_NOTICES.md in supported build context" >&2; \
        exit 1; \
    fi

# The application's bytecode: unchecked-hash .pyc files carry no timestamps
# (reproducible) and are never revalidated, which is right for files that cannot
# change.  The cache sits under PYTHONPYCACHEPREFIX, outside /app, so the /app
# tree stays exactly the copied sources.
RUN --network=none python -m compileall -q -j 0 --invalidation-mode unchecked-hash \
        /app/backend/app /app/scripts/verification /app/deploy/container_healthcheck.py /app/deploy/entrypoint.py

# The place catalogue's full check (SQLite integrity_check, metadata, row counts
# and every recorded correction read back) runs here, with the same base image
# and SQLite the runtime stage carries, and fails the build on any error.  The
# entrypoint then only compares size and SHA-256 with the manifest copied beside
# it, which binds the started bytes to the ones checked here.
RUN --network=none python /app/scripts/verification/verify_place_catalog.py --check --installed-image

RUN --network=none chmod 0555 /app/deploy/entrypoint.py \
    /app/deploy/container_healthcheck.py \
    /app/scripts/verification/verify_ephemeris_integrity.py \
    /app/scripts/verification/verify_place_catalog.py \
    && find /app /opt/pycache -type d -exec chmod 0555 {} + \
    && find /app /opt/pycache -type f -exec chmod go-w {} +

# The last two layers of the runtime stage: the data (place catalogue and
# ephemeris, rarely changed) and the code (what a code change rebuilds).
RUN --network=none set -eu; \
    mkdir --parents /layers/data /layers/code/opt/pycache; \
    cp --archive --parents /app/backend/place_data /app/backend/ephe /layers/data/; \
    cp --archive /opt/pycache/app /layers/code/opt/pycache/app; \
    chmod 0555 /layers/code/opt /layers/code/opt/pycache; \
    cp --archive --parents /app /layers/code/; \
    rm --recursive /layers/code/app/backend/place_data /layers/code/app/backend/ephe

# Only the two application layers, with the metadata of the final stage below
# (a test keeps the two in step).  build_release_image.py --reuse-system-layer
# builds this target and puts the previous release's system layer under it.
FROM scratch AS app-image

ARG VCS_REF
ARG PUBLICATION_STATUS
LABEL org.opencontainers.image.title="Classical Astrology" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.source="https://github.com/sa3952/Armillary" \
      org.projectarmillary.publication.status="${PUBLICATION_STATUS}" \
      org.classical-astrology.frontend.mode="external-release-v1"

ENV CLASSICAL_ASTROLOGY_REQUIRE_FRONTEND_RELEASE="1" \
    CLASSICAL_ASTROLOGY_SOURCE_REVISION="${VCS_REF}" \
    LANG="C.UTF-8" \
    PATH="/opt/venv/bin:/usr/local/bin" \
    PYTHON_VERSION="3.15.3" \
    PYTHONFAULTHANDLER="1" \
    PYTHONUNBUFFERED="1" \
    PYTHONDONTWRITEBYTECODE="1" \
    PYTHONPYCACHEPREFIX="/opt/pycache"

COPY --from=app-tree /layers/data/ /
COPY --from=app-tree /layers/code/ /

WORKDIR /app

USER 10001:10001
EXPOSE 8000

# Every 30 s: liveness, plus a synthetic chart and place search every 10th run
# and after any failure; three consecutive failures in a container that was
# healthy once make the probe end PID 1 so the restart policy restarts it
# (deploy/container_healthcheck.py).  A busy 503 is never a failure; after ten
# minutes of nothing else the container is marked unhealthy, not restarted.
# The 45 s timeout covers liveness and readiness (3.5 s each), a chart that
# waits out the 18 s queue budget (25 s) and the place search (8 s).  Start
# runs are 2 s apart (Docker >= 25).
HEALTHCHECK --interval=30s --timeout=45s --start-period=60s --start-interval=2s --retries=3 \
    CMD ["/opt/venv/bin/python", "/app/deploy/container_healthcheck.py"]

ENTRYPOINT ["/opt/venv/bin/python", "/app/deploy/entrypoint.py"]
# Worker recycling (--limit-max-requests with jitter) is supervised by
# backend/app/worker_supervisor.py: a worker over its limit is retired only after
# its replacement is serving, one at a time, so both workers are never out
# together (stock uvicorn lets each exit first and the site stalled ~5 s).
# Worker health-check timeout 5 s bounds the wait on a hung or new worker.
# No header-read timeout exists in uvicorn/h11; slow headers are bounded by the
# edge (client_header_timeout 5s), and the app port is never published.
CMD ["/opt/venv/bin/python", "-c", "import sys; sys.path.insert(0, '/app/backend'); from app.worker_supervisor import main; main()", "app.main:create_app", "--factory", "--app-dir", "/app/backend", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--loop", "asyncio", "--http", "h11", "--ws", "none", "--no-access-log", "--no-server-header", "--timeout-worker-healthcheck", "5", "--timeout-graceful-shutdown", "25", "--backlog", "32", "--limit-max-requests", "1000", "--limit-max-requests-jitter", "200", "--no-proxy-headers"]

# The pinned base itself, without the compiler: the only source of the files the
# runtime image holds besides the builder's virtual environment and the application.
FROM python:3.15.3-slim-trixie@sha256:3d798c82cc312c95993cb79b1b22b02c838fc5fa6f43beb5cffe75d067cadc4e AS runtime-tree

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

ARG VCS_REF
ARG PUBLICATION_STATUS
RUN case "${VCS_REF}" in \
      ????????????????????????????????????????) \
        case "${VCS_REF}" in *[!0-9a-f]*) false ;; *) true ;; esac ;; \
      *) false ;; \
    esac \
    && case "${PUBLICATION_STATUS}" in \
      provisional_unpublished|published_anonymously_reachable) true ;; \
      *) false ;; \
    esac

# The runtime image's Debian files come from this stage, so the security fixes
# it needs are pinned here, from the same snapshot as the builder (same sources
# rewrite, same reasons): zlib1g with the fix for CVE-2026-85091 (the Debian 13.8
# base already carries it; the pin keeps a base change from silently going
# back), and libssl3t64 and libzstd1 from trixie-security (advisories 6682-1 and
# 6657-1), which the base does not carry yet.  Only these packages of the
# OpenSSL and Zstandard sources are copied into the image.  The exact versions
# are named and read back: a snapshot without them stops the build.  tzdata is
# pinned to 2026f-0+deb13u1 (trixie and trixie-updates from 20261029T211301Z; the
# base carries 2026e) because backend/app/civil_time_sources.json
# tzdb_version_checked is 2026f and Gate D requires the image to match it.
# libc6 is pinned to 2.41-12+deb13u6 from trixie-security (advisory 6693-1, in
# the archive from 20261208T173612Z), which the base does not carry yet.
ARG DEBIAN_SNAPSHOT=20261208T173612Z
RUN --mount=type=bind,from=apt-mirror,target=/apt-mirror sed -i \
        -e "s|http://deb.debian.org/debian-security|https://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}|" \
        -e "s|http://deb.debian.org/debian|https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}|" \
        /etc/apt/sources.list.d/debian.sources \
    && grep -q "https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}" /etc/apt/sources.list.d/debian.sources \
    && ! grep -q 'deb.debian.org' /etc/apt/sources.list.d/debian.sources \
    && ! grep -q '^URIs: http:' /etc/apt/sources.list.d/debian.sources \
    && apt_base=https://snapshot.debian.org/ \
    && if [ -d /apt-mirror/snapshot.debian.org ]; then apt_base=file:/apt-mirror/snapshot.debian.org/; fi \
    && sed -i "s|https://snapshot.debian.org/|${apt_base}|" /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Check-Valid-Until=false update \
    && apt-get install --yes --no-install-recommends \
        zlib1g=1:1.3.dfsg+really1.3.1-1+deb13u1 \
        libssl3t64=3.5.10-1~deb13u1 \
        libzstd1=1.5.7+dfsg-1+deb13u1 \
        tzdata=2026f-0+deb13u1 \
        libc6=2.41-12+deb13u6 \
    && sed -i "s|${apt_base}|https://snapshot.debian.org/|" /etc/apt/sources.list.d/debian.sources \
    && rm -rf /var/lib/apt/lists/* \
    && [ "$(dpkg-query --show --showformat='${Version}' zlib1g)" = "1:1.3.dfsg+really1.3.1-1+deb13u1" ] \
    && [ "$(dpkg-query --show --showformat='${Version}' libssl3t64)" = "3.5.10-1~deb13u1" ] \
    && [ "$(dpkg-query --show --showformat='${Version}' libzstd1)" = "1.5.7+dfsg-1+deb13u1" ] \
    && [ "$(dpkg-query --show --showformat='${Version}' tzdata)" = "2026f-0+deb13u1" ] \
    && [ "$(dpkg-query --show --showformat='${Version}' libc6)" = "2.41-12+deb13u6" ]

ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE="1" \
    PYTHONPYCACHEPREFIX="/opt/pycache"

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY deploy/assemble_runtime_tree.py /build/assemble_runtime_tree.py
COPY deploy/image-runtime-packages.json /build/image-runtime-packages.json

COPY backend/place_data /app/backend/place_data
COPY backend/ephe /app/backend/ephe
COPY backend/app /app/backend/app
COPY deploy/ephemeris.sha256 /app/deploy/ephemeris.sha256
COPY deploy/frontend-contract.json /app/deploy/frontend-contract.json
COPY deploy/entrypoint.py /app/deploy/entrypoint.py
COPY deploy/container_healthcheck.py /app/deploy/container_healthcheck.py
COPY scripts/verification/verify_ephemeris_integrity.py /app/scripts/verification/verify_ephemeris_integrity.py
COPY scripts/verification/verify_place_catalog.py /app/scripts/verification/verify_place_catalog.py
COPY LICENSE /app/LICENSE

# Bytecode, compiled once here: the root filesystem is read-only at run time,
# so without it every worker of every start (and every health probe) compiles
# each module it imports again.  The venv is compiled whole; of the standard library only the modules a started worker, the
# entrypoint checks and the health probe import (the rest would add ~11 MB for
# modules that are never loaded).  The application's own bytecode is compiled in
# the app-tree stage; /app is copied here only so that the import below finds
# the modules the application loads.
# unchecked-hash .pyc files carry no timestamps (reproducible) and are never
# revalidated, which is right for files that cannot change.
RUN python -c 'import py_compile, sys; sys.path.insert(0, "/app/backend"); import app.main, uvicorn.main, uvicorn.server, uvicorn.config, uvicorn.supervisors.multiprocess, uvicorn.protocols.http.h11_impl, uvicorn.lifespan.on, uvicorn.loops.asyncio, uvicorn.middleware.proxy_headers, argparse, hashlib, sqlite3, urllib.request, urllib.error; files = sorted({m.__file__ for m in list(sys.modules.values()) if (getattr(m, "__file__", None) or "").startswith("/usr/local/lib/python3.15/") and m.__file__.endswith(".py")}); len(files) > 100 or sys.exit("too few standard-library modules found to precompile"); [py_compile.compile(f, doraise=True, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH) for f in files]' \
    && python -m compileall -q -j 0 --invalidation-mode unchecked-hash \
        /opt/venv/lib/python3.15/site-packages

RUN find /opt/venv /opt/pycache -type d -exec chmod 0555 {} + \
    && find /opt/venv /opt/pycache -type f -exec chmod go-w {} +

# The system layer of the runtime stage, the largest and least often changed;
# the data and code layers come from the app-tree stage, so a code change
# rebuilds only those.  It is checked by running it: chroot sees only those
# files, so a library left out stops the build here rather than at the first request.  ldconfig writes the cache the
# loader needs to find libpython in /usr/local/lib.
RUN --network=none set -eu; \
    /usr/local/bin/python3.15 /build/assemble_runtime_tree.py \
        --destination /layers/system --manifest /build/image-runtime-packages.json; \
    printf '/usr/local/lib\n/usr/lib/%s\n' "$(basename "$(dirname /usr/lib/*/libc.so.6)")" \
        > /layers/system/etc/ld.so.conf; \
    ldconfig -r /layers/system; \
    rm --recursive --force /layers/system/etc/ld.so.conf /layers/system/var/cache; \
    chroot /layers/system /opt/venv/bin/python -c 'import ssl, sqlite3, zlib, zoneinfo, decimal, swisseph, pydantic_core, uvicorn.main'; \
    test -z "$(find /layers/system -name 'libstdc++*')"

FROM scratch

ARG VCS_REF
ARG PUBLICATION_STATUS
LABEL org.opencontainers.image.title="Classical Astrology" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.source="https://github.com/sa3952/Armillary" \
      org.projectarmillary.publication.status="${PUBLICATION_STATUS}" \
      org.classical-astrology.frontend.mode="external-release-v1"

ENV CLASSICAL_ASTROLOGY_REQUIRE_FRONTEND_RELEASE="1" \
    CLASSICAL_ASTROLOGY_SOURCE_REVISION="${VCS_REF}" \
    LANG="C.UTF-8" \
    PATH="/opt/venv/bin:/usr/local/bin" \
    PYTHON_VERSION="3.15.3" \
    PYTHONFAULTHANDLER="1" \
    PYTHONUNBUFFERED="1" \
    PYTHONDONTWRITEBYTECODE="1" \
    PYTHONPYCACHEPREFIX="/opt/pycache"

COPY --from=runtime-tree /layers/system/ /
COPY --from=app-tree /layers/data/ /
COPY --from=app-tree /layers/code/ /

WORKDIR /app

USER 10001:10001
EXPOSE 8000

# Every 30 s: liveness, plus a synthetic chart and place search every 10th run
# and after any failure; three consecutive failures in a container that was
# healthy once make the probe end PID 1 so the restart policy restarts it
# (deploy/container_healthcheck.py).  A busy 503 is never a failure; after ten
# minutes of nothing else the container is marked unhealthy, not restarted.
# The 45 s timeout covers liveness and readiness (3.5 s each), a chart that
# waits out the 18 s queue budget (25 s) and the place search (8 s).  Start
# runs are 2 s apart (Docker >= 25).
HEALTHCHECK --interval=30s --timeout=45s --start-period=60s --start-interval=2s --retries=3 \
    CMD ["/opt/venv/bin/python", "/app/deploy/container_healthcheck.py"]

ENTRYPOINT ["/opt/venv/bin/python", "/app/deploy/entrypoint.py"]
# Worker recycling (--limit-max-requests with jitter) is supervised by
# backend/app/worker_supervisor.py: a worker over its limit is retired only after
# its replacement is serving, one at a time, so both workers are never out
# together (stock uvicorn lets each exit first and the site stalled ~5 s).
# Worker health-check timeout 5 s bounds the wait on a hung or new worker.
# No header-read timeout exists in uvicorn/h11; slow headers are bounded by the
# edge (client_header_timeout 5s), and the app port is never published.
CMD ["/opt/venv/bin/python", "-c", "import sys; sys.path.insert(0, '/app/backend'); from app.worker_supervisor import main; main()", "app.main:create_app", "--factory", "--app-dir", "/app/backend", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--loop", "asyncio", "--http", "h11", "--ws", "none", "--no-access-log", "--no-server-header", "--timeout-worker-healthcheck", "5", "--timeout-graceful-shutdown", "25", "--backlog", "32", "--limit-max-requests", "1000", "--limit-max-requests-jitter", "200", "--no-proxy-headers"]
