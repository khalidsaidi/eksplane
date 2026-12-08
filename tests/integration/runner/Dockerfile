FROM ubuntu:26.04
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip docker.io docker-buildx git jq \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL https://awscli.amazonaws.com/awscli-exe-linux-x86_64-2.35.0.zip -o /tmp/aws.zip \
    && unzip -q /tmp/aws.zip -d /tmp && /tmp/aws/install \
    && curl -fsSL https://get.helm.sh/helm-v3.17.3-linux-amd64.tar.gz | tar -xz -C /tmp \
    && install /tmp/linux-amd64/helm /usr/local/bin/helm && rm -rf /tmp/aws* /tmp/linux-amd64
COPY transport.bash /opt/eksplane-test-transport.bash
