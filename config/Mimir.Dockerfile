FROM grafana/mimir:2.17.0 AS upstream

FROM alpine:3.22
RUN addgroup -g 10001 mimir && adduser -D -H -u 10001 -G mimir mimir
COPY --from=upstream /bin/mimir /bin/mimir
WORKDIR /data
ENTRYPOINT ["/bin/sh", "-ec", "chown mimir:mimir /data; exec su -s /bin/sh -c 'exec /bin/mimir -config.file=/etc/mimir.yaml' mimir"]
