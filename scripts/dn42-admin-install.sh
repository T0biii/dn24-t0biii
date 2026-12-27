#!/usr/bin/env bash
# Installiert die Verwaltungsoberfläche (docs/verwaltung.md). Als root im Repo, in dieser Reihenfolge:
#   Router 1:  scripts/dn42-admin-install.sh muc <Adresse, unter der Peers den Router erreichen>
#   Wien:      scripts/dn42-admin-install.sh vie <Adresse, wie oben> "<angezeigter SSH-Schlüssel>"
#   Router 1:  scripts/dn42-admin-install.sh link
# Kann gefahrlos wiederholt werden, auch zum Aktualisieren.
set -euo pipefail
cd "$(dirname "$0")/.."
[ "$(id -u)" = 0 ] || { echo "Bitte als root ausführen." >&2; exit 1; }
backup=/root/dn42-admin-backup-$(date +%Y%m%d-%H%M%S)

# Übernimmt eine Datei aus dem Repo nur, wenn dabei auf dem Server nichts verloren geht
extend() { # <Repo> <Server> <Kennzeichen, dass es schon drin ist>
  if grep -q "$3" "$2"; then echo "$2: schon erweitert"; return 1; fi
  if diff "$2" "$1" | grep '^<'; then
    echo "$2 weicht vom Repo ab (Zeilen oben). Bitte zuerst angleichen, nichts geändert." >&2; exit 1
  fi
  mkdir -p -m 700 "$backup"; cp -a "$2" "$backup/"
  cat "$1" > "$2"; echo "$2: erweitert, Sicherung in $backup"
}

agent() { # <agent.json> <Adresse>
  [[ $2 =~ ^[A-Za-z0-9.:-]+$ ]] || { echo "Ungültige Adresse" >&2; exit 1; }
  getent passwd dn42admin >/dev/null || useradd --system --home-dir /var/lib/dn42admin --create-home --shell /bin/sh dn42admin
  install -d -m 755 /opt/dn42-admin /etc/dn42-admin
  install -m 755 configs/dn42-admin/agent.py /opt/dn42-admin/
  sed "s/<SERVER>/$2/" "$1" > /etc/dn42-admin/agent.json
}

