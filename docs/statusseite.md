# Statusseite

<https://dn42-status.t0biii.dev>, im dn42 <https://status.t0biii.dn42> oder mit `http://`

Zeigt für beide Router (`router-muc-1` und `router-vie-1`) den Zustand der Peers mit Verlauf
über 24 Stunden, Routen und ROA-Prüfung, die DNS-Server für `t0biii.dn42` und Angaben zu
BIRD, dazu die Verbindung zwischen den Routern.

```
birdc, wg, NSD, ping -- collect.py (systemd-Timer, jede Minute) -- status.json
                                                                       |
Browser -- Cloudflare -- cloudflared (Docker) -- nginx (Docker) -------+
Browser im dn42 ------------------------------- nginx (Docker, eigener Container)
                                                            |
birdc -r, ping, traceroute -- lg.py (systemd) -- Unix-Socket
```

Die Daten sammelt ein kleines Skript auf dem Host. Der Webcontainer sieht nur die
fertige `status.json` und den Socket des Looking Glass. Er hat keinen Zugriff auf
BIRD, WireGuard oder Docker.

| Server | Repo |
|---|---|
| `/opt/docker-status` | [configs/docker-status](../configs/docker-status) |
| `/etc/systemd/system/dn42-status.{service,timer}`, `dn42-lg.{service,socket}`, `dn42-cert.{service,timer}` | [configs/systemd](../configs/systemd) |
| `/var/lib/dn42-status/public/status.json` | Daten der Seite, öffentlich |
| `/var/lib/dn42-status/metrics.json` | alle Rohwerte für Grafana, nur für root und Gruppe `bird` |
| `/var/lib/dn42-status/state.json` | Verlauf und Zählerstände |
| `/opt/docker-status/tunnel-token`, `/opt/docker-status/acme` | Secrets, nicht im Repo |

## Was sichtbar ist

- **Peers:** Name, Standort, ASN, Zustand mit Zeitpunkt, Handshake, Latenz über den Tunnel,
  Routen (angenommen, bester Weg, weitergegeben), Updates (empfangen, verworfen)
- **DNS:** ob `ns1` und `ns2` antworten und `t0biii.dn42` im dn42 auflösbar ist, Zahl der Zonen und
  Einträge, Anfragen der letzten 24 vollen Stunden nach Typ und Antwort
- **Router:** Hostname, ASN, Router-ID, BIRD-Version, Laufzeit, letztes Laden der Config,
  Speicher, sichtbare AS, ROA-Einträge, Ablauf des Zertifikats von `status.t0biii.dn42`

Nicht sichtbar: Endpoints, Ports, Schlüssel, Datenmengen, die Tunnel `vm-home`, `handy` und `pc`
und der eigene Resolver. Der Webserver schreibt kein Zugriffslog.

Der Gesamtstatus ist „Eingeschränkt", wenn ein erwarteter Peer, die ROA-Prüfung, der
DNS-Server, einer der Router, ihre Verbindung oder die Seite im dn42 per HTTPS ausfällt.

Die DNS-Zähler enthalten alle Anfragen an `ns1` und `ns2`, auch die von eigenen Geräten. Die
Prüfungen der Statusseite (drei pro Minute) sind abgezogen.

## Router Wien

