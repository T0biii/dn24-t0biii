# Statusseite

<https://dn24-status.t0biii.dev>

Zeigt, ob die Peers verbunden sind, wie viele Netze bekannt sind und ob die
ROA-Prüfung läuft, dazu den Verlauf der letzten 24 Stunden.

```
birdc, wg -- collect.py (systemd-Timer, jede Minute) -- status.json
                                                            |
Browser -- Cloudflare -- cloudflared (Docker) -- nginx (Docker)
                                                            |
birdc -r, ping, traceroute -- lg.py (systemd) -- Unix-Socket
```

Die Daten sammelt ein kleines Skript auf dem Host. Der Webcontainer sieht nur die
fertige `status.json` und den Socket des Looking Glass. Er hat keinen Zugriff auf
BIRD, WireGuard oder Docker.

| Server | Repo |
|---|---|
| `/opt/docker-status` | [configs/docker-status](../configs/docker-status) |
| `/etc/systemd/system/dn42-status.{service,timer}`, `dn42-lg.{service,socket}` | [configs/systemd](../configs/systemd) |
| `/var/lib/dn42-status` | Verlauf und `status.json`, nicht im Repo |
| `/opt/docker-status/tunnel-token` | Secret, nicht im Repo |

## Was sichtbar ist

Hostname und ASN, Name, Standort und ASN der Peers, Verbindungszustand mit
Zeitpunkt, Alter des Tunnel-Handshakes, Anzahl der Routen und ROA-Einträge.
Nicht sichtbar: IP-Adressen, Endpoints, Ports, Schlüssel, Datenmengen und der Tunnel
`vm-home`. Der Webserver schreibt kein Zugriffslog.

## Looking Glass

| Abfrage | Befehl | Erlaubte Ziele |
|---|---|---|
| Route | `birdc -r show route for <Ziel> all` | IP oder Präfix aus dem dn42 |
| Ping | `ping`, 4 Pakete | einzelne IP aus `172.20.0.0/14`, `172.31.0.0/16`, `fd00::/8` |
| Traceroute | `traceroute`, höchstens 20 Hops | wie Ping |

Ping und Traceroute gehen nur zu Adressen, für die BIRD eine dn42-Route hat, und nicht
in das eigene Netz. Die Ausgabe zeigt AS-Pfade, Communities, Tunnelnamen und
Link-Local-Adressen der Peers, bei Traceroute die Router auf dem Weg.

Limits: 10 Abfragen pro Minute und Besucher, insgesamt eine pro Sekunde (jeweils mit
kleinem Puffer), höchstens 3 gleichzeitig. Einzelne Abfragen werden nicht protokolliert.

Abschalten: `systemctl disable --now dn42-lg.socket dn42-lg.service`.

## Installieren

Als root im Repo:

```sh
cp -r configs/docker-status /opt/
cp configs/systemd/dn42-status.* configs/systemd/dn42-lg.* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now dn42-status.timer dn42-lg.socket
systemctl start dn42-status.service
cd /opt/docker-status && docker compose up -d status
```

Die Seite liegt dann auf `http://127.0.0.1:8090`. Vom eigenen Rechner aus geht es mit
`ssh -L 8090:127.0.0.1:8090 <server>`.

## Cloudflare Tunnel

Voraussetzung: Die Domain wird im selben Cloudflare-Konto verwaltet, ihre Nameserver
zeigen also auf Cloudflare. Ein CNAME bei einem anderen DNS-Anbieter reicht im
Free-Tarif nicht ([Doku](https://developers.cloudflare.com/dns/zone-setups/partial-setup/)).

1. Im Cloudflare-Dashboard unter *Networking > Tunnels* einen Tunnel anlegen und den
   Token kopieren (der lange Wert, der mit `eyJ` beginnt).
2. Token als root auf dem Server ablegen: Befehl starten, Token einfügen, Enter, Strg+D.

   ```sh
   install -m 400 -o 65532 /dev/stdin /opt/docker-status/tunnel-token
   ```

3. Beim Tunnel eine Route vom Typ *Published application* anlegen: Hostname
   `dn24-status.t0biii.dev`, Service-URL `http://status:8080`. Den DNS-Eintrag legt
   Cloudflare selbst an ([Doku](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/routing-to-tunnel/)).
4. `cd /opt/docker-status && docker compose up -d`

Es muss kein Port in der Firewall geöffnet werden. Abschalten:
`docker compose rm -sf tunnel`.

## Peers ändern

`/opt/docker-status/peers.json` anpassen, der nächste Lauf übernimmt es. Peers mit
`"expected": true` zählen für den Gesamtstatus, die anderen stehen unter „Weitere
Verbindungen".

## Fehlersuche

```sh
systemctl list-timers dn42-status.timer
journalctl -u dn42-status -n 20
docker logs --tail 20 dn42status-tunnel
```

Meldet der Tunnel `Failed to read token file: permission denied`, gehört die Datei dem
falschen Benutzer: `chown 65532 tunnel-token && chmod 400 tunnel-token`, dann
`docker compose restart tunnel`.

Ist die letzte Prüfung älter als 4 Minuten, zeigt die Seite „Status unbekannt".
