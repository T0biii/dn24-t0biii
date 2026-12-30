# dn42-Setup

Dokumentation, Configs und Hilfsskripte für die dn42-Router
`t0biii-dn42-01` und `t0biii-dn42-02` (Wien).

## Überblick

```mermaid
flowchart TB
    peers1["<b>Peers</b><br/>Kioubit<br/>LARE, Frankfurt<br/>sidereal, Falkenstein<br/>NATLAN, Gravelines<br/>ANDREW-AS, London<br/>RoutedBits, Frankfurt<br/>iEdon, Frankfurt"]
    geraete["<b>Eigene Geräte</b><br/>Handy, PC"]
    internet["<b>Internet</b><br/>Browser"]
    dn42["<b>dn42</b><br/>Browser"]

    r1["<b>Router 1</b><br/>t0biii-dn42-01<br/>AS4242422449<br/>BIRD, StayRTR"]
    r2["<b>Router Wien</b><br/>t0biii-dn42-02<br/>AS4242422449<br/>BIRD, StayRTR"]

    ns1["<b>DNS</b><br/>ns1"]
    intern["<b>Nur für eigene Geräte</b><br/>Resolver, Grafana,<br/>Verwaltung"]
    status["<b>Statusseite</b><br/>mit Looking Glass"]
    ns2["<b>DNS</b><br/>ns2"]
    peers2["<b>Peers</b><br/>iEdon, Nürnberg<br/>RoutedBits, Mailand"]

    peers1 <-->|"WireGuard, BGP"| r1
    geraete -.->|"WireGuard"| r1
    internet -.->|"Cloudflare Tunnel"| status
    dn42 -.->|"status.t0biii.dn42"| status
    r1 <==>|"WireGuard, iBGP"| r2
    r1 --- ns1
    r1 --- intern
    r1 --- status
    r2 <-->|"WireGuard, BGP"| peers2
    r2 --- ns2

    classDef router stroke-width:3px
    class r1,r2 router
```

Jeder Peer hat einen eigenen WireGuard-Tunnel mit einer BGP-Session. ASNs und Details
stehen in [setup.md](docs/setup.md#peers) und [router-wien.md](docs/router-wien.md#peers-in-wien).

## Inhalt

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
