# Eigenes Handy im dn42

Eigener WireGuard-Tunnel `handy` für ein Gerät, Port 42102. Darüber laufen nur die
dn42-Netze, das normale Internet bleibt am Tunnel vorbei.

| | |
|---|---|
| Adressen des Handys | `172.22.124.20/32`, `fd5d:e0ef:e7e3::20/128` |
| DNS-Server | `172.22.124.21`, `fd5d:e0ef:e7e3::21` (eigener Resolver) |
| MTU | 1280 |
| Erlaubte IPs in der App | `172.20.0.0/14, 172.31.0.0/16, fd00::/8` |

Die Firewall lässt das Handy ins dn42 sowie zu DNS, Statusseite und [Grafana](grafana.md). Auf dem Router selbst
sind nur Ping und der Resolver erlaubt. Neue Verbindungen zum Handy werden verworfen.

## Resolver

Unbound läuft als Container `dn42resolver` in `/opt/docker-resolver`
([Configs](../configs/docker-resolver)). Er löst `.dn42` samt Reverse-DNS und das normale
Internet auf und fragt dafür die zuständigen Server direkt. Mit dem
[autoritativen DNS](dns.md) hat er nichts zu tun. Anfragen werden nicht
protokolliert, nur gezählt.

Antwort bekommt nur, wer in `unbound.conf` unter `access-control` steht. Weitere eigene
Geräte dort ergänzen, dann `docker restart dn42resolver`. Zusätzlich lässt die Firewall
Port 53 des Resolvers nur aus dem Tunnel `handy` und nicht von Peers oder aus dem Internet zu.

Für `.dn42` ist DNSSEC aus. Die Adressen der dn42-Server stehen fest in der Config. Ändern
sie sich, löst der Resolver kein `.dn42` mehr auf. Die aktuellen liefert
`dig @172.20.0.53 b.delegation-servers.dn42` (ebenso `j`, `k`, `h`, `i`).

Installieren, nachdem Adressen und Firewall nach [dns.md](dns.md#installieren) stehen:

```sh
cp -r configs/docker-resolver /opt/
cd /opt/docker-resolver && docker compose up -d --build
```

Aktualisieren: `docker compose build --no-cache && docker compose up -d`.

## Einrichten

Das Schlüsselpaar entsteht in der App, auf den Server kommt nur der öffentliche Schlüssel.
In `/etc/wireguard/handy.conf` (Rechte `600`, ohne `Table` und ohne `Address`):

```ini
[Interface]
PrivateKey = <PRIVATE_KEY>
ListenPort = 42102

[Peer]
PublicKey = <PUBLIC_KEY_HANDY>
AllowedIPs = 172.22.124.20/32, fd5d:e0ef:e7e3::20/128
```

Danach `systemctl enable --now wg-quick@handy`. Abschalten:
`systemctl disable --now wg-quick@handy`.
