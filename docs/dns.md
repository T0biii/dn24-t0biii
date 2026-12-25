# DNS für t0biii.dn42

Der Router beantwortet DNS-Anfragen für die eigene Domain und die beiden eigenen Netze.
Der Name dafür ist `ns1.t0biii.dn42` mit `172.22.124.24` und `fd5d:e0ef:e7e3::53`.

| Zone | Datei in `zones/` |
|---|---|
| `t0biii.dn42` | `t0biii.dn42.zone` |
| `16/28.124.22.172.in-addr.arpa` (`172.22.124.16/28`) | `172.22.124.16_28.zone` |
| `3.e.7.e.f.e.0.e.d.5.d.f.ip6.arpa` (`fd5d:e0ef:e7e3::/48`) | `fd5d-e0ef-e7e3.zone` |

| Name | Adressen |
|---|---|
| `ns1.t0biii.dn42` | `172.22.124.24`, `fd5d:e0ef:e7e3::53` |
| `ns2.t0biii.dn42` | `172.22.124.30`, `fd5d:e0ef:e7e3::54` ([Wien](router-wien.md#dns)) |
| `router2.t0biii.dn42` | `172.22.124.30`, `fd5d:e0ef:e7e3::30` (Wien) |
| `router.t0biii.dn42` | `172.22.124.17`, `fd5d:e0ef:e7e3::1` |
| `status.t0biii.dn42` | `172.22.124.19`, `fd5d:e0ef:e7e3::80` ([Statusseite](statusseite.md)) |

## Aufbau

NSD läuft als Docker-Container ohne Root-Rechte. Er kennt nur diese Zonen, fremde Namen
lehnt er ab. Antworten sind auf 50 pro Sekunde und Absendernetz begrenzt.

| Server | Repo |
|---|---|
| `/opt/docker-dns` | [configs/docker-dns](../configs/docker-dns) |
| `/etc/systemd/network/dn42svc.*` | [configs/systemd-network](../configs/systemd-network) |
| `/etc/nftables-dn42.nft` | [configs/nftables/dn42.nft](../configs/nftables/dn42.nft) |

Die Adressen für DNS und Statusseite liegen auf dem Dummy-Interface `dn42svc`. Docker
leitet dort nur die veröffentlichten Ports weiter (53, 80 und 443), alles andere lehnt die
Firewall für Peers weiter ab. Aus dem Internet sind die beiden Container gesperrt, und
sie können selbst keine Verbindungen aufbauen.

## Installieren

Als root im Repo, die Reihenfolge ist wichtig, weil Docker die Adressen braucht:

```sh
cp configs/systemd-network/dn42svc.* /etc/systemd/network/
networkctl reload
cp configs/nftables/dn42.nft /etc/nftables-dn42.nft
nft -f /etc/nftables-dn42.nft
cp -r configs/docker-dns /opt/
install -d -o 100 -g bird -m 2750 /opt/docker-dns/control
cd /opt/docker-dns && docker compose up -d --build
```

## Zähler

NSD legt in `/opt/docker-dns/control` einen Unix-Socket an, über den `collect.py` die Zähler
für die [Statusseite](statusseite.md) liest. Den Ordner dürfen nur NSD (UID 100 im Container)
und die Gruppe `bird` öffnen. Darüber lässt sich NSD auch stoppen, den Socket deshalb nicht
in andere Container einbinden. Abfragen von Hand:

```sh
docker exec dn42dns nsd-control stats_noreset | grep -v '=0$'
```

## Namen ändern

Am einfachsten über die [Verwaltungsoberfläche](verwaltung.md). Von Hand:

1. Zonendatei in `/opt/docker-dns/zones` anpassen und die Seriennummer erhöhen, bei
   Adressen auch die passende Reverse-Zone.
2. Prüfen: `docker exec dn42dns nsd-checkzone t0biii.dn42 /etc/nsd/zones/t0biii.dn42.zone`
3. Laden: `docker restart dn42dns`. Wien (`ns2`) übernimmt die Änderung spätestens nach
   einer Stunde, sofort mit `sudo nsd-control force_transfer` in Wien.
4. Dateien ins Repo übernehmen.

Neue Zonen auch in `/opt/docker-status/peers.json` unter `dns` eintragen.

`ns1` und `ns2` stehen mit ihren Adressen auch in der Registry und müssen dort mitgeändert
werden.

## Aktualisieren

`unattended-upgrades` erfasst den Container nicht. Neu bauen mit aktuellem NSD:

```sh
cd /opt/docker-dns && docker compose build --no-cache && docker compose up -d
```

## Testen

`dig` steckt im Paket `bind9-dnsutils`. `172.20.0.53` ist ein Resolver im dn42.

```sh
dig @fd5d:e0ef:e7e3::53 t0biii.dn42 SOA
dig @172.22.124.24 t0biii.dn42 SOA
dig @172.20.0.53 status.t0biii.dn42 AAAA
dig @172.20.0.53 -x 172.22.124.17
```

## Zurücknehmen

```sh
cd /opt/docker-dns && docker compose down
cd /opt/docker-status && docker compose rm -sf dn42
rm /etc/systemd/network/dn42svc.* && networkctl reload && ip link del dn42svc
```
