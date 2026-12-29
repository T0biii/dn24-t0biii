# Grafana

<http://grafana.t0biii.dn42>, nur von [eigenen Geräten](geraete.md) mit eingeschaltetem Tunnel. Den Namen
kennt nur der eigene Resolver, sonst geht `http://172.22.124.22`. HTTPS ist nicht nötig, der
Weg dorthin ist durch WireGuard verschlüsselt.

Benutzer `admin`, das Startpasswort steht auf dem Server in `/root/grafana-admin-password`.

| Dashboard | Inhalt |
|---|---|
| Übersicht | beide Router: Dienste, Sessions, Verkehr, Latenz, DNS |
| BIRD | Peers, Routen, Updates, Filter, ROA |
| WireGuard | Datenmengen und Handshakes je Tunnel |
| DNS | Anfragen, Antworten und Records von ns1 und ns2, Summen des eigenen Resolvers |
| Server | CPU, Speicher, Platte, Netz, Dienste und Container |

Bei BIRD, WireGuard und Server oben den Router auswählen.

| Name in Grafana | Hostname |
|---|---|
| `router-muc-1` | `t0biii-dn42-01` |
| `router-vie-1` | `t0biii-dn42-02` |

Die Messwerte tragen weiter die Hostnamen und die Namen aus `peers.json` („Router 1“,
„Router Wien“). Umbenannt wird nur in den Dashboards, so bleibt der Verlauf zusammen.

## Aufbau

```
collect.py (Statusseite) ─ metrics.json ─┐
eigener Resolver, Container ─────────────┴ metrics.py ─ node-exporter ─ VictoriaMetrics ─ Grafana
```

`dn42-metrics` läuft als Dienst durch und wandelt jede Minute die Werte um, die die [Statusseite](statusseite.md)
schon gesammelt hat. BIRD, WireGuard und NSD werden also nur einmal abgefragt, und kein
Container kommt an den BIRD-Socket. Ohne `dn42-status` fehlen diese Werte.

| Server | Repo |
|---|---|
| `/opt/docker-grafana` | [configs/docker-grafana](../configs/docker-grafana) |
| `/etc/systemd/system/dn42-metrics.service` | [configs/systemd](../configs/systemd) |

| Container | Aufgabe | Speicherlimit |
|---|---|---|
| `dn42grafana` | Oberfläche | 512 MB |
| `dn42metrics` | VictoriaMetrics, speichert die Messwerte | 256 MB |
| `dn42node` | Werte des Servers | 64 MB |

Messwerte bleiben 90 Tage. Sind weniger als 1,5 GB frei, nimmt VictoriaMetrics nichts Neues
mehr an. Wird der Arbeitsspeicher knapp, beendet Linux zuerst diese Container und nicht BIRD.

## Router Wien

[Wien](router-wien.md#messwerte-für-grafana) sammelt mit denselben Skripten und stellt die
Werte auf `172.22.124.30:9100` bereit. VictoriaMetrics fragt sie durch den Tunnel `dn42-02`
ab, sonst darf der Stack nichts erreichen. Die Firewall setzt dabei die Absenderadresse
`172.22.124.17`, weil der Tunnel selbst nur Link-Local-Adressen hat.

Eigene Verbindungen, die nicht auf die Statusseite sollen, stehen in `peers.json` unter
`internal`. Ist Wien nicht erreichbar, zeigt die Übersicht dort bei „Messwerte“ „aus“ und
sonst „keine Daten“.

## Zugriff

Die Firewall lässt nur die Tunnel eigener Geräte zu `br-dn42graf`. Peers und Internet sind gesperrt,
und die Container können außer zu den Messwerten in Wien selbst nichts aufbauen. Vom Resolver kommen nur Summen
(Anzahl, Typ, Antwortcode), keine abgefragten Namen.

## Installieren

Als root im Repo, nachdem [DNS](dns.md#installieren), [Resolver](geraete.md#resolver) und
[Statusseite](statusseite.md) laufen. Das Passwort wird gesetzt, bevor Grafana erreichbar ist:

```sh
cp configs/systemd-network/dn42svc.network /etc/systemd/network/ && networkctl reload
cp configs/nftables/dn42.nft /etc/nftables-dn42.nft && systemctl restart dn42-firewall
cp -r configs/docker-grafana /opt/
install -d -o 10102 -g 10102 -m 700 /opt/docker-grafana/data
cp configs/systemd/dn42-metrics.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now dn42-metrics

cd /opt/docker-grafana && docker compose build
(umask 077; head -c 24 /dev/urandom | base64 | tr -d '/+=' > /root/grafana-admin-password)
docker compose run --rm -T --entrypoint grafana grafana \
    cli admin reset-admin-password --password-from-stdin < /root/grafana-admin-password
docker compose up -d
```

Der letzte Befehl vor `up` setzt das Passwort auch später neu.

## Ändern und aktualisieren

Dashboards liegen als JSON in `dashboards/`. In Grafana lassen sie sich ansehen und als Kopie
speichern, Änderungen am Original kommen aus der Datei und gelten nach etwa 10 Sekunden.

Neue Versionen in `Dockerfile` und `compose.yml` eintragen, dann
`docker compose build --pull && docker compose pull --ignore-buildable && docker compose up -d`.
Das Grafana-Image braucht rund 900 MB, vorher `df -h /` prüfen und danach alte Images mit
`docker image prune` entfernen.

## Prüfen

```sh
docker compose -f /opt/docker-grafana/compose.yml ps
systemctl status dn42-metrics
journalctl -u dn42-metrics -n 20
head /var/lib/dn42-metrics/dn42.prom
```

## Entfernen

```sh
cd /opt/docker-grafana && docker compose down -v
systemctl disable --now dn42-metrics
rm -r /opt/docker-grafana /var/lib/dn42-metrics /etc/systemd/system/dn42-metrics.service
```

`down -v` und `rm` löschen auch alle gesammelten Werte.
