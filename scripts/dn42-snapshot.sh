#!/usr/bin/env bash
# Liest den Zustand des dn42-Routers aus und gibt ihn geschwärzt auf stdout aus.
# Ändert nichts am System. Als root ausführen:
#   bash scripts/dn42-snapshot.sh > /pfad/ausserhalb/des/repos/snapshot.txt
# Ausgabe vor dem Weitergeben trotzdem kurz durchsehen.
set -uo pipefail
export PATH=/usr/local/sbin:/usr/sbin:/sbin:/usr/local/bin:/usr/bin:/bin LC_ALL=C
WG_DIR=${WG_DIR:-/etc/wireguard}
BIRD_DIR=${BIRD_DIR:-/etc/bird}

# WireGuard: nur bekannte, unkritische Schlüsselwörter im Klartext. Alles andere wird geschwärzt.
wg_conf() {
  awk '
    /^[[:space:]]*(#|;|$)/ { next }
    /^[[:space:]]*\[/ { sub(/[#;].*/, ""); print; next }
    {
      key = $0; sub(/[[:space:]]*=.*/, "", key); gsub(/[[:space:]]/, "", key)
      if (tolower(key) ~ /^(address|listenport|allowedips|endpoint|table|mtu|persistentkeepalive|dns|fwmark|saveconfig)$/) {
        sub(/[#;].*/, ""); print
      } else if (tolower(key) ~ /^(preup|postup|predown|postdown)$/ && $0 ~ /=[[:space:]]*(\/usr)?(\/s?bin\/)?(ip|sysctl) [-A-Za-z0-9_.:%\/= ]+$/) {
        print
      } else print key " = <geschwaerzt>"
    }' "$1"
}

# BIRD: Kommentare und Passwörter entfernen, auch wenn der Wert in der nächsten Zeile steht.
bird_conf() {
  perl -0777 -pe '
    s{("(?:[^"\n])*")|/\*.*?\*/|#[^\n]*}{defined $1 ? $1 : ""}gse;
    s{\b(password|secret|key)\b(\s+)("[^"]*"|[^\s;]+)}{$1$2"<geschwaerzt>"}gi;
    s{\n\s*\n+}{\n}g' "$1"
}

# Letzte Stufe für die gesamte Ausgabe.
mask() {
  sed -E \
    -e 's#[A-Za-z0-9+/]{43}=#<geschwaerzt-key>#g' \
    -e 's#://[^/@ ]+@#://<geschwaerzt>@#g' \
    -e 's/((password|passwd|secret|token|private.?key|preshared.?key)["'"'"']?[[:space:]]*[:=][[:space:]]*).+/\1<geschwaerzt>/I'
}

head_() { printf '\n===== %s =====\n' "$1"; }
run() { head_ "$*"; "$@" 2>&1 || true; }

main() {
  run ip -br address
  run ip -6 route show
  run ip route show
  run wg show all endpoints
  run wg show all latest-handshakes
  run wg show all allowed-ips
  run systemctl list-units --all --no-pager 'wg-quick@*'
  run systemctl list-unit-files --no-pager 'wg-quick*'

  head_ "Dateien in $WG_DIR"; ls -l "$WG_DIR"
  for f in "$WG_DIR"/*.conf; do [ -f "$f" ] && { head_ "$f"; wg_conf "$f"; }; done

  head_ "Dateien in $BIRD_DIR"; ls -lR "$BIRD_DIR"
  while IFS= read -r f; do
    head_ "$f"
    if [ "$(stat -c %s "$f")" -gt 65536 ]; then echo "(zu gross, vermutlich ROA-Tabelle, ausgelassen)"; else bird_conf "$f"; fi
  done < <(find "$BIRD_DIR" -type f -name '*.conf' | sort)

  run birdc show status
  run birdc show protocols
  run birdc show route count
  run nft list ruleset
  run iptables -S
  run iptables -t nat -S
  run ip6tables -S
  run docker ps -a --format '{{.Names}} | {{.Image}} | {{.Status}} | {{.Ports}}'
  run journalctl -u bird -n 60 --no-pager
  run journalctl -u 'wg-quick@*' -n 60 --no-pager
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  [ "$(id -u)" = 0 ] || echo "Hinweis: ohne root fehlen WireGuard-, BIRD- und Firewall-Daten." >&2
  main 2>&1 | mask
fi