case ${1:-} in
muc)
  nft -c -f configs/nftables/dn42.nft
  agent configs/dn42-admin/agent.json "${2:?Adresse fehlt}"
  # Firewall zuerst, damit die neue Adresse nie offen ist
  ! extend configs/nftables/dn42.nft /etc/nftables-dn42.nft 'tcp dport { 80, 443 }' || nft -f /etc/nftables-dn42.nft
  ! extend configs/systemd-network/dn42svc.network /etc/systemd/network/dn42svc.network '172.22.124.25/32' || networkctl reload
  ! extend configs/docker-resolver/unbound.conf /opt/docker-resolver/unbound.conf 'admin.t0biii.dn42' || docker restart dn42resolver
  install -m 755 configs/dn42-admin/web.py /opt/dn42-admin/
  install -d /opt/dn42-admin/site && install -m 644 configs/dn42-admin/site/* /opt/dn42-admin/site/
  install -m 644 configs/docker-status/dn42-root-ca.crt /opt/dn42-admin/site/
  install -m 644 configs/dn42-admin/web.json /etc/dn42-admin/
  install -d -m 750 -g dn42admin /etc/dn42-admin/oauth  # Zugangsdaten der Anbieter, nie im Repo
  install -m 755 configs/dn42-admin/*.sh /opt/dn42-admin/
  install -m 644 configs/dn42-admin/resolv.conf /opt/dn42-admin/
  command -v lego >/dev/null || apt-get install -y --no-install-recommends lego
  if [ ! -e /etc/dn42-admin/password ]; then
    (umask 077; head -c 24 /dev/urandom | base64 | tr -d '/+=' > /root/dn42-admin-password)
    python3 -I -c 'import importlib.util as u, sys
s = u.spec_from_file_location("web", "/opt/dn42-admin/web.py"); m = u.module_from_spec(s); s.loader.exec_module(m)
print(m.make_hash(sys.stdin.read().strip()))' < /root/dn42-admin-password | install -m 640 -g dn42admin /dev/stdin /etc/dn42-admin/password
  fi
  if [ ! -e /etc/dn42-admin/id_ed25519 ]; then
    ssh-keygen -q -t ed25519 -N '' -C dn42-admin@router-muc-1 -f /etc/dn42-admin/id_ed25519
    chown dn42admin: /etc/dn42-admin/id_ed25519
  fi
  install -m 644 configs/systemd/dn42-admin.service configs/systemd/dn42-admin-agent.socket \
    configs/systemd/dn42-admin-agent@.service configs/systemd/dn42-admin-cert.* /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable --now dn42-admin-agent.socket dn42-admin.service dn42-admin-cert.timer
  systemctl restart dn42-admin.service
  echo; echo "Startpasswort: /root/dn42-admin-password"
  echo "SSH-Schlüssel für Wien (öffentlicher Teil):"; cat /etc/dn42-admin/id_ed25519.pub
  ;;
vie)
  [[ ${3:-} =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ [A-Za-z0-9@._-]+)?$ ]] || { echo "SSH-Schlüssel fehlt oder ist ungültig" >&2; exit 1; }
  nft -c -f configs/t0biii-dn42-02/nftables/dn42.nft
  agent configs/t0biii-dn42-02/dn42-admin/agent.json "${2:?Adresse fehlt}"
  echo 'dn42admin ALL=(root) NOPASSWD: /opt/dn42-admin/agent.py ""' > /etc/sudoers.d/.dn42-admin
  chmod 440 /etc/sudoers.d/.dn42-admin
  visudo -cqf /etc/sudoers.d/.dn42-admin && mv /etc/sudoers.d/.dn42-admin /etc/sudoers.d/dn42-admin
  # root gehören die Dateien, damit der Benutzer sich nicht selbst mehr erlauben kann
  install -d -m 755 -o root -g root /var/lib/dn42admin /var/lib/dn42admin/.ssh
  echo "restrict,from=\"172.22.124.17\",command=\"sudo -n /opt/dn42-admin/agent.py\" $3" \
    | install -m 644 /dev/stdin /var/lib/dn42admin/.ssh/authorized_keys
  ! extend configs/t0biii-dn42-02/nftables/dn42.nft /etc/nftables-dn42.nft 'tcp dport 22 accept' || nft -f /etc/nftables-dn42.nft
  echo "Fertig. Jetzt auf Router 1: scripts/dn42-admin-install.sh link"
  ;;
link)
  # Der Weg dorthin ist der WireGuard-Tunnel, deshalb darf der Schlüssel von dort kommen
  ip route get 172.22.124.30 | grep -q 'dev dn42-02' || { echo "Tunnel nach Wien ist aus" >&2; exit 1; }
  keys=$(ssh-keyscan -t ed25519 172.22.124.30 2>/dev/null)
  [ -n "$keys" ] || { echo "Wien antwortet nicht auf Port 22" >&2; exit 1; }
  echo "$keys" > /etc/dn42-admin/known_hosts
  echo '{"action": "status"}' | runuser -u dn42admin -- ssh -T -F /dev/null -i /etc/dn42-admin/id_ed25519 \
    -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/etc/dn42-admin/known_hosts \
    dn42admin@172.22.124.30 | grep -q '"ok": true' && echo "Verbindung nach Wien steht."
  # Braucht beide Nameserver, deshalb erst hier
  systemctl start dn42-admin-cert.service && echo "Zertifikat ist da." \
    || echo "Noch kein Zertifikat, dn42-admin-cert.timer versucht es alle 15 Minuten weiter."
  ;;
*) sed -n '2,6s/^# \?//p' "$0"; exit 1 ;;
esac
