#!/bin/sh
# Holt oder erneuert das Zertifikat bei der dn42-CA, gestartet von dn42-admin-cert.service.
# Die CA prüft einen TXT-Eintrag, den web.py über den Agenten in die eigene Zone schreibt.
set -eu
name=admin.t0biii.dn42 dir=${STATE_DIRECTORY:-/var/lib/dn42-admin-tls}
export LEGO_CA_CERTIFICATES=/opt/dn42-admin/site/dn42-root-ca.crt EXEC_PATH=/opt/dn42-admin/acme-hook.sh
lego() {
  /usr/bin/lego --accept-tos --server "${ACME_SERVER:-https://acme.burble.dn42/v1/dn42/acme/directory}" \
    --path "$dir" --email noemail@example.com --key-type ec256 --domains "$name" \
    --dns exec --dns.disable-cp --dns.resolvers 172.20.0.53:53 "$@"
}
crt=$dir/certificates/$name.crt
if [ ! -e "$crt" ]; then lego run
elif ! openssl x509 -in "$crt" -noout -checkend 1209600 >/dev/null; then lego renew --days 14 --no-random-sleep
fi
