FROM alpine:3.20

ARG SYNC_UID=1000
ARG SYNC_GID=1000

RUN apk add --no-cache openssh rsync curl jq tzdata netcat-openbsd \
    && addgroup -g "${SYNC_GID}" sync \
    && adduser -D -u "${SYNC_UID}" -G sync -h /home/sync -s /bin/sh sync \
    && mkdir -p /home/sync/.ssh /music /host_keys /config \
    && chown -R sync:sync /home/sync \
    && chown sync:sync /music \
    && chmod 700 /home/sync/.ssh

COPY sshd_config /etc/ssh/sshd_config
COPY music-sync-shell /usr/local/bin/music-sync-shell
COPY scan.sh /usr/local/bin/scan.sh
COPY delete-album.sh /usr/local/bin/delete-album.sh
COPY lock.sh /usr/local/bin/music-sync-lock
COPY unlock.sh /usr/local/bin/music-sync-unlock
COPY entrypoint.sh /entrypoint.sh

RUN chmod 755 /usr/local/bin/music-sync-shell /usr/local/bin/scan.sh \
    /usr/local/bin/delete-album.sh /usr/local/bin/music-sync-lock \
    /usr/local/bin/music-sync-unlock /entrypoint.sh

EXPOSE 22
ENTRYPOINT ["/entrypoint.sh"]
