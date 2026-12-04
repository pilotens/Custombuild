# syntax=docker/dockerfile:1.7
# Build the original privilege-drop helper with a patched, pinned Go toolchain.
FROM golang:1.26.11-alpine3.24@sha256:ecb67f987aa1a57794c91d19ade7ae0209f2f0f5496aaef9e6ae85ddf92d02ab AS gosu-builder
ENV GOTOOLCHAIN=local CGO_ENABLED=0 GOSUMDB=sum.golang.org
WORKDIR /src
ADD --checksum=sha256:cd9719b775dbfedae53923c9b0dc792b66d42c51e0b36652ed6f747fbadc0164 https://codeload.github.com/tianon/gosu/tar.gz/refs/tags/1.19 /tmp/gosu-1.19.tar.gz
RUN tar -xzf /tmp/gosu-1.19.tar.gz --strip-components=1 \
    && go mod download \
    && go mod verify \
    && go build -mod=readonly -trimpath -buildvcs=false -ldflags '-d -w' -o /out/gosu . \
    && /out/gosu --version | grep -F '1.19 (go1.26.11 on linux/'

FROM alpine:3.24.4@sha256:3f4d6b32e26703c6082839234f43769d5046b3ac7c910033911d1e71d8cd630a AS packages
ADD --checksum=sha256:7b05bc778b8b25cd880835b40114182bd4d1581717504d0129c810c0a14291cb https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/zlib-1.4-r0.apk /packages/zlib.apk
ADD --checksum=sha256:40e6cc7d09ce1e69421c2b37e1da4e9afef486843f21c3a79339cd6d93c1c617 https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/libxslt-1.1.43-r4.apk /packages/libxslt.apk
ADD --checksum=sha256:fad5b46a953e6a37a1bb61a84538fa08ecb6a07816f439eb06f2735aebfcbfbf https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/krb5-libs-1.22.3-r0.apk /packages/krb5-libs.apk
ADD --checksum=sha256:4d83ddbbfb98473a7a203abcef0388a1ded210d9e08d9605cc3efb1f5904c817 https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/libcrypto3-3.5.10-r0.apk /packages/libcrypto3.apk
ADD --checksum=sha256:f854b75592662f5cf4057386deda2af70b88cf24c688ab516c45bb08039534a4 https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/libssl3-3.5.10-r0.apk /packages/libssl3.apk
ADD --checksum=sha256:b7d56295eab909875e724992b53ccc242fa792b40d682f303595f958a97b0224 https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/libxml2-2.13.9-r5.apk /packages/libxml2.apk
ADD --checksum=sha256:5aa726009dd00e4b0f07cc78b8ed7310c02dd628e2cc093cd8d2af577538b88b https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/busybox-1.37.0-r32.apk /packages/busybox.apk
ADD --checksum=sha256:d07c503fd58968b3246c37a03084f053e58aaa81e7317a89983e603e93c30b8b https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/busybox-binsh-1.37.0-r32.apk /packages/busybox-binsh.apk
ADD --checksum=sha256:4e3079af6bfb7ff406283fca446100744543defdbae4baa61b1787028e4d7739 https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/ssl_client-1.37.0-r32.apk /packages/ssl_client.apk

FROM postgres:18.7-alpine3.24@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71 AS prepared
COPY --from=gosu-builder --chmod=755 /out/gosu /usr/bin/gosu
RUN --mount=type=bind,from=packages,source=/packages,target=/packages \
    apk --no-network add /packages/*.apk \
    && test "$(apk list --installed zlib | cut -d' ' -f1)" = "zlib-1.4-r0" \
    && test "$(apk list --installed libxslt | cut -d' ' -f1)" = "libxslt-1.1.43-r4" \
    && test "$(apk list --installed krb5-libs | cut -d' ' -f1)" = "krb5-libs-1.22.3-r0" \
    && test "$(apk list --installed libcrypto3 | cut -d' ' -f1)" = "libcrypto3-3.5.10-r0" \
    && test "$(apk list --installed libssl3 | cut -d' ' -f1)" = "libssl3-3.5.10-r0" \
    && test "$(apk list --installed libxml2 | cut -d' ' -f1)" = "libxml2-2.13.9-r5" \
    && test "$(apk list --installed busybox | cut -d' ' -f1)" = "busybox-1.37.0-r32" \
    && test "$(apk list --installed busybox-binsh | cut -d' ' -f1)" = "busybox-binsh-1.37.0-r32" \
    && test "$(apk list --installed ssl_client | cut -d' ' -f1)" = "ssl_client-1.37.0-r32" \
    && rm /usr/local/bin/gosu && ln -s /usr/bin/gosu /usr/local/bin/gosu \
    && gosu --version | grep -F '1.19 (go1.26.11 on linux/' \
    && gosu postgres sh -ec 'test "$(id -un)" = postgres' \
    && test "$(postgres --version)" = "postgres (PostgreSQL) 18.7"
COPY --chmod=755 infra/postgres/entrypoint.sh /usr/local/bin/custombuild-postgres-entrypoint
COPY --chmod=755 infra/postgres/record-layout.sh /docker-entrypoint-initdb.d/99-record-layout.sh
# Copy the resolved filesystem so the superseded gosu executable is absent
# from the distributed layers as well as the running server.
FROM scratch
COPY --from=prepared / /
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin LANG=en_US.utf8 \
    PG_MAJOR=18 PG_VERSION=18.7 PGDATA=/var/lib/postgresql/18/docker
VOLUME /var/lib/postgresql
EXPOSE 5432
STOPSIGNAL SIGINT
ARG APP_VERSION=0.1.0-local
ARG VCS_REF=uncommitted
ARG BUILD_DATE=unknown
ARG SOURCE_URL=unknown
ARG SOURCE_MANIFEST_SHA256=unknown
ARG DEPENDENCY_LOCK_SHA256=unknown
ENV APP_VERSION=${APP_VERSION} VCS_REF=${VCS_REF} BUILD_DATE=${BUILD_DATE} SOURCE_URL=${SOURCE_URL} \
    SOURCE_MANIFEST_SHA256=${SOURCE_MANIFEST_SHA256} DEPENDENCY_LOCK_SHA256=${DEPENDENCY_LOCK_SHA256}
LABEL org.opencontainers.image.version=${APP_VERSION} org.opencontainers.image.revision=${VCS_REF} \
      org.opencontainers.image.created=${BUILD_DATE} org.opencontainers.image.source=${SOURCE_URL} \
      io.custombuild.source-manifest.sha256=${SOURCE_MANIFEST_SHA256} \
      io.custombuild.dependency-lock.sha256=${DEPENDENCY_LOCK_SHA256}
ENTRYPOINT ["custombuild-postgres-entrypoint"]
CMD ["postgres"]
