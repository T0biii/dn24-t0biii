# Vorgeschlagene Änderungen

Die Dateien unter `configs/` enthalten diese Korrekturen bereits. Auf dem Server
müssen sie von Hand eingespielt werden. Den Originalstand von BIRD zeigt der Commit
„BIRD-Config vom Server übernehmen“.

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
Die Syntax ist geprüft, die Wirkung auf dem Server noch nicht.

## Einspielen

Als root im Repo-Verzeichnis:

```sh
cp -a /etc/bird /root/bird.bak
cp configs/bird/community_filters.conf configs/bird/bird.conf /etc/bird/
cp configs/bird/peers/*.conf /etc/bird/peers/
bird -p && birdc configure

cp /opt/docker-rpki/compose.yml /root/docker-rpki-compose.yml.bak
cp configs/docker-rpki/compose.yml /opt/docker-rpki/compose.yml
(cd /opt/docker-rpki && docker compose up -d)

cp configs/nftables/dn42.nft /etc/nftables-dn42.nft
cp configs/systemd/dn42-firewall.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now dn42-firewall
```

Zurück: `systemctl disable --now dn42-firewall`, `/root/bird.bak` nach `/etc/bird`
kopieren und `birdc configure` ausführen.
