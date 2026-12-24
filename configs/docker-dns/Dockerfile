FROM alpine:3.23
RUN apk add --no-cache nsd
USER nsd
CMD ["nsd", "-d", "-c", "/etc/nsd/nsd.conf"]
