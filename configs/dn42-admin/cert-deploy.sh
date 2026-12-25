#!/bin/sh
# Übergibt das Zertifikat an die Weboberfläche, gestartet von dn42-admin-cert.service.
# Ein erneuertes Zertifikat liest web.py von selbst, neu starten muss es nur beim ersten Mal.
set -eu
src=/var/lib/dn42-admin-cert/certificates/dn42-admin.t0biii.dev
dst=/etc/dn42-admin/tls.pem
umask 077
cat "$src.key" "$src.crt" > "$dst.new"
if [ -e "$dst" ] && cmp -s "$dst" "$dst.new"; then rm "$dst.new"; exit 0; fi
[ -e "$dst" ] && first= || first=1
chown root:dn42admin "$dst.new"; chmod 640 "$dst.new"
mv "$dst.new" "$dst"
[ -z "$first" ] || systemctl restart dn42-admin.service
