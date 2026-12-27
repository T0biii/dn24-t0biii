# Router Wien (`t0biii-dn42-02`)

Zweiter dn42-Router, eingerichtet am 24.12.2026. Er nutzt ASN und Netze von
[Router 1](setup.md) mit und ist per WireGuard und iBGP mit ihm verbunden.

| | |
|---|---|
| Betriebssystem | Debian 13, virtuelle Maschine unter Incus, 2 Kerne, 4 GB RAM |
| Adressen | `172.22.124.30`, `fd5d:e0ef:e7e3::30` (Router), `fd5d:e0ef:e7e3::54` (DNS), Interface `dn42svc` |
| Region-Community | `(64511, 1040)`, Österreich |
| Pakete | `bird2`, `wireguard-tools`, `nftables`, `stayrtr`, `nsd`, `prometheus-node-exporter`, `chrony`, `openssh-server` |

Anders als auf Router 1 kommen alle Router-Dienste aus Debian statt aus Containern. So
erfasst `unattended-upgrades` auch StayRTR und NSD.

Docker ist nur für den Peerfinder installiert und darf die Firewall nicht ändern:
`/etc/docker/daemon.json` schaltet Bridge, iptables und Forwarding ab. Container laufen
deshalb nur mit `network_mode: host`, und ihre Ports sperren nur die Regeln unter [Absicherung](#absicherung).

## Tunnel zwischen den Routern

| | Router 1 | Wien |
|---|---|---|
| Interface | `dn42-02` | `dn42-01` |
| Port | 42202 | 42202 |
| Link-Local | `fe80::2449:1` | `fe80::2449:2` |
| BIRD | [ibgp.conf](../configs/bird/ibgp.conf) | [ibgp.conf](../configs/t0biii-dn42-02/bird/ibgp.conf) |

Router 1 baut den Tunnel auf (`PersistentKeepalive = 25`), Wien hat keinen `Endpoint`.

- Beide tauschen alle dn42-Routen aus. ROA prüft der Router, der die Route vom Peer bekommt.
- Router 1 schickt Wien das eigene `/28` und `/48`. Pakete für Dienste auf Router 1
  laufen so durch den Tunnel.
- Wien schickt Router 1 nur seine eigenen Adressen als `/32` und `/128`. Peers sehen sie nicht.
- Fällt iBGP aus, kündigt Wien das eigene Netz weiter an (statische Route mit `preference 50`).
  Dienste auf Router 1 sind über Wien dann nicht erreichbar.

Neue Adressen in Wien müssen in `dn42svc.network` und in `bird.conf` unter
`own_hosts4` oder `own_hosts6` stehen.

## Dateien

Alle unter [configs/t0biii-dn42-02](../configs/t0biii-dn42-02):

| Repo | Server |
|---|---|
| `bird/` | `/etc/bird/`, Peers in `/etc/bird/peers/` |
| `wireguard/` | `/etc/wireguard/`, Schlüssel daneben in `<name>.key` |
| `nftables/dn42.nft`, `nftables/wan.nft` | `/etc/nftables-dn42.nft`, `/etc/nftables-wan.nft` |
| `systemd/` | `/etc/systemd/system/` |
| `systemd-network/` | `/etc/systemd/network/` |
| `sysctl.d/` | `/etc/sysctl.d/` |
| `default/stayrtr` | `/etc/default/stayrtr` |
| `nsd/dn42.conf` | `/etc/nsd/nsd.conf.d/dn42.conf` |
| `default/prometheus-node-exporter` | `/etc/default/prometheus-node-exporter` |
| `metrics/peers.json`, dazu [collect.py](../configs/docker-status/collect.py) und [metrics.py](../configs/docker-grafana/metrics.py) von Router 1 | `/opt/dn42-metrics/` |
| `ssh/` | `/etc/ssh/sshd_config.d/` |
| `resolved.conf.d/` | `/etc/systemd/resolved.conf.d/` |

## Absicherung

| Bereich | Einstellung |
|---|---|
| Internet-Anschluss | `wan.nft` lässt nur SSH, Peerfinder (TCP 9000), WireGuard (UDP 42200 bis 42299), ICMP und DHCP zu |
| dn42 | `dn42.nft`, wird auch von der [Verwaltung](verwaltung.md) geändert |
| SSH | nur mit Schlüssel, kein X11, 30 Sekunden Zeit zum Anmelden |
| Kernel | `95-haertung.conf`: keine ICMP Redirects, Speicheradressen verborgen. Forwarding und `rp_filter` bleiben in `90-dn42.conf` |
| Updates | `unattended-upgrades` täglich, startet den Server nicht neu |

`dn42-firewall.service` lädt beide Firewall-Dateien. Ein neuer Dienst fürs Internet braucht seinen
Port in `/etc/nftables-wan.nft`, danach `nft -f /etc/nftables-wan.nft`. Neue Peers im
Portbereich oben brauchen dort nichts.

Prüfen:

```sh
nft list table inet wan                 # Zähler je Regel
systemctl list-timers 'apt*'            # beide brauchen einen nächsten Termin
```

## Peers in Wien

| Interface | Betreiber / Standort | ASN | Port hier | Status |
|---|---|---|---|---|
| `iedon-nue` | [iEdon](https://iedon.net), Nürnberg (nur IPv6) | 4242422189 | 42203 | aktiv |
| `routedbits-mil` | [RoutedBits](https://dn42.routedbits.com), Mailand | 4242420207 | 42204 | aktiv |

42205 ist für `tech9` reserviert. Verlangt ein Peer einen Preshared Key, liegt er in
`/etc/wireguard/<name>.psk`, siehe
[routedbits-mil.conf](../configs/t0biii-dn42-02/wireguard/routedbits-mil.conf).

## Neuer Peer in Wien

Wie in [betrieb.md](betrieb.md#neuer-peer), mit diesen Unterschieden:

- Ports ab 42206.
- Schlüssel in `/etc/wireguard/<name>.key`, die Config liest ihn per `PostUp`. Muster:
  [iedon-nue.conf](../configs/t0biii-dn42-02/wireguard/iedon-nue.conf).
- In `/etc/nftables-dn42.nft` den Namen in den Sets `peers` und `tunnels` eintragen.
- Den Peer in `/opt/dn42-metrics/peers.json` eintragen, dann zeigen ihn [Grafana](grafana.md)
  und die [Statusseite](statusseite.md#router-wien) mit Namen, ASN und Standort.

## DNS

NSD antwortet als `ns2.t0biii.dn42` auf `fd5d:e0ef:e7e3::54` und `172.22.124.30`
(gleiche IPv4 wie der Router) und holt die Zonen per AXFR von `ns1` auf Router 1.
Änderungen also nur [dort](dns.md#namen-ändern) machen. `ns1` gibt die Zonen nur an
`fd5d:e0ef:e7e3::54` heraus (`provide-xfr`).

NSD schreibt die Zonen nach spätestens einer Minute nach `/var/lib/nsd` (`zonefiles-write`).
So antwortet `ns2` nach einem Neustart auch, wenn Router 1 nicht erreichbar ist.

`ns1` meldet Änderungen nicht (kein NOTIFY). Wien fragt deshalb stündlich nach
(`max-refresh-time`). Sofort holen und prüfen:

```sh
sudo nsd-control force_transfer
sudo nsd-control zonestatus
dig @fd5d:e0ef:e7e3::54 t0biii.dn42 SOA
```

## Looking Glass

`lg.py` beantwortet Route, Ping und Traceroute für die [Statusseite](statusseite.md#looking-glass).
Es lauscht auf `172.22.124.30:9101`. Verbinden darf nur Router 1 (`172.22.124.17`), das
prüfen die Firewall und `dn42-lg.socket` unabhängig voneinander. Die Eingaben prüft `lg.py`
hier selbst noch einmal, höchstens 3 Abfragen laufen gleichzeitig.

1. In `/etc/nftables-dn42.nft` bei der Regel für `9100` auf `tcp dport { 9100, 9101 } accept`
   ändern, dann `systemctl restart dn42-firewall`.
2. Als root im Repo:

   ```sh
   W=configs/t0biii-dn42-02
   apt install --no-install-recommends traceroute iputils-ping
   install -D -m 644 configs/docker-status/lg.py /opt/dn42-lg/lg.py
   cp $W/systemd/dn42-lg.* /etc/systemd/system/
   systemctl daemon-reload
   systemctl enable --now dn42-lg.socket
   ```

3. Auf Router 1 prüfen:
   `curl -s "http://172.22.124.30:9101/?type=route&target=172.20.0.53"`. In Wien selbst
   bleibt derselbe Aufruf ohne Antwort.

Abschalten: `systemctl disable --now dn42-lg.socket dn42-lg.service`.

## Messwerte für Grafana

Router 1 fragt alle 30 Sekunden `172.22.124.30:9100` durch den Tunnel ab, mit der Adresse
`172.22.124.17`. Nur das lässt die Firewall zu, für Peers und Internet ist der Port zu.
Gesammelt wird wie auf Router 1, siehe [grafana.md](grafana.md#aufbau).

Installieren, als root im Repo. Config und Firewall kommen vor dem Paket, damit der
Exporter nie auf allen Adressen lauscht:

```sh
W=configs/t0biii-dn42-02
cp $W/nftables/dn42.nft /etc/nftables-dn42.nft && systemctl restart dn42-firewall
cp $W/default/prometheus-node-exporter /etc/default/
cp -r $W/systemd/prometheus-node-exporter.service.d /etc/systemd/system/
apt install --no-install-recommends -o Dpkg::Options::=--force-confold prometheus-node-exporter

install -d /opt/dn42-metrics
cp configs/docker-status/collect.py configs/docker-grafana/metrics.py $W/metrics/peers.json /opt/dn42-metrics/
cp $W/systemd/dn42-status.* $W/systemd/dn42-metrics.* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now dn42-status.timer dn42-metrics.timer
systemctl start dn42-status dn42-metrics
```

Prüfen: `head /var/lib/dn42-metrics/dn42.prom` und
`curl -s http://172.22.124.30:9100/metrics | grep dn42_dns_up`.
