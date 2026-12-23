# Aufbau

Stand: 23.12.2026.

## System

| | |
|---|---|
| Host | `t0biii-dn42-01`, virtuelle Maschine unter Incus |
| Betriebssystem | Debian 12 (bookworm), Kernel 6.1 |
| Routing | BIRD 2.0.12 (`bird2` aus Debian), systemd-Dienst `bird` |
| Tunnel | WireGuard (`wireguard-tools`), Configs in `/etc/wireguard` |
| ROA / RPKI | StayRTR als Docker-Container, Compose-Datei in `/opt/docker-rpki` |
| Netzwerk | systemd-networkd, Uplink `enp5s0` per DHCP und Router Advertisement |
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
Die Werte stehen auf dem Server in `/etc/sysctl.conf`, im Repo in
[configs/sysctl.d/90-dn42.conf](../configs/sysctl.d/90-dn42.conf).

## Adressen

| | |
|---|---|
| ASN | AS4242422449 |
| IPv4-Netz | `172.22.124.16/28`, Router `172.22.124.17` |
| IPv6-Netz | `fd5d:e0ef:e7e3::/48`, Router `fd5d:e0ef:e7e3::1` |
| Region-Community | `(64511, 1276)` |

## Peers

| Interface | ASN | BGP-Session | WireGuard-Port |
|---|---|---|---|
| `g-load` | 4242423914 | Link-Local, IPv4 und IPv6 in einer Session | 42196 |
| `iEdon` | 4242422189 | zwei Sessions, IPv4 und IPv6 getrennt | 42194 |
| `lare` | 4242423035 | Link-Local, IPv4 und IPv6 in einer Session | 42195 |
| `sunnet` | 4242423088 | Link-Local, IPv4 und IPv6 in einer Session | 42197 |
| `vm-home` | keine | eigener Tunnel ohne BGP | 42101 |

Dazu kommt eine Multihop-Session zum
[Route Collector](https://wiki.dn42.dev/services/Route-Collector) (AS4242422602).
Er bekommt Routen, liefert aber keine.

## BIRD

- `bird.conf`: eigene Netze, ROA-Tabellen, Kernel-Export, Template `dnpeers`
- `community_filters.conf`: Import- und Exportfilter, dn42-Communities für Latenz,
  Bandbreite und Verschlüsselung
- `peers/*.conf`: eine Datei pro Peer

Die Kommentare aus den Originaldateien fehlen im Repo, weil das Snapshot-Skript
sie entfernt.
