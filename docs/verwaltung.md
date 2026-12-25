# Verwaltungsoberfläche

<https://dn42-admin.t0biii.dev> (ohne Zertifikat noch <http://admin.t0biii.dn42>), nur von [eigenen Geräten](geraete.md) mit eingeschaltetem Tunnel und mit
Passwort. Sie läuft auf Router 1 und verwaltet von dort auch [Wien](router-wien.md).

| Bereich | Was geht |
|---|---|
| Peers | prüfen, anlegen, ändern, entfernen, Ping, Tunnel und BGP-Session schalten, Angaben für die Gegenseite |
| BIRD | Sessions ansehen, Route nachschlagen |
| DNS | Einträge der drei [eigenen Zonen](dns.md), Reverse-Einträge auf Wunsch gleich mit; Namen nur für eigene Geräte ansehen |
| Verlauf | die letzten 50 Änderungen je Router, Zurücknehmen |

Nicht hier: neue eigene Geräte, die Verbindung zwischen den Routern, Filter und Grundeinstellungen
von BIRD, Einträge aus der Registry (`ns1`, `ns2`).

## Neuer Peer

Verlangt die Gegenseite zuerst unsere Daten, mit „Peer vorbereiten“ Schlüssel und Port erzeugen,
sonst gleich „Neuer Peer“. Die Oberfläche schreibt dann WireGuard, Firewall, BIRD und den Eintrag
für die [Statusseite](statusseite.md).

## Ablauf einer Änderung

1. Die Vorschau zeigt, was sich in welcher Datei ändert. Schlüssel sind geschwärzt.
2. Vorher prüfen `bird -p`, `nft -c`, `wg-quick strip` und `nsd-checkzone` eine Kopie.
3. Der alte Stand kommt nach `/var/backups/dn42-admin` (nur root, enthält auch Schlüssel).
4. Schlägt das Übernehmen fehl, stellt der Agent den alten Stand wieder her.

Zurücknehmen geht von der neuesten Änderung an rückwärts. Bei Änderungen an WireGuard startet nur
der betroffene Tunnel neu. Eine ausgeschaltete BGP-Session ist nach einem Neustart von BIRD wieder an.

Änderungen landen nicht von selbst in diesem Repo.

## Aufbau

```
Browser ─ web.py (dn42admin) ─ Unix-Socket ─ agent.py (root, Router 1)
                             └ SSH im Tunnel ─ agent.py (root, Wien)
```

- `web.py` hat keine root-Rechte. Es prüft Anmeldung und Herkunft und reicht Anfragen weiter.
- `agent.py` kennt nur feste Aktionen, prüft jeden Wert selbst und gibt keine Schlüssel aus.
- Der SSH-Schlüssel für Wien gilt nur von `172.22.124.17` und kann dort nur `agent.py` starten.
- Die Firewall lässt nur eigene Geräte auf `172.22.124.25`, keine Peers, Container oder das Internet.
  Nicht über den Cloudflare Tunnel veröffentlichen.

| Server | Repo |
|---|---|
| `/opt/dn42-admin` | [configs/dn42-admin](../configs/dn42-admin) |
| `/etc/dn42-admin` | `agent.json`, `web.json`, `tls.pem`, `cloudflare-token` (die letzten beiden nur auf dem Server); für Wien [configs/t0biii-dn42-02/dn42-admin](../configs/t0biii-dn42-02/dn42-admin) |
| `/etc/systemd/system/dn42-admin*` | [configs/systemd](../configs/systemd) |

## Installieren und aktualisieren

[dn42-admin-install.sh](../scripts/dn42-admin-install.sh) als root im Repo:

```sh
scripts/dn42-admin-install.sh muc <Adresse von Router 1 für Peers>      # Router 1
scripts/dn42-admin-install.sh vie <Adresse von Wien für Peers> "<SSH-Schlüssel>"   # Wien
scripts/dn42-admin-install.sh link                                      # Router 1
```

Der erste Schritt zeigt den SSH-Schlüssel und legt das Startpasswort in
`/root/dn42-admin-password` ab. Neues Passwort setzen:

```sh
/opt/dn42-admin/web.py --hash > /root/hash && install -m 640 -g dn42admin /root/hash /etc/dn42-admin/password; rm /root/hash
```

## Prüfen

```sh
systemctl status dn42-admin dn42-admin-agent.socket
journalctl -u dn42-admin -n 20        # Anmeldungen und Änderungen
tests/dn42-admin/run.sh               # Test ohne root in einem eigenen Netz-Namespace, braucht nsd-checkzone
```

## Entfernen

Router 1:

```sh
systemctl disable --now dn42-admin.service dn42-admin-agent.socket
rm -r /opt/dn42-admin /etc/dn42-admin /etc/systemd/system/dn42-admin*
```

Wien: `rm -r /opt/dn42-admin /etc/dn42-admin /etc/sudoers.d/dn42-admin && userdel -r dn42admin`.
Peers und DNS laufen weiter.

## HTTPS

Das Zertifikat kommt von Let's Encrypt, damit kein Browser ein eigenes Root-Zertifikat braucht.
Let's Encrypt prüft dafür einen TXT-Eintrag, den `lego` bei Cloudflare anlegt und wieder löscht.
Die Seite selbst bleibt nur über die Tunnel erreichbar: Die Adresse `172.22.124.25` zu
`dn42-admin.t0biii.dev` kennt nur der eigene [Resolver](geraete.md#resolver). Der Name steht aber in den öffentlichen
Zertifikatslisten.

1. In Cloudflare unter *My Profile > API Tokens* ein Token mit der Vorlage *Edit zone DNS* anlegen.
   Dazu das Recht *Zone / Zone / Read*, bei *Zone Resources* nur `t0biii.dev`.
2. Auf Router 1 als root, das Token wird verdeckt abgefragt:

   ```sh
   read -rsp 'Token: ' T && printf %s "$T" | install -m 400 -o 10104 -g 10104 /dev/stdin /etc/dn42-admin/cloudflare-token; unset T
   systemctl start dn42-admin-cert && systemctl status dn42-admin --no-pager
   ```

`dn42-admin-cert.timer` prüft täglich und erneuert rechtzeitig. Mit Zertifikat leitet HTTP auf HTTPS um
und das Anmelde-Cookie geht nur noch verschlüsselt. Das Token kann die ganze Zone ändern, deshalb
liest es nur der Container von `lego`, nicht die Weboberfläche. Fehler zeigt `journalctl -u dn42-admin-cert`.

Findet der Browser den Namen nicht, nutzt er eigenes „Sicheres DNS“ statt des Resolvers im Tunnel.

## Warum etwas Eigenes

[WGDashboard](https://github.com/WGDashboard/WGDashboard) verwaltet nur WireGuard.
[peerman](https://crates.io/crates/peerman) kann WireGuard und BIRD, schreibt aber die ganze
`bird.conf` neu und kennt weder unser DNS noch die Firewall und Statusseite.
