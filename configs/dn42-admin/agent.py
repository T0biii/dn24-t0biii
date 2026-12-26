#!/usr/bin/python3 -I
"""Verwaltungs-Agent für einen dn42-Router, läuft als root.

Liest genau eine JSON-Anfrage von stdin und schreibt eine JSON-Antwort nach stdout. Auf
Router 1 startet ihn systemd über einen Unix-Socket, in Wien ein fester SSH-Befehl.
Er kennt nur die Aktionen in ACTIONS und nimmt nie fertige Configs oder Befehle entgegen,
sondern einzelne, geprüfte Werte. Schlüssel gibt er nie aus.

Jede Änderung wird zuerst an einer Kopie geprüft, dann gesichert und übernommen. Geht dabei
etwas schief, stellt er den alten Stand wieder her.
"""
import base64
import datetime
import difflib
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

CONFIG = "/etc/dn42-admin/agent.json"
MAX_REQUEST = 64 * 1024
KEEP_BACKUPS = 200
ALLOWED_IPS = "10.0.0.0/8, 172.20.0.0/14, 172.31.0.0/16, fd00::/8, fe80::/64"
# Obergrenzen in ms nach https://dn42.dev/howto/BGP-communities
LATENCY = [2.7, 7.3, 20, 55, 148, 403, 1097, 2981]
RECORD_TYPES = ("A", "AAAA", "CNAME", "TXT", "MX", "SRV", "PTR", "NS", "CAA")


class Fail(Exception):
    """Fehler, dessen Text der Benutzer sehen soll."""


