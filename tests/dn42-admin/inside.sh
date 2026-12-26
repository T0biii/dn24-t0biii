# Läuft nur im Namespace, siehe run.sh
set -euo pipefail
export PATH=/usr/sbin:/sbin:/usr/bin:/bin
W=$(mktemp -d); mount -t tmpfs none "$W"
for d in /etc/bird /etc/wireguard /run; do mount -t tmpfs none $d; done
mount -t proc none /proc
mount -t sysfs none /sys  # sonst zeigt /sys/class/net die Interfaces des Routers
mkdir -p /run/bird /run/netns "$W"/{bin,zones,state,vie/bird,peer}
export W

cat > "$W/bin/systemctl" <<'S'
#!/bin/bash
# Nur was der Agent braucht, Zustand "enabled" als Datei
now=; [ "${2:-}" = --now ] && now=1 && set -- "$1" "$3"
n=${2#wg-quick@}; up() { [ -e /sys/class/net/$n ]; }
case $1 in
  is-enabled) [ -e $W/state/en-$n ] && echo enabled || { echo disabled; exit 1; } ;;
  enable) touch $W/state/en-$n; [ -z "$now" ] || up || wg-quick up $n ;;
  disable) rm -f $W/state/en-$n; [ -z "$now" ] || ! up || wg-quick down $n ;;
  start) up || wg-quick up $n ;;
  stop) ! up || wg-quick down $n ;;
  restart) ! up || wg-quick down $n; wg-quick up $n ;;
esac
S
printf '#!/bin/bash\n[ "$1" != -i ] || shift\nexec %q "$@"\n' "$NSD_CHECKZONE" > "$W/bin/checkzone"
printf '#!/bin/bash\necho reload >> %s/reloads\n' "$W" > "$W/bin/zonereload"
chmod +x "$W"/bin/*
export PATH=$W/bin:$PATH
ip link set lo up

cp -r "$REPO"/configs/bird/* /etc/bird/
cp "$REPO/configs/nftables/dn42.nft" "$W/dn42.nft"
cp "$REPO/configs/docker-status/peers.json" "$W/peers.json"
cp "$REPO"/configs/docker-dns/zones/* "$W/zones/"
cp "$REPO/configs/docker-resolver/unbound.conf" "$W/unbound.conf"
# Ein Peer im alten Format (Schlüssel in der Config), nicht verbunden
cat > /etc/wireguard/sidereal.conf <<C
[Interface]
PrivateKey = $(wg genkey)
ListenPort = 42198
Table = off
MTU = 1420
PostUp = ip address add dev %i fe80::e0ef:e7e3/128 peer fe80::2016
# von Hand ergänzt

[Peer]
PublicKey = $(wg genkey | wg pubkey)
Endpoint = 192.0.2.1:52449
AllowedIPs = 172.20.0.0/14, fd00::/8, fe80::/64
C
chmod 600 /etc/wireguard/*.conf
systemctl enable --now wg-quick@sidereal 2>/dev/null

# Gegenstelle: eigenes Netz, WireGuard und BIRD
ip netns add peer
ip link add v0 type veth peer name v1 netns peer
ip addr add 10.99.0.1/24 dev v0; ip link set v0 up
ip -n peer addr add 10.99.0.2/24 dev v1; ip -n peer link set v1 up; ip -n peer link set lo up

python3 - "$REPO" "$W" <<'P'
import json, sys
repo, w = sys.argv[1:]
c = json.load(open(repo + "/configs/dn42-admin/agent.json"))
c.update(endpoint_host="router.example", nft_file=w + "/dn42.nft", status_file=w + "/peers.json",
         state_dir=w + "/admin", backup_dir=w + "/backup")
for z in c["dns"]["zones"]:
    z["file"] = z["file"].replace("/opt/docker-dns/zones", w + "/zones")
c["dns"].update(checkzone=["checkzone"], reload=["zonereload"], local_file=w + "/unbound.conf",
                local_check=["grep", "-q", "^server:"], local_reload=["zonereload"])
json.dump(c, open(w + "/agent.json", "w"))
P
nft -f "$W/dn42.nft"
bird -c /etc/bird/bird.conf 2>/dev/null
sleep 1
python3 "$REPO/tests/dn42-admin/test_agent.py" || { [ -z "${DEBUG:-}" ] || eval "$DEBUG"; exit 1; }
[ -z "$KEEP" ] || eval "$KEEP"
