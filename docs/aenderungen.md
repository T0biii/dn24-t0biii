# Änderungen

Alle Punkte sind seit dem 23.12.2026 auf dem Server aktiv, die Dateien unter `configs/`
entsprechen diesem Stand. Den Originalstand von BIRD zeigt der Commit „BIRD-Config vom
Server übernehmen“, ein Backup liegt auf dem Server in `/root/dn42-backup-20261223`.

## 1. BIRD-Filter

`import where …` in den Peer-Dateien ersetzt den Importfilter aus dem Template
`dnpeers`. Die ROA-Prüfung stand nur dort und wurde für diese Kanäle übergangen.
Außerdem prüften die Filter auch IPv6-Routen gegen die IPv4-Präfixliste und
verwarfen dadurch alle.

Neu: ROA-Prüfung direkt in `dn42_import_filter`, dazu eigene `_v6`-Funktionen.
Geprüft in einer isolierten BIRD-Instanz (2.0.12) mit je einer gültigen und einer
ungültigen Route für IPv4 und IPv6: Nur die gültigen werden angenommen.

## 2. Route Collector

Die Adresse in der Config stimmt nicht mehr mit dem dn42-Wiki überein. Neu ist
`fd42:d42:d42:179::1`.

## 3. StayRTR

Der Port wird nur noch auf `127.0.0.1` veröffentlicht. BIRD verbindet sich ohnehin
über localhost.

## 4. Firewall

`configs/nftables/dn42.nft` legt eine eigene Tabelle neben den Docker-Regeln an und
wird über `configs/systemd/dn42-firewall.service` geladen. `nftables.service` bleibt
aus, weil die Standarddatei mit `flush ruleset` die Docker-Regeln löschen würde.
Neue Tunnel müssen dort in `PEERS` und `TUNNELS` ergänzt werden.

## 5. Peers

- `g-load` und `lare` neu angelegt. Bei `g-load` hat sich der Port der Gegenseite geändert.
- `sidereal` und `natlan` sind neu dazugekommen.
- `sunnet` (AS4242423088) am 24.12.2026 entfernt, die Gegenseite antwortete nicht mehr.
- `andrew` und `routedbits` am 24.12.2026 neu dazugekommen.
- `vm-home` (eigener Tunnel, ungenutzt) am 24.12.2026 entfernt. `172.22.124.17` und
  `fd5d:e0ef:e7e3::1` liegen seitdem auf `dn42svc`, damit sie von keinem Tunnel abhängen.
- `iEdon` neu angelegt: neuer Endpoint `de-fra.dn42.iedon.net:40581`, eine BGP-Session über
  Link-Local statt zwei getrennter.

## 6. Debian 13

Am 23.12.2026 von Debian 12 auf 13 aktualisiert (BIRD 2.0.12 auf 2.17.6). Dabei angepasst:

- **sysctl:** Debian 13 liest `/etc/sysctl.conf` nicht mehr. Die Werte stehen jetzt in
  `/etc/sysctl.d/90-dn42.conf`. `net.ipv4.conf.*.rp_filter=0` ist nötig, weil Debian 13
  sonst jedes Interface auf 2 setzt.
- **BIRD:** `max version 1;` im RPKI-Protokoll. BIRD fragt sonst mit RTR-Version 2 an,
  StayRTR trennt dann ohne Antwort. Ohne ROA-Daten verwirft BIRD alle dn42-Routen.
- **Netzwerk:** `enp5s0.network` greift auch bei anderen Namen (`en*`, `eth*`), und
  `ClientIdentifier` steht unter `[DHCPv4]`.

Nach einem Reboot dauert es etwa 90 Sekunden, bis die dn42-Routen da sind: BIRD startet
vor dem Netzwerk, und der erste Versuch zu StayRTR schlägt fehl.

BIRD meldet beim Prüfen `Inferring function … return type`. Das ist nur ein Hinweis.

## 7. DNS und Statusseite im dn42

Am 24.12.2026 neu: DNS-Server für `t0biii.dn42` und die eigenen Netze, dazu die Statusseite
unter `status.t0biii.dn42` mit HTTPS und ein Zugang fürs Handy mit eigenem Resolver.
Einzelheiten in [dns.md](dns.md), [statusseite.md](statusseite.md) und [geraete.md](geraete.md).

## 8. Grafana

Am 24.12.2026 neu: Grafana mit Verlauf über 90 Tage, nur von eigenen Geräten erreichbar.
Der eigene Resolver zählt dafür Anfragen, speichert aber keine Namen.
Einzelheiten in [grafana.md](grafana.md). Seit dem Abend zeigt es auch den Router in Wien.

Seit dem 29.12.2026 laufen `dn42-status` und `dn42-metrics` als Dienste durch und messen selbst
jede Minute. Vorher startete sie ein Timer, und Wazuh meldete jede Minute einen Dienststart.

## 9. Tunnel für den PC

Am 24.12.2026 neu: Tunnel `pc` mit Zugriff wie beim Handy, siehe [geraete.md](geraete.md).

## 10. Allgemeine Absicherung

Am 27.12.2026 auf Router 1:

- **Firewall:** Aus dem Internet kommt nur durch, was `configs/nftables/dn42.nft` erlaubt, bei TCP
  die Ports in `/etc/nftables-dn42.d/wan.nft`, siehe [betrieb.md](betrieb.md#ports-aus-dem-internet).
- **SSH:** nur Schlüssel, `configs/ssh/00-hardening.conf` für `/etc/ssh/sshd_config.d/`.
- **Kernel:** keine ICMP-Redirects, `configs/sysctl.d/91-hardening.conf`. Forwarding und
  `rp_filter` bleiben, wie sie das Routing braucht.
- **LLMNR** ist aus, `configs/systemd-resolved/10-no-llmnr.conf` für `/etc/systemd/resolved.conf.d/`.
- **StayRTR** läuft ohne Schreibrechte und Capabilities.
- **`dn42-firewall.service`** startet ohne Standardabhängigkeiten, sonst kann beim Booten ein
  Ordnungszyklus entstehen.

## Zurücknehmen

Die Befehle gelten für die Punkte 1 bis 5. Das Backup enthält `max version 1;` nicht,
die Zeile muss danach wieder in die `bird.conf`.

Als root:

```sh
systemctl disable --now dn42-firewall
cp -a /root/dn42-backup-20261223/bird/. /etc/bird/
rm -f /etc/bird/peers/sidereal.conf /etc/bird/peers/natlan.conf /etc/bird/peers/andrew.conf /etc/bird/peers/routedbits.conf
bird -p && birdc configure
```
