# Aufbau

Stand: 23.12.2026, ohne root-Rechte ausgelesen.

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

## Noch nicht erfasst

Diese Teile sind nur mit root lesbar und fehlen hier deshalb:

- eigene ASN, dn42-Präfixe und Router-Adressen
- Peers, Tunnel-Interfaces und BGP-Sessions
- BIRD-Filter und die Einbindung der ROA-Tabellen
- aktive Firewall-Regeln
