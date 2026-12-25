# Betrieb

Die Befehle brauchen root.

## Zustand prüfen

```sh
ip -br link show type wireguard      # Tunnel vorhanden?
wg show all latest-handshakes        # Handshake jünger als etwa 3 Minuten?
birdc show protocols                 # BGP-Sessions "Established"?
birdc show route count
ip route show proto bird | head      # Routen im Kernel?
ip -6 route show proto bird | head
```

Alles auf einmal, mit geschwärzten Secrets:

```sh
bash scripts/dn42-snapshot.sh > ~/dn42-snapshot.txt
```

## Tunnel und Reboot

Ein mit `wg-quick up <name>` gestarteter Tunnel ist nach einem Reboot weg.
Dauerhaft wird er so:

```sh
systemctl enable --now wg-quick@<name>
```

Nach jedem Reboot die Prüfbefehle oben einmal durchgehen.

## Neuer Peer

Am einfachsten über die [Verwaltungsoberfläche](verwaltung.md). Von Hand:

1. `/etc/wireguard/<name>.conf` nach
   [Vorlage](../configs/wireguard/peer.conf.example) anlegen, Rechte `600`, eigener
   `ListenPort` (nächster freier: 42203). `Table = off` muss gesetzt sein, damit
   WireGuard keine eigenen Routen setzt ([dn42-Wiki](https://wiki.dn42.dev/howto/wireguard)).
2. `<name>` in `/etc/nftables-dn42.nft` bei `PEERS` und `TUNNELS` ergänzen, dann
   `systemctl restart dn42-firewall`.
3. `systemctl enable --now wg-quick@<name>` und Handshake prüfen.
4. `/etc/bird/peers/<name>.conf` nach dem Muster von
   [sidereal.conf](../configs/bird/peers/sidereal.conf) anlegen. Für IPv6 die
   `_v6`-Filter verwenden. Mit `bird -p` prüfen, mit `birdc configure` laden.
5. `birdc show protocols all <name>` ansehen.
6. Peer in `/opt/docker-status/peers.json` ergänzen ([Statusseite](statusseite.md)).
7. Dateien ohne Schlüssel ins Repo übernehmen.

## ROA-Daten

```sh
cd /opt/docker-rpki && docker compose ps
docker logs --tail 20 dn42rpki
birdc show protocols                 # RPKI-Protokoll "Established"?
```
