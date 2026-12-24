# Eigenes Handy im dn42

Eigener WireGuard-Tunnel `handy` für ein Gerät, Port 42102. Darüber laufen nur die
dn42-Netze, das normale Internet bleibt am Tunnel vorbei.

| | |
|---|---|
| Adressen des Handys | `172.22.124.20/32`, `fd5d:e0ef:e7e3::20/128` |
| DNS-Server | `172.20.0.53`, `fd42:d42:d42:54::1` (Resolver im dn42) |
| MTU | 1280 |
| Erlaubte IPs in der App | `172.20.0.0/14, 172.31.0.0/16, fd00::/8` |

Der eigene DNS-Server passt nicht als Resolver, weil er nur die eigenen Zonen kennt.
Solange der Tunnel an ist, können alle DNS-Anfragen des Handys über die Resolver im dn42
laufen, auch die für normale Internetseiten.

Die Firewall lässt das Handy ins dn42 sowie zu DNS und Statusseite. Auf dem Router selbst
ist nur Ping erlaubt. Neue Verbindungen zum Handy werden verworfen.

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
