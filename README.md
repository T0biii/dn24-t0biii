# dn42-Setup

Dokumentation, Configs und Hilfsskripte für die dn42-Router
`t0biii-dn42-01` und `t0biii-dn42-02` (Wien).

| Pfad | Inhalt |
|---|---|
| [docs/setup.md](docs/setup.md) | Aufbau des Routers, Stand der Erfassung |
| [docs/router-wien.md](docs/router-wien.md) | Zweiter Router in Wien, Tunnel und iBGP |
| [docs/betrieb.md](docs/betrieb.md) | Prüfbefehle, neuer Peer, Reboot |
| [docs/statusseite.md](docs/statusseite.md) | [Statusseite](https://dn42-status.t0biii.dev) mit Docker und Cloudflare Tunnel |
| [docs/dns.md](docs/dns.md) | DNS-Server für `t0biii.dn42` und die eigenen Netze |
| [docs/geraete.md](docs/geraete.md) | Eigene Geräte (Handy, PC) per WireGuard ins dn42, eigener Resolver |
| [docs/grafana.md](docs/grafana.md) | Grafana mit Verlauf für BIRD, WireGuard, DNS und Server |
| [docs/verwaltung.md](docs/verwaltung.md) | Weboberfläche für Peers, BIRD und DNS auf beiden Routern |
| [docs/peerfinder.md](docs/peerfinder.md) | Messagent für den dn42 Peer Finder |
| [docs/aenderungen.md](docs/aenderungen.md) | Was am 23.12.2026 geändert wurde |
| [configs/](configs) | Configs vom Server ohne Secrets |
| [scripts/dn42-snapshot.sh](scripts/dn42-snapshot.sh) | Zustand auslesen, Secrets geschwärzt |

## Keine Secrets

Dieses Repo ist öffentlich. Private Keys, Preshared Keys, BGP-Passwörter und
WireGuard-Configs mit Schlüsseln werden nicht eingecheckt. `.gitignore` fängt die
üblichen Dateinamen ab, ersetzt aber nicht den Blick in den Diff.
