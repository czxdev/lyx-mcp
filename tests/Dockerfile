ARG BASE_IMAGE=debian:trixie-slim
FROM ${BASE_IMAGE}

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install --no-install-recommends -y \
        ca-certificates lyx poppler-utils python3-venv \
        texlive-latex-base texlive-latex-recommended texlive-plain-generic \
    && rm -rf /var/lib/apt/lists/*

ENV PATH="/opt/venv/bin:${PATH}"
WORKDIR /workspace
COPY pyproject.toml ./
COPY src/ src/
RUN python3 -m venv /opt/venv && python -m pip install --no-cache-dir '.[dev]'
COPY tests/ tests/

ENTRYPOINT ["sh", "tests/run-integration.sh"]
