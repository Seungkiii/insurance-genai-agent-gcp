# Job image for the site runner: git to fetch the repo, the Dagger CLI to drive the shared engine. Built outside, imported.
FROM alpine:3.24.1 AS get
ARG DAGGER_VERSION=v0.21.11
ARG TARGETARCH
RUN apk add --no-cache curl \
 && cd /tmp \
 && curl -fsSLO "https://github.com/dagger/dagger/releases/download/${DAGGER_VERSION}/dagger_${DAGGER_VERSION}_linux_${TARGETARCH}.tar.gz" \
 && curl -fsSLO "https://github.com/dagger/dagger/releases/download/${DAGGER_VERSION}/checksums.txt" \
 && grep "dagger_${DAGGER_VERSION}_linux_${TARGETARCH}.tar.gz" checksums.txt | sha256sum -c - \
 && tar -xzf "dagger_${DAGGER_VERSION}_linux_${TARGETARCH}.tar.gz" dagger

FROM alpine:3.24.1
RUN apk add --no-cache git
COPY --from=get /tmp/dagger /usr/local/bin/dagger
ENV DAGGER_NO_NAG=1
