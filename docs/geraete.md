# Eigene Geräte im dn42

Jedes Gerät hat einen eigenen WireGuard-Tunnel. Darüber laufen nur die dn42-Netze, das
normale Internet bleibt am Tunnel vorbei.

| Tunnel | Gerät | Port | Adressen |
|---|---|---|---|
| `handy` | Handy | 42102 | `172.22.124.20/32`, `fd5d:e0ef:e7e3::20/128` |
| `pc` | Windows-PC | 42103 | `172.22.124.23/32`, `fd5d:e0ef:e7e3::23/128` |

Für alle Geräte gleich:

| | |
|---|---|
| DNS-Server | `172.22.124.21`, `fd5d:e0ef:e7e3::21` (eigener Resolver) |
| MTU | 1280 |
| Erlaubte IPs in der App | `172.20.0.0/14, 172.31.0.0/16, fd00::/8` |

Die Firewall lässt eigene Geräte ins dn42 sowie zu DNS, Statusseite und [Grafana](grafana.md).
Auf dem Router selbst sind nur Ping und der Resolver erlaubt. Neue Verbindungen zu den Geräten
werden verworfen, auch zwischen ihnen.

## Resolver

Unbound läuft als Container `dn42resolver` in `/opt/docker-resolver`
([Configs](../configs/docker-resolver)). Er löst `.dn42` samt Reverse-DNS und das normale
Internet auf und fragt dafür die zuständigen Server direkt. Mit dem
[autoritativen DNS](dns.md) hat er nichts zu tun. Anfragen werden nicht
protokolliert, nur gezählt.

Antwort bekommt nur, wer in `unbound.conf` unter `access-control` steht. Weitere eigene
Geräte dort ergänzen, dann `docker restart dn42resolver`. Zusätzlich lässt die Firewall
Port 53 des Resolvers nur aus den Tunneln eigener Geräte und nicht von Peers oder aus dem Internet zu.

Für `.dn42` ist DNSSEC aus. Die Adressen der dn42-Server stehen fest in der Config. Ändern
sie sich, löst der Resolver kein `.dn42` mehr auf. Die aktuellen liefert
`dig @172.20.0.53 b.delegation-servers.dn42` (ebenso `j`, `k`, `h`, `i`).

Installieren, nachdem Adressen und Firewall nach [dns.md](dns.md#installieren) stehen:

```sh
cp -r configs/docker-resolver /opt/
cd /opt/docker-resolver && docker compose up -d --build
```

Aktualisieren: `docker compose build --no-cache && docker compose up -d`.

## Neues Gerät

Das Schlüsselpaar entsteht in der App, auf den Server kommt nur der öffentliche Schlüssel.

1. Freie Adresse und freien Port wählen (nächste: `.24`, `::24`, 42104) und
   `/etc/wireguard/<name>.conf` anlegen (Rechte `600`, ohne `Table` und ohne `Address`):

   ```ini
   [Interface]
   PrivateKey = <PRIVATE_KEY_SERVER>
   ListenPort = <PORT>

   [Peer]
   PublicKey = <PUBLIC_KEY_GERAET>
   AllowedIPs = 172.22.124.<N>/32, fd5d:e0ef:e7e3::<N>/128
   ```

2. `<name>` in `/etc/nftables-dn42.nft` bei `TUNNELS` und `CLIENTS` ergänzen, dann
   `systemctl restart dn42-firewall`.
3. Beide Adressen in `/opt/docker-resolver/unbound.conf` unter `access-control` ergänzen,
   dann `docker restart dn42resolver`.
4. `systemctl enable --now wg-quick@<name>`

Config auf dem Gerät:

```ini
[Interface]
PrivateKey = <PRIVATE_KEY_GERAET>
Address = 172.22.124.<N>/32, fd5d:e0ef:e7e3::<N>/128
DNS = 172.22.124.21, fd5d:e0ef:e7e3::21
MTU = 1280

[Peer]
PublicKey = <PUBLIC_KEY_SERVER>
Endpoint = <SERVER>:<PORT>
AllowedIPs = 172.20.0.0/14, 172.31.0.0/16, fd00::/8
PersistentKeepalive = 25
```

Abschalten: `systemctl disable --now wg-quick@<name>`.
