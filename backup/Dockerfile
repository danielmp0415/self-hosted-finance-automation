# Contenedor de backup: pg_dump 16 (igual que el servidor) + restic + rclone.
# Multiarquitectura: arm64 y amd64.
FROM postgres:16-alpine

RUN apk add --no-cache bash coreutils curl jq restic rclone tzdata ca-certificates util-linux \
 && restic version && rclone version | head -n 1

COPY backup.sh /usr/local/bin/backup.sh
# Quita CR (\r) por si el archivo pasó por un editor de Windows
RUN sed -i 's/\r$//' /usr/local/bin/backup.sh && chmod 755 /usr/local/bin/backup.sh

ENTRYPOINT ["/usr/local/bin/backup.sh"]
CMD ["daemon"]