def run(*cmd, data=None, check=True, timeout=30):
    try:
        p = subprocess.run(cmd, input=data, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Fail(f"{cmd[0]}: keine Antwort nach {timeout} s")
    except FileNotFoundError:
        raise Fail(f"{cmd[0]} ist nicht installiert")
    if check and p.returncode:
        raise Fail(f"{os.path.basename(cmd[0])}: " + mask((p.stderr + p.stdout).strip())[-1500:])
    return p.stdout


def mask(text):
    """Schwärzt Schlüssel und Passwörter, öffentliche Schlüssel bleiben lesbar."""
    out = []
    for line in text.split("\n"):
        if not re.match(r"[-+ ]?\s*PublicKey\s*=", line):
            line = re.sub(r"[A-Za-z0-9+/]{43}=", "<geschwärzt>", line)
        line = re.sub(r'(\bpassword\s+)"[^"]*"', r'\1"<geschwärzt>"', line)
        line = re.sub(r"((?:PrivateKey|PresharedKey)\s*=\s*).*", r"\1<geschwärzt>", line)
        out.append(line)
    return "\n".join(out)


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def digest(text):
    return None if text is None else hashlib.sha256(text.encode()).hexdigest()


def state_digest(cfg, path, text):
    """Wie digest, aber ohne die Seriennummer einer Zone: Sie steigt auch beim Zurücknehmen."""
    if text and any(z["file"] == path for z in cfg.get("dns", {}).get("zones", [])):
        text = re.sub(r"\b\d{10}\b", "SERIAL", text, count=1)
    return digest(text)


# --- Eingaben prüfen ---------------------------------------------------------------------

def v_name(v):
    if not isinstance(v, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,14}", v) \
            or v.lower() in ("all", "default", "interfaces"):
        raise Fail("Name: 1 bis 15 Zeichen, nur Buchstaben, Ziffern und Bindestrich, vorne ein Buchstabe")
    return v


def v_int(v, low, high, label):
    if isinstance(v, str) and re.fullmatch(r"[0-9]{1,10}", v):
        v = int(v)
    if type(v) is not int or not low <= v <= high:
        raise Fail(f"{label}: Zahl von {low} bis {high} erwartet")
    return v


def v_key(v, label):
    v = v.strip() if isinstance(v, str) else ""
    try:
        ok = re.fullmatch(r"[A-Za-z0-9+/]{43}=", v) and len(base64.b64decode(v, validate=True)) == 32
    except ValueError:
        ok = False
    if not ok:
        raise Fail(f"{label}: kein gültiger WireGuard-Schlüssel (44 Zeichen, endet mit =)")
    return v


def v_linklocal(v):
    try:
        a = ipaddress.IPv6Address(v.strip().split("/")[0])
    except (ValueError, AttributeError):
        raise Fail("Link-Local-Adresse der Gegenseite: IPv6-Adresse erwartet")
    if a not in ipaddress.ip_network("fe80::/64") or a.scope_id:
        raise Fail("Link-Local-Adresse der Gegenseite muss in fe80::/64 liegen")
    return str(a)


def v_endpoint(v):
    v = v.strip() if isinstance(v, str) else ""
    if not v:
        return None
    m = re.fullmatch(r"\[([0-9A-Fa-f:.]+)\]:([0-9]{1,5})|([A-Za-z0-9.-]{1,253}):([0-9]{1,5})", v)
    if not m or not 1 <= int(m[2] or m[4]) <= 65535:
        raise Fail("Endpoint: host:port oder [IPv6]:port erwartet")
    try:
        if m[1]:
            ipaddress.IPv6Address(m[1])
    except ValueError:
        raise Fail("Endpoint: ungültige IPv6-Adresse")
    if m[3] and not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?", m[3]):
        raise Fail("Endpoint: ungültiger Hostname")
    if m[3]:
        try:  # sonst wartet wg-quick lange und scheitert erst beim Übernehmen
            socket.getaddrinfo(m[3], None)
        except (OSError, UnicodeError):
            raise Fail(f"Endpoint: {m[3]} lässt sich nicht auflösen")
    return v


def v_text(v, label):
    v = v.strip() if isinstance(v, str) else ""
    if not 1 <= len(v) <= 60 or not v.isprintable():
        raise Fail(f"{label}: 1 bis 60 Zeichen")
    return v


# --- Änderungen übernehmen ---------------------------------------------------------------

class Change:
    """Neue Dateiinhalte (None = löschen) mit Vorschau, Prüfung, Sicherung und Rückweg."""

    def __init__(self, cfg, title):
        self.cfg, self.title, self.new, self.old = cfg, title, {}, {}
        self.was_on = {}

    def put(self, path, text):
        if path not in self.old:
            self.old[path] = read(path)
        self.new[path] = text

    def get(self, path):
        return self.new[path] if path in self.new else read(path)

    def paths(self):
        return [p for p in self.new if self.new[p] != self.old[p]]

    def base(self):
        """Kennung des Ausgangsstands, damit zwischen Vorschau und Übernehmen nichts dazwischenkommt."""
        return digest(json.dumps([[p, digest(self.old[p])] for p in sorted(self.new)]))

    def iface(self, path):
        if os.path.dirname(path) == self.cfg["wg_dir"] and path.endswith(".conf"):
            return os.path.basename(path)[:-5]
        return None

    def ifaces(self):
        """Betroffene Tunnel, auch wenn sich nur Schlüssel oder PSK ändert."""
        names = set()
        for p in self.paths():
            if os.path.dirname(p) == self.cfg["wg_dir"]:
                name = os.path.basename(p).rsplit(".", 1)[0]
                if self.get(f"{self.cfg['wg_dir']}/{name}.conf") is not None or self.iface(p):
                    names.add(name)
        return sorted(names)

    def diff(self):
        out = []
        for p in self.paths():
            if p.endswith((".key", ".psk")):
                out.append(f"{p}: " + ("wird gelöscht" if self.new[p] is None else "wird geschrieben (Inhalt geheim)"))
                continue
            old, new = (mask(t or "").splitlines() for t in (self.old[p], self.new[p]))
            lines = list(difflib.unified_diff(old, new, p if self.old[p] is not None else "(neu)",
                                              p if self.new[p] is not None else "(gelöscht)", lineterm="", n=2))
            out.append("\n".join(lines) or f"{p}: nur geheime Werte geändert")
        return "\n\n".join(out)

    def touches(self, key):
        d = self.cfg.get(key)
        return bool(d) and any(p == d or p.startswith(d + "/") for p in self.paths())

    def validate(self):
        cfg = self.cfg
        with tempfile.TemporaryDirectory(prefix="dn42-admin-") as tmp:
            if self.touches("bird_dir"):
                stage = tmp + "/bird"
                shutil.copytree(cfg["bird_dir"], stage)
                for p in self.paths():
                    if p.startswith(cfg["bird_dir"] + "/"):
                        target = stage + p[len(cfg["bird_dir"]):]
                        if self.new[p] is None:
                            os.unlink(target)
                        else:
                            with open(target, "w", encoding="utf-8") as f:
                                f.write(self.new[p])
                for root, _, files in os.walk(stage):
                    for name in files:
                        text = read(os.path.join(root, name))
                        with open(os.path.join(root, name), "w", encoding="utf-8") as f:
                            f.write(text.replace(cfg["bird_dir"] + "/", stage + "/"))
                run("bird", "-p", "-c", stage + "/bird.conf")
            if self.touches("nft_file"):
                with open(tmp + "/dn42.nft", "w", encoding="utf-8") as f:
                    f.write(self.new[cfg["nft_file"]])
                run("nft", "-c", "-f", tmp + "/dn42.nft")
            for p in self.paths():
                if self.iface(p) and self.new[p] is not None:
                    staged = f"{tmp}/{self.iface(p)}.conf"
                    with open(staged, "w", encoding="utf-8", opener=lambda a, b: os.open(a, b, 0o600)) as f:
                        f.write(self.new[p])
                    run("wg-quick", "strip", staged)
        for z in cfg.get("dns", {}).get("zones", []):
            if z["file"] in self.paths():
                run(*cfg["dns"]["checkzone"], z["name"], "-", data=self.new[z["file"]])

        local = cfg.get("dns", {}).get("local_file")
        if local in self.paths():
            run(*cfg["dns"]["local_check"], data=self.new[local])

    def _write(self, path, text):
        if text is None:
            if os.path.exists(path):
                os.unlink(path)
            return
        directory = os.path.dirname(path)
        if os.path.exists(path):
            st = os.stat(path)
            mode, uid, gid = st.st_mode & 0o777, st.st_uid, st.st_gid
        elif directory == self.cfg["wg_dir"] or directory == self.cfg["state_dir"]:
            mode, uid, gid = 0o600, 0, 0
        else:
            st = os.stat(directory)
            # Der Dienst bird muss die Datei lesen können, Geheimes steht nur im WireGuard-Ordner
            mode, uid, gid = 0o644, st.st_uid, st.st_gid
        # Punkt am Anfang: "include peers/*" in BIRD übergeht solche Dateien
        fd, tmp = tempfile.mkstemp(prefix=".dn42-admin-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                os.fchmod(fd, mode)
                os.fchown(fd, uid, gid)
                f.flush()
                os.fsync(fd)
            os.replace(tmp, path)
        except BaseException:
            os.unlink(tmp)
            raise

    def _activate(self, old, new, names):
        """Schreibt die Dateien und lädt genau die Dienste neu, die betroffen sind."""
        cfg = self.cfg
        for n in names:  # vor dem Schreiben, wg-quick braucht zum Abbauen die alte Config
            run("systemctl", "stop", f"wg-quick@{n}", check=False)
            if os.path.exists(f"/sys/class/net/{n}"):
                run("ip", "link", "del", n)
            if new.get(f"{cfg['wg_dir']}/{n}.conf", "") is None:
                run("systemctl", "disable", f"wg-quick@{n}", check=False)
        for p in new:
            self._write(p, new[p])
        if self.touches("nft_file"):
            run("nft", "-f", cfg["nft_file"])  # ersetzt die Tabelle in einem Schritt
        for n in names:
            path = f"{cfg['wg_dir']}/{n}.conf"
            if os.path.exists(path) and self.was_on.get(n, True):
                run("systemctl", "enable", f"wg-quick@{n}")
                run("systemctl", "start", f"wg-quick@{n}")
        if self.touches("bird_dir"):
            bird_configure()
        if any(z["file"] in new for z in cfg.get("dns", {}).get("zones", [])):
            run(*cfg["dns"]["reload"])
        if cfg.get("dns", {}).get("local_file") in new:
            run(*cfg["dns"]["local_reload"])

    def apply(self):
        if not self.paths():
            raise Fail("Keine Änderung")
        self.validate()
        names = self.ifaces()
        for n in names:
            if os.path.exists(f"{self.cfg['wg_dir']}/{n}.conf"):
                self.was_on[n] = unit_on(n)
        old = {p: self.old[p] for p in self.paths()}
        new = {p: self.new[p] for p in self.paths()}
        backup = self._backup(old, new)
        try:
            self._activate(old, new, names)
        except Exception as e:
            try:
                self._activate(new, old, names)
            except Exception as e2:
                raise Fail(f"{e}\n\nAuch das Zurücksetzen ist fehlgeschlagen: {e2}\nSicherung: {backup}")
            shutil.rmtree(backup)
            raise Fail(f"{e}\n\nDer alte Stand ist wiederhergestellt.")
        return os.path.basename(backup)

    def _backup(self, old, new):
        root = self.cfg["backup_dir"]
        os.makedirs(root, mode=0o700, exist_ok=True)
        path = f"{root}/{datetime.datetime.now():%Y%m%d-%H%M%S-%f}"
        os.mkdir(path, 0o700)
        meta = {"time": int(time.time()), "title": self.title, "was_on": self.was_on,
                "files": [{"path": p, "before": old[p], "after": state_digest(self.cfg, p, new[p])} for p in old]}
        with open(path + "/change.json", "w", encoding="utf-8", opener=lambda a, b: os.open(a, b, 0o600)) as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        for stale in sorted(os.listdir(root))[:-KEEP_BACKUPS]:
            shutil.rmtree(f"{root}/{stale}")
        return path


def finish(change, req, **extra):
    """Vorschau oder Übernahme, je nach Anfrage."""
    if not change.paths():
        raise Fail("Keine Änderung")
    if not req.get("apply"):
        change.validate()
        return {"preview": change.diff(), "base": change.base(), "title": change.title}
    if req.get("base") != change.base():
        raise Fail("Die Dateien haben sich seit der Vorschau geändert. Bitte die Vorschau neu öffnen.")
    return {"done": change.title, "backup": change.apply(), **extra}


# --- Zustand lesen -----------------------------------------------------------------------

def unit_on(name):
    return run("systemctl", "is-enabled", f"wg-quick@{name}", check=False).strip() == "enabled" \
        or os.path.exists(f"/sys/class/net/{name}")


def birdc(*args, readonly=True):
    return run("birdc", *(["-r"] if readonly else []), *args)


def bird_configure():
    out = birdc("configure", readonly=False)
    if not re.search(r"^(\d+[- ])?Reconfigur(ed|ation in progress)", out, re.M):
        raise Fail("BIRD hat die Config nicht übernommen:\n" + mask(out))


def bird_protocols():
    protos, cur, chan = {}, None, None
    for line in birdc("show", "protocols", "all").splitlines():
        m = re.match(r"(\S+)\s+(\S+)\s+(\S+)\s+(up|down|start|stop|flush)\s+(\S+(?: \d\d:\d\d:\S+)?)\s*(.*)", line)
        if m and not line[0].isspace():
            cur = protos[m[1]] = {"type": m[2], "state": m[4], "since": m[5], "info": m[6].strip(), "routes": {}}
            chan = None
        elif cur is not None:
            if m := re.match(r"\s+Channel (\S+)", line):
                chan = m[1]
            elif chan and (m := re.match(r"\s+Routes:\s+(\d+) imported.*?(\d+) exported", line)):
                cur["routes"][chan] = {"in": int(m[1]), "out": int(m[2])}
            elif m := re.match(r"\s+Last error:\s+(.*)", line):
                cur["error"] = m[1]
    return protos


def wg_live():
    live = {}
    for field in ("public-key", "latest-handshakes", "transfer", "endpoints"):
        for line in run("wg", "show", "all", field).splitlines():
            part = line.split("\t")
            d = live.setdefault(part[0], {})
            if field == "public-key":
                d["public_key"] = part[1]
            elif field == "latest-handshakes":
                d["handshake"] = max(int(part[2]), d.get("handshake", 0))
            elif field == "transfer":
                d["rx"], d["tx"] = d.get("rx", 0) + int(part[2]), d.get("tx", 0) + int(part[3])
            elif part[2] != "(none)":
                d["endpoint_now"] = part[2]
    return live


def wg_get(text, section, key):
    cur = None
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if m := re.fullmatch(r"\[(\w+)\]", line):
            cur = m[1].lower()
        elif cur == section.lower() and (m := re.match(r"(\w+)\s*=\s*(.*)", line)) and m[1].lower() == key.lower():
            return m[2].strip()
    return None


def wg_set(text, section, key, value):
    """Ersetzt, ergänzt oder entfernt (None) einen Wert und lässt alle anderen Zeilen, wie sie sind."""
    out, cur, head, done = [], None, None, False
    for line in text.splitlines():
        if m := re.fullmatch(r"\s*\[(\w+)\]\s*(#.*)?", line):
            cur = m[1].lower()
            out.append(line)
            if cur == section.lower():
                head = len(out)
            continue
        if cur == section.lower() and re.match(rf"\s*{key}\s*=", line, re.I):
            if value is not None and not done:
                out.append(f"{key} = {value}")
                done = True
            continue
        out.append(line)
    if value is not None and not done:
        if head is None:
            raise Fail(f"Abschnitt [{section}] fehlt in der WireGuard-Config")
        out.insert(head, f"{key} = {value}")
    return "\n".join(out) + "\n"


NEIGHBOR = re.compile(r"(\bneighbor\s+)([0-9A-Fa-f:.]+)(\s*%\s*\S+)?(\s+as\s+)(\d+)")
FILTER = re.compile(r"(dn42_(?:import|export)_filter(?:_v6)?\()\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(\))")


def bird_files(cfg):
    d = cfg["bird_dir"] + "/peers"
    return {f"{d}/{n}": read(f"{d}/{n}") for n in sorted(os.listdir(d)) if not n.startswith(".")}


def bird_peer(files, name):
    """BIRD-Datei zum Interface, nur wenn sie eindeutig und einfach genug zum Ändern ist."""
    for path, text in files.items():
        if re.search(rf'\binterface\s+"{re.escape(name)}"', text) or \
                re.search(rf"\bneighbor\s+\S+\s*%\s*'?{re.escape(name)}\b", text):
            protos = re.findall(r"^\s*protocol\s+bgp\s+(\w+)", text, re.M)
            n = NEIGHBOR.search(text)
            f = {m[1:4] for m in ((x[0], x[1], x[2], x[3]) for x in FILTER.findall(text))}
            d = {"path": path, "protocols": protos, "editable": len(protos) == 1 and bool(n)}
            if n:
                d.update(neighbor=n[2], asn=int(n[5]))
            if len(f) == 1:
                d["latency"], d["bandwidth"], d["crypto"] = map(int, f.pop())
            return d
    return None


def nft_sets(cfg, text):
    """Fundstellen der Interface-Listen, die Peers enthalten müssen."""
    found = []
    for pattern in cfg["nft_lists"]:
        m = re.search(pattern, text, re.S)
        if not m:
            raise Fail("Firewall-Datei hat nicht den erwarteten Aufbau")
        found.append(m)
    return found


def nft_edit(cfg, text, name, present):
    for m in reversed(sorted(nft_sets(cfg, text), key=lambda m: m.start())):
        items = [i.strip() for i in m["items"].split(",") if i.strip()]
        items = [i for i in items if i != f'"{name}"'] + ([f'"{name}"'] if present else [])
        text = text[:m.start("items")] + " " + ", ".join(items) + " " + text[m.end("items"):]
    # Eine leere Liste lehnt nft ab. Auskommentiert bleibt die Stelle für den nächsten Peer erhalten
    text = re.sub(r"^(\s*)# (elements = \{ *[^\s}])", r"\1\2", text, flags=re.M)
    return re.sub(r"^(\s*)(elements = \{\s*\})", r"\1# \2", text, flags=re.M)


def drafts(cfg):
    return json.loads(read(cfg["state_dir"] + "/drafts.json") or "{}")


def used_ports(cfg):
    ports = {int(d["port"]) for d in drafts(cfg).values()} | set(cfg.get("reserved_ports", []))
    for n in os.listdir(cfg["wg_dir"]):
        if n.endswith(".conf") and (p := wg_get(read(f"{cfg['wg_dir']}/{n}"), "Interface", "ListenPort")):
            ports.add(int(p))
    return ports


def next_port(cfg):
    low, high = cfg["port_range"]
    used = used_ports(cfg)
    for p in range(low, high + 1):
        if p not in used:
            return p
    raise Fail("Kein freier Port im eingestellten Bereich")


def check_port(cfg, v, own=None):
    p = v_int(v, 1024, 65535, "Port")
    if p != own and p in used_ports(cfg):
        raise Fail(f"Port {p} ist schon vergeben oder reserviert")
    if p != own:
        # Auch Ports anderer Dienste
        if re.search(rf":{p}\s", run("ss", "-Hlnu", check=False)):
            raise Fail(f"Port {p} ist auf dem Router schon in Benutzung")
    return p


def status_entries(cfg):
    return json.loads(read(cfg["status_file"]) or '{"peers": []}')


def fmt_json(o, indent=0, in_list=False):
    """Wie peers.json von Hand geschrieben ist: ein Eintrag je Zeile."""
    pad = "  " * (indent + 1)
    if isinstance(o, dict) and o and not (in_list and not any(isinstance(v, dict) or (
            isinstance(v, list) and any(isinstance(x, dict) for x in v)) for v in o.values())):
        return "{\n" + ",\n".join(f"{pad}{json.dumps(k)}: {fmt_json(v, indent + 1)}" for k, v in o.items()) \
            + "\n" + "  " * indent + "}"
    if isinstance(o, list) and any(isinstance(x, dict) for x in o):
        return "[\n" + ",\n".join(pad + fmt_json(x, indent + 1, True) for x in o) + "\n" + "  " * indent + "]"
    return json.dumps(o, ensure_ascii=False)


def list_peers(cfg):
    live, protos, files = wg_live(), bird_protocols(), bird_files(cfg)
    listed = {p.get("interface"): p for p in status_entries(cfg)["peers"]}
    nft = [m["items"] for m in nft_sets(cfg, read(cfg["nft_file"]))]
    peers, now = [], time.time()
    for file in sorted(os.listdir(cfg["wg_dir"]), key=str.lower):
        if not file.endswith(".conf"):
            continue
        name = file[:-5]
        text, lv = read(f"{cfg['wg_dir']}/{file}"), live.get(name, {})
        peer = {"name": name, "internal": name in cfg["protected"], "up": name in live,
                "port": wg_get(text, "Interface", "ListenPort"), "mtu": wg_get(text, "Interface", "MTU"),
                "peer_key": wg_get(text, "Peer", "PublicKey"), "endpoint": wg_get(text, "Peer", "Endpoint"),
                "keepalive": wg_get(text, "Peer", "PersistentKeepalive"),
                "psk": bool(wg_get(text, "Peer", "PresharedKey")) or "preshared-key" in text, **lv}
        peer["enabled"] = run("systemctl", "is-enabled", f"wg-quick@{name}", check=False).strip() == "enabled"
        hs = lv.get("handshake", 0)
        peer["handshake_age"] = int(now - hs) if hs else None
        checks = [("Tunnel aktiv", peer["up"]), ("Start nach Reboot", peer["enabled"]),
                  ("Handshake jünger als 3 Minuten", bool(hs) and now - hs < 180)]
        if not peer["internal"]:
            b = bird_peer(files, name)
            peer["bird"] = {k: v for k, v in b.items() if k != "path"} if b else None
            sessions = [dict(protos.get(p, {"state": "fehlt", "info": ""}), name=p) for p in (b or {}).get("protocols", [])]
            peer["sessions"] = sessions
            s = listed.get(name, {})
            peer["title"], peer["location"] = s.get("name", name), s.get("location", "")
            checks += [("BGP Established", bool(sessions) and all(s["info"].startswith("Established") for s in sessions)),
                       ("In der Firewall eingetragen", all(f'"{name}"' in i for i in nft)),
                       ("Table = off", (wg_get(text, "Interface", "Table") or "").lower() == "off"),
                       ("Dateirechte 600", os.stat(f"{cfg['wg_dir']}/{file}").st_mode & 0o077 == 0),
                       ("Auf der Statusseite eingetragen", name in listed)]
        peer["checks"] = [{"label": a, "ok": bool(b)} for a, b in checks]
        peers.append(peer)
    return peers, protos


# --- Aktionen ----------------------------------------------------------------------------

def a_status(cfg, req):
    peers, protos = list_peers(cfg)
    low, high = cfg["port_range"]
    return {"router": cfg["router"], "location": cfg["location"], "peers": peers,
            "drafts": [{"name": n, **d} for n, d in drafts(cfg).items()],
            "protocols": [dict(p, name=n) for n, p in protos.items() if p["type"] in ("BGP", "RPKI")],
            "own": {"asn": cfg["asn"], "host": cfg["endpoint_host"], "linklocal": cfg["linklocal"]},
            "next_port": next_port(cfg)}


def a_draft(cfg, req):
    """Schlüssel und Port vorab, viele Peers wollen sie sehen, bevor sie ihre eigenen Daten nennen."""
    name = new_name(cfg, req.get("name"))
    port = check_port(cfg, req.get("port") or next_port(cfg))
    private = run("wg", "genkey").strip()
    entry = {"port": port, "public_key": run("wg", "pubkey", data=private).strip()}
    c = Change(cfg, f"{name}: Schlüssel vorbereitet")
    c.put(f"{cfg['wg_dir']}/{name}.key", private + "\n")
    c.put(cfg["state_dir"] + "/drafts.json", json.dumps({**drafts(cfg), name: entry}, indent=1) + "\n")
    c.apply()
    return {"done": c.title, "name": name, **entry}


def a_draft_delete(cfg, req):
    name, d = v_name(req.get("name")), drafts(cfg)
    if name not in d:
        raise Fail("Keine Vorbereitung mit diesem Namen")
    del d[name]
    c = Change(cfg, f"{name}: Vorbereitung verworfen")
    c.put(f"{cfg['wg_dir']}/{name}.key", None)
    c.put(cfg["state_dir"] + "/drafts.json", json.dumps(d, indent=1) + "\n")
    return finish(c, req)


def new_name(cfg, v):
    name = v_name(v)
    lower = {n.rsplit(".", 1)[0].lower() for n in os.listdir(cfg["wg_dir"])}
    if name.lower() in lower or name in cfg["protected"] or os.path.exists(f"/sys/class/net/{name}"):
        raise Fail(f"{name} gibt es schon")
    return name


def bgp_values(req, old=None):
    old = old or {}
    return (v_int(req.get("latency", old.get("latency", 3)), 1, 9, "Latenzklasse"),
            v_int(req.get("bandwidth", old.get("bandwidth", 24)), 21, 29, "Bandbreitenklasse"),
            v_int(req.get("crypto", old.get("crypto", 33)), 31, 34, "Verschlüsselungsklasse"))


def bird_text(proto, name, neighbor, asn, values):
    v = ",".join(map(str, values))
    fam = lambda f, s, nh: (f"    {f} {{\n        import where dn42_import_filter{s}({v});\n"
                            f"        export where dn42_export_filter{s}({v});\n"
                            f"        extended next hop {nh};\n    }};\n")
    return (f"protocol bgp {proto} from dnpeers {{\n    neighbor {neighbor} as {asn};\n"
            f'    interface "{name}";\n' + fam("ipv4", "", "on") + fam("ipv6", "_v6", "off") + "}\n")


def a_peer_add(cfg, req):
    draft = drafts(cfg).get(req.get("name"))
    name = v_name(req.get("name")) if draft else new_name(cfg, req.get("name"))
    wg = f"{cfg['wg_dir']}/{name}"
    if read(wg + ".conf") is not None:
        raise Fail(f"{name} gibt es schon")
    port = draft["port"] if draft else check_port(cfg, req.get("port") or next_port(cfg))
    key, psk = v_key(req.get("peer_key"), "Öffentlicher Schlüssel"), req.get("psk") or None
    if psk:
        psk = v_key(psk, "Preshared Key")
    neighbor = v_linklocal(req.get("neighbor"))
    if ipaddress.ip_address(neighbor) == ipaddress.ip_address(cfg["linklocal"]):
        raise Fail("Die Link-Local-Adresse der Gegenseite ist unsere eigene")
    asn = v_int(req.get("asn"), 1, 4294967295, "ASN")
    if asn == cfg["asn"]:
        raise Fail("Das ist die eigene ASN")
    endpoint = v_endpoint(req.get("endpoint"))
    mtu = v_int(req.get("mtu") or 1420, 1280, 1500, "MTU")
    title, location = v_text(req.get("title") or name, "Anzeigename"), v_text(req.get("location"), "Standort")
    values = bgp_values(req)

    c = Change(cfg, f"{name}: Peer angelegt")
    conf = ["[Interface]", f"ListenPort = {port}", "Table = off", f"MTU = {mtu}",
            f"PostUp = wg set %i private-key {cfg['wg_dir']}/%i.key"
            + (f" peer {key} preshared-key {cfg['wg_dir']}/%i.psk" if psk else ""),
            f"PostUp = ip address add dev %i {cfg['linklocal']}/128 peer {neighbor}",
            "PostUp = sysctl -w net.ipv6.conf.%i.autoconf=0", "", "[Peer]", f"PublicKey = {key}"]
    if endpoint:
        conf += [f"Endpoint = {endpoint}", "PersistentKeepalive = 25"]
    c.put(wg + ".conf", "\n".join(conf + [f"AllowedIPs = {ALLOWED_IPS}"]) + "\n")
    if draft:
        c.put(cfg["state_dir"] + "/drafts.json",
              json.dumps({n: d for n, d in drafts(cfg).items() if n != name}, indent=1) + "\n")
    else:
        c.put(wg + ".key", run("wg", "genkey").strip() + "\n")
    if psk:
        c.put(wg + ".psk", psk + "\n")
    c.put(cfg["nft_file"], nft_edit(cfg, read(cfg["nft_file"]), name, True))
    proto = name.replace("-", "_")
    if any(re.search(rf"^\s*protocol\s+\w+\s+{proto}\b", t, re.M | re.I) for t in bird_files(cfg).values()):
        raise Fail(f"In BIRD gibt es schon ein Protokoll {proto}")
    c.put(f"{cfg['bird_dir']}/peers/{name}.conf", bird_text(proto, name, neighbor, asn, values))
    entries = status_entries(cfg)
    entries["peers"] = [p for p in entries["peers"] if p.get("interface") != name] + [
        {"name": title, "location": location, "asn": asn, "protocols": [proto], "interface": name, "expected": True}]
    c.put(cfg["status_file"], fmt_json(entries) + "\n")
    return finish(c, req)


def existing(cfg, req):
    name = v_name(req.get("name"))
    if name in cfg["protected"]:
        raise Fail(f"{name} ist ein eigener Tunnel und hier gesperrt")
    if (text := read(f"{cfg['wg_dir']}/{name}.conf")) is None:
        raise Fail(f"{name} gibt es nicht")
    return name, text


def a_peer_edit(cfg, req):
    """Ändert nur die mitgeschickten Felder, von Hand ergänzte Zeilen bleiben stehen."""
    name, text = existing(cfg, req)
    c, wg = Change(cfg, f"{name}: Peer geändert"), f"{cfg['wg_dir']}/{name}"
    if "peer_key" in req:
        old, new = wg_get(text, "Peer", "PublicKey"), v_key(req["peer_key"], "Öffentlicher Schlüssel")
        if not old:
            raise Fail("Die Config hat keinen PublicKey, bitte von Hand prüfen")
        text = text.replace(old, new)  # steht mit PSK auch in PostUp
    if "endpoint" in req:
        text = wg_set(text, "Peer", "Endpoint", v_endpoint(req["endpoint"]))
    if "keepalive" in req:
        k = v_int(req["keepalive"] or 0, 0, 65535, "Keepalive")
        text = wg_set(text, "Peer", "PersistentKeepalive", k or None)
    if "port" in req:
        own = wg_get(text, "Interface", "ListenPort")
        text = wg_set(text, "Interface", "ListenPort", check_port(cfg, req["port"], own and int(own)))
    if "mtu" in req:
        text = wg_set(text, "Interface", "MTU", v_int(req["mtu"], 1280, 1500, "MTU"))
    if "psk" in req:
        psk = v_key(req["psk"], "Preshared Key") if req["psk"] else None
        in_file = re.search(r" peer \S+ preshared-key (\S+)", text)
        if in_file:
            path = in_file[1].replace("%i", name)
            if path != wg + ".psk":
                raise Fail("Der Preshared Key liegt an einem unerwarteten Ort, bitte von Hand ändern")
            c.put(path, psk and psk + "\n")
            if not psk:
                text = text.replace(in_file[0], "")
        else:
            text = wg_set(text, "Peer", "PresharedKey", psk)

    files = bird_files(cfg)
    b = bird_peer(files, name)
    if {"neighbor", "asn", "latency", "bandwidth", "crypto"} & set(req):
        if not b or not b["editable"]:
            raise Fail("Die BIRD-Datei dieses Peers hat einen eigenen Aufbau, BGP-Werte bitte von Hand ändern")
        bt = files[b["path"]]
        ll = v_linklocal(req["neighbor"]) if "neighbor" in req else b["neighbor"]
        asn = v_int(req.get("asn", b["asn"]), 1, 4294967295, "ASN")
        bt = NEIGHBOR.sub(lambda m: f"{m[1]}{ll}{m[3] or ''}{m[4]}{asn}", bt)
        if ll != b["neighbor"]:
            text = re.sub(rf"(\bpeer\s+){re.escape(b['neighbor'])}(?![0-9A-Fa-f:])", rf"\g<1>{ll}", text)
        if {"latency", "bandwidth", "crypto"} & set(req):
            if "latency" not in b:
                raise Fail("Die Filter dieses Peers sind nicht einheitlich, bitte von Hand ändern")
            v = bgp_values(req, b)
            bt = FILTER.sub(lambda m: f"{m[1]}{','.join(map(str, v))}{m[5]}", bt)
        c.put(b["path"], bt)
    if {"title", "location", "asn"} & set(req):
        entries = status_entries(cfg)
        entry = next((p for p in entries["peers"] if p.get("interface") == name), None)
        if entry is None:
            if not b:
                raise Fail("Ohne BIRD-Datei lässt sich der Peer nicht auf der Statusseite eintragen")
            entry = {"name": name, "location": "", "asn": b.get("asn"), "protocols": b["protocols"],
                     "interface": name, "expected": True}
            entries["peers"].append(entry)
        if "title" in req:
            entry["name"] = v_text(req["title"], "Anzeigename")
        if "location" in req:
            entry["location"] = v_text(req["location"], "Standort")
        if "asn" in req:
            entry["asn"] = v_int(req["asn"], 1, 4294967295, "ASN")
        c.put(cfg["status_file"], fmt_json(entries) + "\n")
    if text != read(wg + ".conf"):
        c.put(wg + ".conf", text)
    return finish(c, req)


def a_peer_delete(cfg, req):
    name, _ = existing(cfg, req)
    c, wg = Change(cfg, f"{name}: Peer entfernt"), f"{cfg['wg_dir']}/{name}"
    b = bird_peer(bird_files(cfg), name)
    if b:
        if len(b["protocols"]) > 1 and len(set(re.findall(r'\binterface\s+"([^"]+)"', read(b["path"])))) > 1:
            raise Fail("Die BIRD-Datei enthält auch andere Peers, bitte von Hand entfernen")
        c.put(b["path"], None)
    for ext in (".conf", ".key", ".psk"):
        if read(wg + ext) is not None:
            c.put(wg + ext, None)
    c.put(cfg["nft_file"], nft_edit(cfg, read(cfg["nft_file"]), name, False))
    entries = status_entries(cfg)
    kept = [p for p in entries["peers"] if p.get("interface") != name]
    if len(kept) != len(entries["peers"]):
        entries["peers"] = kept
        c.put(cfg["status_file"], fmt_json(entries) + "\n")
    return finish(c, req)


def a_tunnel(cfg, req):
    name, _ = existing(cfg, req)
    unit, act = f"wg-quick@{name}", req.get("do")
    if act == "restart":
        run("systemctl", "restart", unit)
    elif act == "on":
        run("systemctl", "enable", "--now", unit)
    elif act == "off":
        run("systemctl", "disable", "--now", unit)
    else:
        raise Fail("Unbekannte Aktion")
    return {"done": f"{name}: Tunnel " + {"restart": "neu gestartet", "on": "eingeschaltet", "off": "ausgeschaltet"}[act]}


def a_session(cfg, req):
    """BGP-Session eines Peers steuern. Aus- und Einschalten gilt bis zum nächsten Start von BIRD."""
    name, act = req.get("name"), req.get("do")
    allowed = {p for t in bird_files(cfg).values() for p in re.findall(r"^\s*protocol\s+bgp\s+(\w+)", t, re.M)}
    if name not in allowed:
        raise Fail("Nur BGP-Sessions von Peers lassen sich steuern")
    words = {"restart": "neu gestartet", "enable": "eingeschaltet", "disable": "ausgeschaltet", "reload": "neu geladen"}
    if act not in words:
        raise Fail("Unbekannte Aktion")
    birdc(act, name, readonly=False)
    return {"done": f"{name}: BGP-Session {words[act]}"}


def a_show(cfg, req):
    if req.get("what") == "protocol":
        name = req.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"\w{1,64}", name):
            raise Fail("Ungültiger Name")
        return {"text": mask(birdc("show", "protocols", "all", name))}
    if req.get("what") == "route":
        try:
            target = ipaddress.ip_network(str(req.get("target", "")).strip(), strict=False)
        except ValueError:
            raise Fail("IP-Adresse oder Netz erwartet")
        single = target.prefixlen == target.max_prefixlen
        # Ohne Treffer endet birdc mit einem Fehler, die Meldung ist trotzdem die Antwort
        return {"text": run("birdc", "-r", "show", "route", "for",
                            str(target.network_address if single else target), "all", check=False)[:60000]}
    if req.get("what") == "peerfile":
        b = bird_peer(bird_files(cfg), existing(cfg, req)[0])
        return {"text": mask(existing(cfg, req)[1]) + "\n" + (mask(read(b["path"])) if b else "Keine BIRD-Datei")}
    raise Fail("Unbekannte Abfrage")


def a_ping(cfg, req):
    name, _ = existing(cfg, req)
    b = bird_peer(bird_files(cfg), name)
    if not b or "neighbor" not in b:
        raise Fail("Keine Nachbaradresse bekannt")
    target = b["neighbor"]
    if ipaddress.ip_address(target).is_link_local:
        target += "%" + name
    out = run("ping", "-n", "-c", "5", "-i", "0.3", "-W", "2", target, check=False)
    m = re.search(r"= ([\d.]+)/", out)
    ms = float(m[1]) if m else None
    return {"text": out, "ms": ms, "latency": None if ms is None else 1 + sum(ms > x for x in LATENCY)}


# --- DNS ---------------------------------------------------------------------------------

def zone_parse(text):
    """Einfaches Zonenformat: ein Eintrag je Zeile, nur SOA darf über mehrere Zeilen gehen."""
    records, owner, lines, i = [], None, text.split("\n"), 0
    while i < len(lines):
        line, start = lines[i], i
        code = re.sub(r'("(?:[^"\\]|\\.)*")|;.*', lambda m: m[1] or "", line)
        while code.count("(") > code.count(")") and i + 1 < len(lines):
            i += 1
            code += " " + lines[i].split(";")[0]
        i += 1
        if not code.strip():
            continue
        if code.startswith("$TTL"):
            continue
        if code.startswith("$"):
            raise Fail("Die Zone nutzt $ORIGIN oder $INCLUDE, bitte von Hand ändern")
        inherits = code[0].isspace()
        tok = code.split(None, 1) if inherits else code.split(None, 1)[1].split(None, 1)
        owner = owner if inherits else code.split(None, 1)[0]
        ttl = None
        while len(tok) == 2 and (tok[0].upper() == "IN" or tok[0].isdigit()):
            ttl = int(tok[0]) if tok[0].isdigit() else ttl
            tok = tok[1].split(None, 1)
        if len(tok) != 2 or owner is None:
            raise Fail(f"Zeile {start + 1} der Zone ist unverständlich")
        records.append({"name": owner, "type": tok[0].upper(), "ttl": ttl, "value": tok[1].strip(),
                        "start": start, "end": i, "inherits": inherits})
    return records


def zone_absolute(name, zone):
    return zone.lower() + "." if name == "@" else (name if name.endswith(".") else f"{name}.{zone}.").lower()


def zone_protected(r, zone):
    """Gehört zur Delegation in der Registry, nur zusammen mit ihr ändern."""
    full = zone_absolute(r["name"], zone)
    return r["type"] == "SOA" or (r["type"] == "NS" and full == zone + ".") \
        or (r["type"] in ("A", "AAAA") and re.match(r"ns\d+\.", full) is not None)


def zone_remove(text, r):
    lines, recs = text.split("\n"), zone_parse(text)
    i = next(i for i, x in enumerate(recs) if x["start"] == r["start"])
    if not recs[i]["inherits"] and i + 1 < len(recs) and recs[i + 1]["inherits"]:
        nxt = recs[i + 1]["start"]
        lines[nxt] = r["name"] + lines[nxt]  # sonst gehörte die nächste Zeile zum Namen davor
    del lines[r["start"]:r["end"]]
    return "\n".join(lines).rstrip("\n") + "\n"


def zone_add(text, name, rtype, ttl, value):
    lines = text.rstrip("\n").split("\n")
    same = [r for r in zone_parse(text) if r["name"].lower() == name.lower()]
    line = f"{name}\t{str(ttl) + ' ' if ttl else ''}IN {rtype}\t{value}"
    if same:
        lines.insert(same[-1]["end"], line)
    else:
        lines += ["", line] if rtype != "PTR" else [line]
    return "\n".join(lines) + "\n"


def zone_bump(text):
    r = next((r for r in zone_parse(text) if r["type"] == "SOA"), None)
    m = r and re.search(r"\b\d{10}\b", "\n".join(text.split("\n")[r["start"]:r["end"]]))
    if not m:
        raise Fail("Seriennummer der Zone nicht gefunden")
    new = max(int(f"{datetime.date.today():%Y%m%d}01"), int(m[0]) + 1)
    return text.replace(m[0], str(new), 1)


def v_owner(v, zone):
    v = v.strip().lower() if isinstance(v, str) else ""
    if v in ("", "@", zone, zone + "."):
        return "@"
    if v.rstrip(".").endswith("." + zone):
        v = v.rstrip(".")[:-len(zone) - 1]
    if len(v) > 200 or not re.fullmatch(r"(\*|[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?)(\.[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?)*", v):
        raise Fail("Name: nur Buchstaben, Ziffern, Bindestrich, Unterstrich und Punkt")
    return v


def v_target(v):
    """Ziele immer mit vollem Namen, ein vergessener Punkt am Ende ist der häufigste Fehler."""
    v = v.strip().lower().rstrip(".")
    if len(v) > 253 or "." not in v or not re.fullmatch(r"[a-z0-9_-]{1,63}(\.[a-z0-9_-]{1,63})+", v):
        raise Fail("Ziel: vollständiger Name erwartet, zum Beispiel router.t0biii.dn42")
    return v + "."


def v_value(rtype, v):
    v = v.strip() if isinstance(v, str) else ""
    try:
        if rtype == "A":
            return str(ipaddress.IPv4Address(v))
        if rtype == "AAAA":
            return str(ipaddress.IPv6Address(v))
    except ValueError:
        raise Fail(f"{rtype}: gültige IPv{'4' if rtype == 'A' else '6'}-Adresse erwartet")
    if rtype in ("CNAME", "NS", "PTR"):
        return v_target(v)
    if rtype == "MX":
        if m := re.fullmatch(r"(\d{1,5})\s+(\S+)", v):
            return f"{v_int(m[1], 0, 65535, 'Priorität')} {v_target(m[2])}"
        raise Fail("MX: Priorität und Ziel erwartet, zum Beispiel 10 mail.t0biii.dn42")
    if rtype == "SRV":
        if m := re.fullmatch(r"(\d{1,5})\s+(\d{1,5})\s+(\d{1,5})\s+(\S+)", v):
            return " ".join(str(v_int(x, 0, 65535, "SRV")) for x in m.groups()[:3]) + " " + v_target(m[4])
        raise Fail("SRV: Priorität, Gewicht, Port und Ziel erwartet")
    if rtype == "CAA":
        if re.fullmatch(r'\d{1,3} (issue|issuewild|iodef) "[A-Za-z0-9.:/@;= _-]{0,200}"', v):
            return v
        raise Fail('CAA: zum Beispiel 0 issue "acme.burble.dn42"')
    v = v[1:-1] if len(v) > 1 and v[0] == v[-1] == '"' else v
    if not v or len(v) > 1000 or not re.fullmatch(r'[ !#-\[\]-~]+', v):
        raise Fail("TXT: ASCII-Text ohne Anführungszeichen und Backslash, höchstens 1000 Zeichen")
    return " ".join(f'"{v[i:i + 255]}"' for i in range(0, len(v), 255))


def dns_zones(cfg):
    if "zones" not in cfg.get("dns", {}):
        raise Fail("DNS-Einträge werden auf Router 1 gepflegt")
    return {z["name"]: z["file"] for z in cfg["dns"]["zones"]}


def ptr_place(cfg, address):
    """Reverse-Zone und Name für eine Adresse, None außerhalb der eigenen Netze."""
    ip = ipaddress.ip_address(address)
    for z in cfg["dns"]["zones"]:
        net = z.get("network") and ipaddress.ip_network(z["network"])
        if net and ip.version == net.version and ip in net:
            if ip.version == 4:
                return z["name"], str(ip).rsplit(".", 1)[1]
            return z["name"], ip.reverse_pointer[:-len(z["name"]) - 1]
    return None


def a_dns_list(cfg, req):
    out = []
    for name, file in dns_zones(cfg).items():
        zone = {"name": name, "reverse": name.endswith(".arpa")}
        try:
            recs = zone_parse(read(file))
            zone["serial"] = next((re.search(r"\b\d{10}\b", r["value"])[0] for r in recs if r["type"] == "SOA"), None)
            zone["records"] = [{k: r[k] for k in ("name", "type", "ttl", "value")} | {"fixed": zone_protected(r, name)}
                               for r in recs if r["type"] != "SOA"]
        except Fail as e:
            zone["error"], zone["records"] = str(e), []
        out.append(zone)
    # Namen, die nur der Resolver für eigene Geräte kennt, einsortiert bei ihrer Zone
    for r in local_records(read(cfg["dns"].get("local_file", "")) or ""):
        zone = next((z for z in out if r["name"].endswith("." + z["name"])), None)
        if zone:
            zone["records"].append({"name": r["name"][:-len(zone["name"]) - 1], "type": r["type"], "ttl": None,
                                    "value": r["value"], "local": True, "fixed": r["name"] in cfg["dns"].get("local_fixed", [])})
    return {"zones": out, "types": RECORD_TYPES}


LOCAL_DATA = re.compile(r'\s*local-data:\s*"(\S+?)\.?\s+(?:IN\s+)?(\w+)\s+([^"]+?)\s*"')


def local_records(text):
    """Einträge aus der unbound.conf des eigenen Resolvers."""
    return [{"name": m[1].lower(), "type": m[2].upper(), "value": m[3], "line": i}
            for i, line in enumerate(text.split("\n")) if (m := LOCAL_DATA.match(line))]


def a_local_change(cfg, req):
    """Wie dns-change, aber nur für eigene Geräte: steht im Resolver und nie in der öffentlichen Zone."""
    zone, path = req.get("zone"), cfg.get("dns", {}).get("local_file")
    if not path or zone not in dns_zones(cfg) or zone.endswith(".arpa"):
        raise Fail("Unbekannte Zone")
    text, old, new = read(path), req.get("old"), req.get("new")
    if not isinstance(old, dict) and not isinstance(new, dict):
        raise Fail("Nichts zu tun")
    is_zone = lambda line, name: re.match(rf'\s*local-zone:\s*"{re.escape(name)}\.?"', line, re.I)
    if isinstance(old, dict):
        full = f"{old.get('name')}.{zone}"
        r = next((r for r in local_records(text) if (r["name"], r["type"], r["value"]) ==
                  (full, old.get("type"), old.get("value"))), None)
        if r is None:
            raise Fail("Den Eintrag gibt es nicht mehr, bitte neu laden")
        if full in cfg["dns"].get("local_fixed", []):
            raise Fail("Unter diesem Namen läuft diese Seite, er ist hier gesperrt")
        lines = text.split("\n")
        del lines[r["line"]]
        if not any(x["name"] == full for x in local_records("\n".join(lines))):
            lines = [x for x in lines if not is_zone(x, full)]
        text = "\n".join(lines)
    if isinstance(new, dict):
        name, rtype = v_owner(new.get("name"), zone), new.get("type")
        if name == "@" or "*" in name:
            raise Fail("Nur für eigene Geräte gehen einzelne Namen, nicht die ganze Zone")
        if rtype not in ("A", "AAAA"):
            raise Fail("Nur für eigene Geräte gehen A und AAAA")
        full, value = f"{name}.{zone}", v_value(rtype, new.get("value"))
        if any(zone_absolute(r["name"], zone) == full + "." for r in zone_parse(read(dns_zones(cfg)[zone]))):
            raise Fail("Den Namen gibt es schon in der öffentlichen Zone")
        recs, lines = local_records(text), text.split("\n")
        same = [r for r in recs if r["name"] == full]
        if any((r["type"], r["value"]) == (rtype, value) for r in same):
            raise Fail("Den Eintrag gibt es schon")
        if not recs:
            raise Fail("Stelle für den Eintrag in unbound.conf nicht gefunden")
        add = [f'    local-data: "{full}. {rtype} {value}"']
        if not same:
            add.insert(0, f'    local-zone: "{full}." redirect')
        at = (same or recs)[-1]["line"] + 1
        lines[at:at] = add
        text = "\n".join(lines)
    verb = "geändert" if old and new else "angelegt" if new else "entfernt"
    c = Change(cfg, f"DNS {str((new or old).get('name'))[:60]} nur für eigene Geräte {verb}")
    c.put(path, text)
    return finish(c, req)


def a_dns_change(cfg, req):
    """old = zu ersetzender Eintrag (oder leer), new = neuer Eintrag (oder leer zum Löschen)."""
    zones, zone = dns_zones(cfg), req.get("zone")
    if zone not in zones:
        raise Fail("Unbekannte Zone")
    old, new = req.get("old"), req.get("new")
    texts = {zone: read(zones[zone])}
    if not isinstance(old, dict) and not isinstance(new, dict):
        raise Fail("Nichts zu tun")

    def ptr(entry, add):
        if entry["type"] not in ("A", "AAAA") or not (place := ptr_place(cfg, entry["value"])):
            return
        rz, label = place
        text, target = texts.get(rz) or read(zones[rz]), zone_absolute(entry["name"], zone)
        found = [r for r in zone_parse(text) if r["type"] == "PTR" and zone_absolute(r["name"], rz) == f"{label}.{rz}."]
        if add and not found:
            text = zone_add(text, label, "PTR", None, target)
        elif not add:
            for r in reversed([r for r in found if zone_absolute(r["value"], rz) == target]):
                text = zone_remove(text, r)
        texts[rz] = text

    if isinstance(old, dict):
        r = next((r for r in zone_parse(texts[zone]) if all(r[k] == old.get(k) for k in ("name", "type", "value"))), None)
        if r is None:
            raise Fail("Den Eintrag gibt es nicht mehr, bitte neu laden")
        if zone_protected(r, zone):
            raise Fail("Dieser Eintrag gehört zur Registry und ist hier gesperrt")
        texts[zone] = zone_remove(texts[zone], r)
        if req.get("ptr"):
            ptr(r, False)
    if isinstance(new, dict):
        rtype = new.get("type")
        if rtype not in RECORD_TYPES:
            raise Fail("Unbekannter Typ")
        entry = {"name": v_owner(new.get("name"), zone), "type": rtype, "value": v_value(rtype, new.get("value")),
                 "ttl": v_int(new["ttl"], 60, 604800, "TTL") if new.get("ttl") else None}
        if zone_protected(entry, zone):
            raise Fail("ns1, ns2 und die Nameserver der Zone gehören zur Registry und sind hier gesperrt")
        same = [r for r in zone_parse(texts[zone]) if zone_absolute(r["name"], zone) == zone_absolute(entry["name"], zone)]
        if any(r["type"] == rtype and r["value"].lower() == entry["value"].lower() for r in same):
            raise Fail("Den Eintrag gibt es schon")
        if same and (rtype == "CNAME" or any(r["type"] == "CNAME" for r in same)):
            raise Fail("Neben einem CNAME darf kein anderer Eintrag mit demselben Namen stehen")
        texts[zone] = zone_add(texts[zone], entry["name"], rtype, entry["ttl"], entry["value"])
        if req.get("ptr"):
            ptr(entry, True)
    verb = "geändert" if old and new else "angelegt" if new else "entfernt"
    shown = new or old
    c = Change(cfg, f"DNS {str(shown.get('name'))[:60]} {shown.get('type')} {verb}")
    for name, text in texts.items():
        if text != read(zones[name]):
            c.put(zones[name], zone_bump(text))
    return finish(c, req, dns=True)


def a_dns_refresh(cfg, req):
    """Auf dem zweiten Nameserver: Zonen sofort von ns1 holen."""
    run(*cfg["dns"]["transfer"])
    time.sleep(2)
    out = run(*cfg["dns"]["zonestatus"], check=False)
    return {"serials": dict(re.findall(r'zone:\s+(\S+)\n(?:(?!zone:).*\n)*?\s+served-serial:\s+"?(\d+)', out))}


# --- Verlauf -----------------------------------------------------------------------------

def load_backup(cfg, ident):
    if not isinstance(ident, str) or not re.fullmatch(r"\d{8}-\d{6}-\d{6}", ident):
        raise Fail("Ungültige Kennung")
    text = read(f"{cfg['backup_dir']}/{ident}/change.json")
    if text is None:
        raise Fail("Diese Sicherung gibt es nicht")
    return json.loads(text)


def a_history(cfg, req):
    root, out = cfg["backup_dir"], []
    for ident in sorted(os.listdir(root) if os.path.isdir(root) else [], reverse=True)[:50]:
        m = load_backup(cfg, ident)
        out.append({"id": ident, "time": m["time"], "title": m["title"],
                    "undo": all(state_digest(cfg, f["path"], read(f["path"])) == f["after"] for f in m["files"])})
    return {"changes": out}


def a_undo(cfg, req):
    m = load_backup(cfg, req.get("id"))
    zones = {z["file"] for z in cfg.get("dns", {}).get("zones", [])}
    c = Change(cfg, f"Zurückgenommen: {m['title']}"[:200])
    c.was_on = dict(m["was_on"])
    for f in m["files"]:
        now = read(f["path"])
        if state_digest(cfg, f["path"], now) != f["after"]:
            raise Fail("Die Dateien wurden danach weiter geändert. Zuerst die neueren Änderungen zurücknehmen.")
        text = f["before"]
        if f["path"] in zones:  # ns2 übernimmt nur steigende Seriennummern
            serial = lambda t: re.search(r"\b\d{10}\b", t)[0]
            text = text.replace(serial(text), serial(zone_bump(now)), 1)
        c.put(f["path"], text)
    return finish(c, req, dns=any(f["path"] in zones for f in m["files"]))


READ = {"status": a_status, "show": a_show, "ping": a_ping, "dns-list": a_dns_list, "history": a_history}
WRITE = {"draft": a_draft, "draft-delete": a_draft_delete, "peer-add": a_peer_add, "peer-edit": a_peer_edit,
         "peer-delete": a_peer_delete, "tunnel": a_tunnel, "session": a_session, "dns-change": a_dns_change,
         "dns-refresh": a_dns_refresh, "local-change": a_local_change, "undo": a_undo}


def main():
    os.environ.update(PATH="/usr/local/sbin:/usr/sbin:/sbin:/usr/local/bin:/usr/bin:/bin"
                      if "--config" not in sys.argv else os.environ["PATH"], LC_ALL="C.UTF-8")
    os.umask(0o077)
    try:
        path = sys.argv[sys.argv.index("--config") + 1] if "--config" in sys.argv else CONFIG
        cfg = json.loads(read(path) or "null")
        if not cfg:
            raise Fail(f"{path} fehlt")
        raw = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise Fail("Anfrage zu groß")
        req = json.loads(raw)
        action = req.get("action")
        if action in READ:
            answer = READ[action](cfg, req)
        elif action in WRITE:
            os.makedirs(cfg["state_dir"], mode=0o700, exist_ok=True)
            with open(cfg["state_dir"] + "/lock", "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                answer = WRITE[action](cfg, req)
            if answer.get("done"):
                print(f"dn42-admin: {answer['done']}", file=sys.stderr)
        else:
            raise Fail("Unbekannte Aktion")
        answer = {"ok": True, **answer}
    except Fail as e:
        answer = {"ok": False, "error": str(e)}
    except Exception as e:  # Einzelheiten nur ins Log, dort ohne Inhalte
        tb = e.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        print(f"dn42-admin: {type(e).__name__} in Zeile {tb.tb_lineno}", file=sys.stderr)
        answer = {"ok": False, "error": f"Interner Fehler ({type(e).__name__}), siehe Log auf dem Router"}
    sys.stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
