# syntax=docker/dockerfile:1
# Report image for the CS 263 study: analysis Python (pinned
# analysis/requirements.txt) and TeX Live + latexmk from the same pinned
# Ubuntu snapshot as the other images. Build context: analysis/ (for
# requirements.txt). `make report-docker` runs
# analysis/report_assets.py and latexmk inside it.
ARG UBUNTU_IMAGE=ubuntu@sha256:fe81560990fae86dc4743202b2cb4d3df98d0bcf949173cecef15ce1127ef852
FROM ${UBUNTU_IMAGE}
ARG APT_SNAPSHOT=20261101T000000Z
ENV DEBIAN_FRONTEND=noninteractive
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates; \
    sed -i -E "s#http://(archive|security).ubuntu.com/ubuntu/?#https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/#" /etc/apt/sources.list.d/ubuntu.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        python3 python3-venv make latexmk texlive-latex-base texlive-latex-recommended \
        texlive-latex-extra texlive-fonts-recommended lmodern poppler-utils; \
    rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/requirements.txt
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /opt/requirements.txt && \
    dpkg-query -W -f='${Package}\t${Version}\n' > /opt/apt-packages.tsv && /opt/venv/bin/pip freeze > /opt/pip-freeze.txt
ENV PATH=/opt/venv/bin:${PATH}
WORKDIR /work
