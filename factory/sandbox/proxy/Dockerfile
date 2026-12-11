# factory-egress-proxy: allowlisting forward proxy for factory sandboxes.
# Config (squid.conf) and the allowlist are bind-mounted read-only from this
# directory at runtime, so the allowlist can change without a rebuild.
FROM alpine:3.22.8@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f

RUN apk add --no-cache squid=6.12-r0 \
    && rm -f /etc/squid/squid.conf

LABEL factory.component="egress-proxy"

USER squid
EXPOSE 3128
ENTRYPOINT ["squid", "-N", "-f", "/etc/squid/factory/squid.conf"]
