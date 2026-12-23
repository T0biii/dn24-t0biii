# dn42-Setup

Dokumentation, Configs und Hilfsskripte für den dn42-Router `t0biii-dn42-01`.

| Pfad | Inhalt |
|---|---|
| [docs/setup.md](docs/setup.md) | Aufbau des Routers, Stand der Erfassung |
| [docs/betrieb.md](docs/betrieb.md) | Prüfbefehle, neuer Peer, Reboot |
| [configs/](configs) | Configs mit vorgeschlagenen Korrekturen, siehe [docs/aenderungen.md](docs/aenderungen.md) |
| [scripts/dn42-snapshot.sh](scripts/dn42-snapshot.sh) | Zustand auslesen, Secrets geschwärzt |

## Keine Secrets

Dieses Repo ist öffentlich. Private Keys, Preshared Keys, BGP-Passwörter und
WireGuard-Configs mit Schlüsseln werden nicht eingecheckt. `.gitignore` fängt die
üblichen Dateinamen ab, ersetzt aber nicht den Blick in den Diff.
