# Aufbau

Stand: 23.12.2026.

## System

| | |
|---|---|
| Host | `t0biii-dn42-01`, virtuelle Maschine unter Incus |
| Betriebssystem | Debian 13 (trixie), Kernel 6.12 |
| Routing | BIRD 2.17.6 (`bird2` aus Debian), systemd-Dienst `bird` |
| Tunnel | WireGuard (`wireguard-tools`), Configs in `/etc/wireguard` |
| ROA / RPKI | StayRTR als Docker-Container, Compose-Datei in `/opt/docker-rpki` |
| Netzwerk | systemd-networkd, Uplink `enp5s0` per DHCP und Router Advertisement |
| Zeit | chrony |
| Updates | unattended-upgrades |
| Firewall | nftables-Tabelle `inet dn42`, Dienst `dn42-firewall` |
| Eigene Zonen | NSD als Docker-Container, siehe [dns.md](dns.md) |
| Resolver für eigene Geräte | Unbound als Docker-Container, siehe [geraete.md](geraete.md#resolver) |
| DNS | systemd-resolved mit den Resolvern aus DHCP, keine `.dn42`-Auflösung |

## Zusammenspiel

```
dn42-Peers -- WireGuard-Tunnel -- BIRD -- Kernel-Routing
                                   |
                              RTR (TCP 8282)
                                   |
                       StayRTR (Docker) -- dn42_roa_46.json (burble.com)
```

BIRD hält eine RTR-Verbindung zu StayRTR und bezieht darüber die ROA-Daten.
StayRTR lädt sie von `https://dn42.burble.com/roa/dn42_roa_46.json`.
`-checktime=false` steht so in der Compose-Datei.

## Kernel-Einstellungen

Forwarding ist für IPv4 und IPv6 an, `rp_filter` ist aus. Das entspricht den
[Empfehlungen im dn42-Wiki](https://wiki.dn42.dev/howto/networksettings).
Die Werte stehen auf dem Server in `/etc/sysctl.d/90-dn42.conf`, im Repo in
[configs/sysctl.d/90-dn42.conf](../configs/sysctl.d/90-dn42.conf).

## Adressen

| | |
|---|---|
| ASN | AS4242422449 |
| IPv4-Netz | `172.22.124.16/28`, Router `172.22.124.17` |
| IPv6-Netz | `fd5d:e0ef:e7e3::/48`, Router `fd5d:e0ef:e7e3::1` |
| Dienste | `172.22.124.24` und `fd5d:e0ef:e7e3::53` (DNS), `172.22.124.19` und `fd5d:e0ef:e7e3::80` (Statusseite), `172.22.124.21` und `fd5d:e0ef:e7e3::21` (Resolver für eigene Geräte), `172.22.124.22` (Grafana für eigene Geräte), Interface `dn42svc` |
| Region-Community | `(64511, 1276)` |

## Peers

| Interface | Betreiber / Standort | ASN | Port hier | Status |
|---|---|---|---|---|
| `g-load` | [Kioubit](https://dn42.g-load.eu), de2 | 4242423914 | 42196 | aktiv |
| `lare` | [LARE](https://dn42.lare.cc/autopeer), de01 Frankfurt | 4242423035 | 42195 | aktiv |
| `sidereal` | [sidereal](https://dn42.sidereal.ca), fsn1 Falkenstein | 4242422016 | 42198 | aktiv |
| `natlan` | [NATLAN](https://natlan.io), gra1 Gravelines | 4242420028 | 42199 | aktiv |
| `andrew` | [ANDREW-AS](https://peering.butt.dev), London | 4242420504 | 42201 | aktiv |
| `routedbits` | [RoutedBits](https://dn42.routedbits.com), fra1 Frankfurt | 4242420207 | 42200 | aktiv |
| `iEdon` | [iEdon](https://iedon.net), Frankfurt | 4242422189 | 42194 | aktiv |
| `vm-home` | eigener Tunnel, kein BGP | – | 42101 | wartet auf Gegenseite |
| `dn42-02` | [eigener Router in Wien](router-wien.md), iBGP | 4242422449 | 42202 | aktiv |

Die aktiven Peers nutzen je eine BGP-Session über Link-Local-Adressen für IPv4 und
IPv6 (Multiprotocol mit Extended Next Hop). Die eigene Link-Local-Adresse ist auf
diesen Tunneln `fe80::e0ef:e7e3`.

Dazu kommt eine Multihop-Session zum
[Route Collector](https://wiki.dn42.dev/services/Route-Collector) (AS4242422602).
Er bekommt Routen, liefert aber keine.

## BIRD

- `bird.conf`: eigene Netze, ROA-Tabellen, Kernel-Export, Template `dnpeers`
- `community_filters.conf`: Import- und Exportfilter, dn42-Communities für Latenz,
  Bandbreite und Verschlüsselung
- `ibgp.conf`: Session zum [Router in Wien](router-wien.md)
- `peers/*.conf`: eine Datei pro Peer

Die Kommentare aus den Originaldateien fehlen im Repo, weil das Snapshot-Skript
sie entfernt.
