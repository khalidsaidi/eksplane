FROM ubuntu:26.04
# renovate: datasource=github-tags depName=aws/aws-cli
ARG AWSCLI_VERSION=2.44.10
# renovate: datasource=github-releases depName=helm/helm extractVersion=^v(?<version>.+)$
ARG HELM_VERSION=4.3.3
# Package mirrors drop connections now and then; retry instead of failing the whole run.
RUN echo 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/80-retries
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip docker.io docker-buildx git jq \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64-${AWSCLI_VERSION}.zip" -o /tmp/aws.zip \
    && unzip -q /tmp/aws.zip -d /tmp && /tmp/aws/install \
    && curl -fsSL "https://get.helm.sh/helm-v${HELM_VERSION}-linux-amd64.tar.gz" | tar -xz -C /tmp \
    && install /tmp/linux-amd64/helm /usr/local/bin/helm && rm -rf /tmp/aws* /tmp/linux-amd64
COPY transport.bash /opt/eksplane-test-transport.bash
