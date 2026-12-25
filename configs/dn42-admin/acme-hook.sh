#!/bin/sh
# lego: present|cleanup <Name> <Wert>
exec /usr/bin/python3 -I /opt/dn42-admin/web.py --acme "$@"