`collect.py` liest jede Minute die [Messwerte](router-wien.md#messwerte-für-grafana), die Wien
für Grafana unter `172.22.124.30:9100` bereitstellt. Eingestellt ist das in `peers.json` unter
`remotes`. Übernommen werden nur BGP-Sessions, BIRD, Tabellen und `ns2`, keine Datenmengen.

- Neue Peers in Wien erscheinen von selbst, sobald ihre BGP-Session angelegt ist. ASN und
  Standort kommen aus `dn42_peer_info`, dafür braucht Wien `collect.py` und `metrics.py` ab
  dieser Version. Ohne diese Werte fehlen nur die beiden Angaben.
- Eigene BGP-Verbindungen in Wien, die nicht öffentlich sein sollen, müssen mit ihrem Namen in
  `remotes` unter `internal` stehen.
- Sind die Werte nicht abrufbar oder älter als 5 Minuten, steht Wien auf „nicht erreichbar"
  und seine Peers auf „unbekannt". Router 1 wird davon unabhängig weiter angezeigt.

## Looking Glass

Auf der Seite wählt man den Router. Fragen für Wien prüft `lg.py` auf Router 1 zuerst selbst und
gibt sie dann durch den Tunnel an `lg.py` in Wien weiter, das genauso prüft
([Einrichtung](router-wien.md#looking-glass)). Die Limits gelten für beide Router zusammen.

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

Im dn42 gelten eigene Zähler mit denselben Werten. Weil dort jeder ein ganzes Netz hat,
zählt ein Besucher pro `/24` und pro `/48`, mit höchstens zwei Abfragen gleichzeitig.

Abschalten: `systemctl disable --now dn42-lg.socket dn42-lg.service`.

## Installieren

Als root im Repo:

```sh
cp -r configs/docker-status /opt/
cp configs/systemd/dn42-status.* configs/systemd/dn42-lg.* configs/systemd/dn42-cert.* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now dn42-status.timer dn42-lg.socket
systemctl start dn42-status.service
cd /opt/docker-status && docker compose up -d status
```

Die Seite liegt dann auf `http://127.0.0.1:8090`. Vom eigenen Rechner aus geht es mit
`ssh -L 8090:127.0.0.1:8090 <server>`.

## Zugang aus dem dn42

Der Container `dn42status-dn42` zeigt dieselbe Seite unter `http://status.t0biii.dn42`
(`172.22.124.19` und `fd5d:e0ef:e7e3::80`). Er ist vom öffentlichen Zugang getrennt, weil
dort die Besucheradresse aus einem Header von Cloudflare kommt, den im dn42 jeder fälschen
könnte. Änderungen an `nginx.conf` deshalb auch in `nginx-dn42.conf` nachziehen.

Zuerst Adressen und Firewall nach [dns.md](dns.md#installieren) einrichten, dann:

```sh
cd /opt/docker-status && docker compose up -d dn42
```

Abschalten: `docker compose rm -sf dn42`.

### Zertifikat

HTTPS nutzt ein Zertifikat vom [ACME-Dienst von burble](https://dn42.burble.com/services/acme/).
Es gilt rund 30 Tage. `dn42-cert.timer` prüft täglich und erneuert 14 Tage vor Ablauf. nginx
liest das neue Zertifikat ohne Neustart. HTTP bleibt ohne Umleitung erreichbar, weil Browser
der CA vom dn42 nicht von selbst vertrauen.

Schlüssel und Zertifikat liegen in `/opt/docker-status/acme`, nicht im Repo. Einrichten,
vor dem Start des Containers `dn42`:

```sh
install -d -o 10101 -g 10101 -m 700 /opt/docker-status/acme/{,data,data/certificates,webroot}
cd /opt/docker-status && docker compose up -d dn42
systemctl enable --now dn42-cert.timer
systemctl start dn42-cert.service
```

Prüfen: `systemctl list-timers dn42-cert.timer` und `journalctl -u dn42-cert -n 20`.

### Root-Zertifikat vom dn42

Ohne das Root-Zertifikat zeigt der Browser bei HTTPS eine Warnung. Es liegt unter
`http://status.t0biii.dn42/dn42-root-ca.crt` und stammt aus dem
[dn42-Wiki](https://wiki.dn42.dev/services/ca/Certificate-Authority). SHA-256:

```
7C:16:2C:DA:B7:CB:97:E9:8C:60:C0:04:EB:36:D7:4E:7B:EC:0D:7F:EB:20:AB:59:BC:9E:99:65:8B:62:D3:E7
```

Laut Zertifikat gilt es nur für `.dn42`-Namen sowie `172.20.0.0/14` und `fd42::/16`, bis Ende 2030.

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
   `dn42-status.t0biii.dev`, Service-URL `http://status:8080`. Den DNS-Eintrag legt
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
