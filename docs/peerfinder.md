# Peerfinder-Agent

Der Agent misst Laufzeiten für den [dn42 Peer Finder](https://peerfinder.dn42.dev/#/discover).
Er nimmt auf TCP-Port 9000 nur Anfragen an, die mit dem Secret Key des Nodes signiert sind,
und führt dann `ping` zur angefragten IP-Adresse aus. Andere Befehle außer der
Versionsabfrage kennt er nicht.

Er läuft als Container `dn42peerfinder` in `/opt/docker-peerfinder`
([Configs](../configs/docker-peerfinder)), als eigener Benutzer (UID 10103) ohne
Capabilities und mit schreibgeschütztem Dateisystem. Das Host-Netz ist nötig, damit die
Pings mit der dn42-Adresse des Routers hinausgehen.

## Einrichten

1. Auf der Peerfinder-Seite den Node registrieren. Die Node ID muss der ID in der
   Network list entsprechen, der Endpoint ist `<hostname>:9000`.
2. Als root, mit dem Secret Key in `/root/peerfinder.key`:

   ```sh
   cp -r configs/docker-peerfinder /opt/
   cd /opt/docker-peerfinder
   install -o root -g 10103 -m 640 /root/peerfinder.key secret.key
   docker compose up -d --build
   docker logs dn42peerfinder      # "listening on port 9000"
   ```

3. Auf der Seite den Verbindungstest starten. Klappt er, `/root/peerfinder.key` löschen.

`secret.key` gehört nicht ins Repo, `.gitignore` fängt `*.key` ab.

## Aktualisieren

Das `Dockerfile` prüft die SHA-256-Summe des Agents. Ändert der Peerfinder das Skript,
bricht der Bau ab. Dann die neue Fassung lesen, die Summe anpassen und
`docker compose up -d --build` ausführen.

## Docker in Wien

Docker kommt aus Debian (`docker.io docker-cli docker-compose docker-buildx`). Vor der
Installation muss [daemon.json](../configs/t0biii-dn42-02/docker/daemon.json) in
`/etc/docker/` liegen. Sie schaltet Bridge, iptables-Regeln und Forwarding-Änderungen ab,
damit Docker Firewall und Routing nicht anfasst. Container laufen dort deshalb nur mit
`network_mode: host`. Diese Datei nicht auf Router 1 verwenden, dort brauchen andere
Container die Docker-Netze.

## Entfernen

```sh
cd /opt/docker-peerfinder && docker compose down --rmi local
rm -r /opt/docker-peerfinder
```
