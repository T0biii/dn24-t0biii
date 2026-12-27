# Verwaltungsoberfläche

<https://admin.t0biii.dn42>, nur von [eigenen Geräten](geraete.md) mit eingeschaltetem Tunnel. Anmelden
geht [mit dem eigenen AS](#anmeldung-mit-dem-as) oder mit Passwort. Sie läuft auf Router 1 und verwaltet von dort auch [Wien](router-wien.md).

| Bereich | Was geht |
|---|---|
| Peers | prüfen, anlegen, ändern, entfernen, Ping, Tunnel und BGP-Session schalten, Angaben für die Gegenseite |
| BIRD | Sessions ansehen, Route nachschlagen |
| DNS | Einträge der drei [eigenen Zonen](dns.md), Reverse-Einträge auf Wunsch gleich mit; dazu Namen nur für eigene Geräte (`unbound.conf` des [Resolvers](geraete.md#resolver)), der dafür kurz neu startet |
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
| `/etc/dn42-admin` | `agent.json`, `web.json`; Zugangsdaten der Anbieter nur auf dem Server in `oauth/`; Zertifikat und Schlüssel nur auf dem Server in `/var/lib/dn42-admin-tls`; für Wien [configs/t0biii-dn42-02/dn42-admin](../configs/t0biii-dn42-02/dn42-admin) |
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
tests/dn42-admin/test_oauth.py        # Anmeldung gegen einen nachgebauten Anbieter
tests/dn42-admin/run.sh               # Test ohne root in einem eigenen Netz-Namespace, braucht nsd-checkzone
```

## Entfernen

Router 1:

```sh
systemctl disable --now dn42-admin.service dn42-admin-agent.socket dn42-admin-cert.timer
rm -r /opt/dn42-admin /etc/dn42-admin /var/lib/dn42-admin-tls /etc/systemd/system/dn42-admin*
```

Wien: `rm -r /opt/dn42-admin /etc/dn42-admin /etc/sudoers.d/dn42-admin && userdel -r dn42admin`.
Peers und DNS laufen weiter.

## Anmeldung mit dem AS

Zugelassen ist nur AS4242422449, und falls der Anbieter den Maintainer nennt, nur `T0BIII-MNT`
(`oauth` in [web.json](../configs/dn42-admin/web.json)). Das Passwort bleibt als Notzugang.

| Name | Anwendung anlegen |
|---|---|
| `iedon` | <https://oauth.dn42>, nicht `auth.iedon.net`, das führt eine eigene Liste |
| `kioubit` | [OAuth Control Panel](https://dn42.g-load.eu/auth/oauth/), Typ „Confidential (client_secret_post)“ |
| `hexpnet` | <https://auth.hexp.dn42/auth.html>, „Manage your clients“ |

1. Beim Anbieter eine Webanwendung mit Secret und PKCE anlegen, Umleitungs-URI
   `https://admin.t0biii.dn42/auth/callback/<Name>`.
2. Auf Router 1 als root `/opt/dn42-admin/web.py --oauth <Name>` ausführen und Client-ID und Secret
   eingeben. Sie liegen dann nur dort in `/etc/dn42-admin/oauth/<Name>.json`.

Der Anbieter erscheint danach auf der Anmeldeseite, ohne Neustart. Abschalten: die Datei löschen.
Wer einen Anbieter einrichtet, vertraut ihm, dass er das AS richtig prüft. Klappt es nicht, steht der
Grund in `journalctl -u dn42-admin -n 20`.

`web.py` darf dafür das dn42 und Kioubits feste Adressen erreichen. Ändern die sich, müssen sie in
`dn42-admin.service` angepasst werden.

## HTTPS

Das Zertifikat kommt vom [ACME-Dienst von burble](https://dn42.burble.com/services/acme/) und gilt 30 Tage.
`dn42-admin-cert.timer` erneuert es 14 Tage vor Ablauf. Die CA prüft einen TXT-Eintrag
(`_acme-challenge.admin`), den `web.py` dafür kurz in die eigene Zone schreibt. Im Verlauf erscheint
das als zwei DNS-Änderungen. Die Seite selbst und ihre Adresse bleiben im dn42 unsichtbar.

Ist burble nicht erreichbar, versucht es der Timer alle 15 Minuten weiter:
`journalctl -u dn42-admin-cert -n 20`.

HTTP leitet auf HTTPS um, nur das Root-Zertifikat gibt es weiter ohne HTTPS. Klemmt HTTPS einmal, in
`/etc/dn42-admin/web.json` `"redirect": false` setzen und `systemctl restart dn42-admin`.

### Root-Zertifikat auf den Geräten

Browser kennen die dn42-CA nicht und warnen ohne ihr Root-Zertifikat
(`http://admin.t0biii.dn42/dn42-root-ca.crt`, Quelle
[dn42-Wiki](https://wiki.dn42.dev/services/ca/Certificate-Authority)). Vor dem Vertrauen vergleichen:

```
SHA-1    3784a59bf008b53b24b60b39c898634092de9ca4
SHA-256  7c162cdab7cb97e98c60c004eb36d74e7bec0d7feb20ab59bc9e99658b62d3e7
```

- **Windows:** Datei öffnen, unter *Details* den Fingerabdruck (SHA-1) vergleichen, dann *Zertifikat
  installieren > Aktueller Benutzer > Vertrauenswürdige Stammzertifizierungsstellen*.
- **iPhone:** Datei in Safari laden, unter *Einstellungen > Allgemein > VPN und Geräteverwaltung* das Profil
  installieren, dort unter *Weitere Details* vergleichen. Dann unter *Allgemein > Info >
  Zertifikatsvertrauenseinstellungen* einschalten.

Das Gerät vertraut damit den Betreibern der dn42-CA. Das Zertifikat ist auf `.dn42`-Namen und
`172.20.0.0/14` sowie `fd42::/16` beschränkt. OpenSSL lehnt damit andere Namen ab (mit einem Nachbau
geprüft). Die Beschränkung ist aber nicht als „critical“ markiert, durchsetzen muss sie also das Gerät. Für iPhone und
Windows ist das hier nicht geprüft.

## Warum etwas Eigenes

[WGDashboard](https://github.com/WGDashboard/WGDashboard) verwaltet nur WireGuard.
[peerman](https://crates.io/crates/peerman) kann WireGuard und BIRD, schreibt aber die ganze
`bird.conf` neu und kennt weder unser DNS noch die Firewall und Statusseite.
