FROM postgres:17-bookworm@sha256:1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7
RUN --mount=type=bind,from=security_updates,target=/patches sh /patches/apply-bookworm.sh && \
    rm -f /usr/local/bin/gosu
USER postgres
