# Router Wien (`t0biii-dn42-02`)

Zweiter dn42-Router, eingerichtet am 24.12.2026. Er nutzt ASN und Netze von
[Router 1](setup.md) mit und ist per WireGuard und iBGP mit ihm verbunden.

**Offen:** ns2 in der Registry und eigene Peers in Wien. Bis dahin läuft alles über Router 1.

| | |
|---|---|
| Betriebssystem | Debian 13, virtuelle Maschine unter Incus, 2 Kerne, 2 GB RAM |
| Adressen | `172.22.124.30`, `fd5d:e0ef:e7e3::30` (Router), `fd5d:e0ef:e7e3::54` (DNS), Interface `dn42svc` |
| Region-Community | `(64511, 1040)`, Österreich |
| Pakete | `bird2`, `wireguard-tools`, `nftables`, `stayrtr`, `nsd`, `chrony`, `openssh-server` |

Anders als auf Router 1 kommt alles aus Debian, ohne Docker. So erfasst
`unattended-upgrades` auch StayRTR und NSD.

## Tunnel zwischen den Routern

| | Router 1 | Wien |
|---|---|---|
| Interface | `dn42-02` | `dn42-01` |
| Port | 42202 | 42202 |
| Link-Local | `fe80::2449:1` | `fe80::2449:2` |
| BIRD | [ibgp.conf](../configs/bird/ibgp.conf) | [ibgp.conf](../configs/t0biii-dn42-02/bird/ibgp.conf) |

Router 1 baut den Tunnel auf (`PersistentKeepalive = 25`), Wien hat keinen `Endpoint`.

- Beide tauschen alle dn42-Routen aus. ROA prüft der Router, der die Route vom Peer bekommt.
- Router 1 schickt Wien das eigene `/28` und `/48`. Pakete für Dienste auf Router 1
  laufen so durch den Tunnel.
- Wien schickt Router 1 nur seine eigenen Adressen als `/32` und `/128`. Peers sehen sie nicht.
- Fällt iBGP aus, kündigt Wien das eigene Netz weiter an (statische Route mit `preference 50`).
  Dienste auf Router 1 sind über Wien dann nicht erreichbar.

Neue Adressen in Wien müssen in `dn42svc.network` und in `bird.conf` unter
`own_hosts4` oder `own_hosts6` stehen.

## Dateien

Alle unter [configs/t0biii-dn42-02](../configs/t0biii-dn42-02):

| Repo | Server |
|---|---|
| `bird/` | `/etc/bird/` |
| `wireguard/dn42-01.conf` | `/etc/wireguard/`, Schlüssel daneben in `dn42-01.key` |
| `nftables/dn42.nft` | `/etc/nftables-dn42.nft` |
| `systemd/` | `/etc/systemd/system/` |
| `systemd-network/` | `/etc/systemd/network/` |
| `sysctl.d/` | `/etc/sysctl.d/` |
| `default/stayrtr` | `/etc/default/stayrtr` |
| `nsd/dn42.conf` | `/etc/nsd/nsd.conf.d/dn42.conf` |
| `ssh/00-keys-only.conf` | `/etc/ssh/sshd_config.d/` |

## Neuer Peer in Wien

Wie in [betrieb.md](betrieb.md#neuer-peer), mit diesen Unterschieden:

- Ports ab 42203.
- In `/etc/nftables-dn42.nft` den Namen in den Sets `peers` und `tunnels` eintragen.
- Statusseite und Grafana kennen Wien noch nicht.

## DNS

NSD antwortet als `ns2.t0biii.dn42` und holt die Zonen per AXFR von `ns1` auf Router 1.
Änderungen also nur [dort](dns.md#namen-ändern) machen. `ns1` gibt die Zonen nur an
`fd5d:e0ef:e7e3::54` heraus (`provide-xfr`).

`ns1` meldet Änderungen nicht (kein NOTIFY). Wien fragt deshalb stündlich nach
(`max-refresh-time`). Sofort holen und prüfen:

```sh
sudo nsd-control force_transfer
sudo nsd-control zonestatus
dig @fd5d:e0ef:e7e3::54 t0biii.dn42 SOA
```
