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
- `sidereal` ist neu dazugekommen.

## Zurücknehmen

Als root:

```sh
systemctl disable --now dn42-firewall
cp -a /root/dn42-backup-20261223/bird/. /etc/bird/
rm -f /etc/bird/peers/sidereal.conf
bird -p && birdc configure
```
