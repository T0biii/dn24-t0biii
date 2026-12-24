FROM alpine:3.23
RUN apk add --no-cache unbound dnssec-root
CMD ["unbound", "-d", "-p", "-c", "/etc/unbound/unbound.conf"]
