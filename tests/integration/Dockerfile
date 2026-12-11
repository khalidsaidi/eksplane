FROM ubuntu:26.04

ARG DEBIAN_FRONTEND=noninteractive
# Package mirrors drop connections now and then; retry instead of failing the whole run.
RUN echo 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/80-retries
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash ca-certificates curl git unzip jq python3 python3-venv \
    docker.io docker-compose-v2 iproute2 iptables openssl procps \
    nfs-common util-linux xz-utils make gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*

# renovate: datasource=github-releases depName=hashicorp/terraform extractVersion=^v(?<version>.+)$
ARG TERRAFORM_VERSION=1.17.3
# renovate: datasource=github-releases depName=helm/helm extractVersion=^v(?<version>.+)$
ARG HELM_VERSION=4.3.3
# renovate: datasource=github-releases depName=kubernetes-sigs/kind extractVersion=^v(?<version>.+)$
ARG KIND_VERSION=0.33.0
# renovate: datasource=github-releases depName=kubernetes/kubernetes extractVersion=^v(?<version>.+)$
ARG KUBECTL_VERSION=1.37.4
# renovate: datasource=github-tags depName=aws/aws-cli
ARG AWSCLI_VERSION=2.43.7
# renovate: datasource=github-releases depName=aws/aws-emulator extractVersion=^v(?<version>.+)$
ARG EMULATOR_VERSION=1.0.1111
# renovate: datasource=github-releases depName=astral-sh/uv
ARG UV_VERSION=0.13.13

RUN curl -fsSL "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_amd64.zip" -o /tmp/terraform.zip \
    && unzip /tmp/terraform.zip terraform -d /usr/local/bin \
    && curl -fsSL "https://get.helm.sh/helm-v${HELM_VERSION}-linux-amd64.tar.gz" | tar -xz -C /tmp \
    && install /tmp/linux-amd64/helm /usr/local/bin/helm \
    && curl -fsSL "https://kind.sigs.k8s.io/dl/v${KIND_VERSION}/kind-linux-amd64" -o /usr/local/bin/kind \
    && curl -fsSL "https://dl.k8s.io/release/v${KUBECTL_VERSION}/bin/linux/amd64/kubectl" -o /usr/local/bin/kubectl \
    && chmod +x /usr/local/bin/kind /usr/local/bin/kubectl \
    && curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64-${AWSCLI_VERSION}.zip" -o /tmp/aws.zip \
    && unzip -q /tmp/aws.zip -d /tmp && /tmp/aws/install \
    && curl -fsSL "https://downloads.aws.com/aws-emulator/packages/aws-emulator/LTS/aws-emulator_${EMULATOR_VERSION}-1_amd64.deb" -o /tmp/emulator.deb \
    && apt-get update && apt-get install -y /tmp/emulator.deb \
    && rm -rf /tmp/aws /tmp/aws.zip /tmp/terraform.zip /tmp/linux-amd64 /tmp/emulator.deb /var/lib/apt/lists/*

# LocalEmu gets its own Python: its dependency ranges do not resolve on the
# base image's Python 3.14 (it needs aws-sam-translator >= 1.105 while
# moto-ext[all] caps it at 1.103 there). Raise this once LocalEmu installs on 3.14.
ARG LOCALEMU_PYTHON=3.13
ENV UV_PYTHON_INSTALL_DIR=/opt/uv-python LOCALEMU_PYTHON=${LOCALEMU_PYTHON}
RUN curl -fsSL "https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/uv-x86_64-unknown-linux-gnu.tar.gz" | tar -xz -C /tmp \
    && install /tmp/uv-x86_64-unknown-linux-gnu/uv /usr/local/bin/uv && rm -rf /tmp/uv-x86_64-unknown-linux-gnu \
    && uv python install "${LOCALEMU_PYTHON}"

RUN python3 -m venv /opt/lab-python
ENV PATH="/opt/lab-python/bin:${PATH}"
COPY requirements.txt /opt/lab/requirements.txt
RUN pip install --no-cache-dir -r /opt/lab/requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm haproxy \
    && rm -rf /var/lib/apt/lists/*
# The browser's system packages come from Ubuntu's mirrors, which are briefly inconsistent while
# they publish updates (a listed package answers 404). Try again after a pause before giving up.
RUN for attempt in 1 2 3 4; do \
      playwright install --with-deps chromium && exit 0; \
      echo "Browser install failed (attempt $attempt); retrying in 60 seconds" >&2; sleep 60; apt-get update; \
    done; exit 1
ENV AWS_EC2_METADATA_DISABLED=true EMULATOR_TELEMETRY=off PYTHONUNBUFFERED=1
WORKDIR /work
ENTRYPOINT ["python", "/source/tests/integration/lab.py"]
