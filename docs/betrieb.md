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

1. `/etc/wireguard/<name>.conf` anlegen, Rechte `600`. `Table = off` muss gesetzt
   sein, damit WireGuard keine eigenen Routen setzt
   ([dn42-Wiki](https://wiki.dn42.dev/howto/wireguard)).
2. `systemctl enable --now wg-quick@<name>` und Handshake prüfen.
3. BGP-Session in BIRD ergänzen, mit `bird -p` prüfen, mit `birdc configure` laden.
4. `birdc show protocols all <session>` ansehen.

## ROA-Daten

```sh
cd /opt/docker-rpki && docker compose ps
docker logs --tail 20 dn42rpki
birdc show protocols                 # RPKI-Protokoll "Established"?
```
