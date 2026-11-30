FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
      curl \
      git \
      jq \
      python3 \
      python3-pip \
      python3-venv \
    && rm -rf /var/lib/apt/lists/*

# Pre-bake core Python test & lint tooling into an immutable venv
RUN python3 -m venv /opt/factory-venv \
    && /opt/factory-venv/bin/pip install --no-cache-dir \
       pytest pytest-split pytest-rerunfailures ruff

ENV PATH="/opt/factory-venv/bin:${PATH}"

# Create non-root runner user matching compose.yaml UID/GID 10001
RUN groupadd -g 10001 runner \
    && useradd -m -u 10001 -g 10001 -s /bin/bash runner \
    && mkdir -p /work \
    && chown -R 10001:10001 /work /home/runner

USER 10001:10001
WORKDIR /work

ENTRYPOINT ["/bin/bash", "-lc"]
CMD ["echo 'Configure GitHub Actions runner binary in /opt/actions-runner before production launch.'"]
