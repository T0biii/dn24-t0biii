#!/usr/bin/env python3
"""Sammelt den dn42-Zustand für die Statusseite.

Läuft als Dienst auf dem Host, misst jede Minute (mit --once nur einmal) und schreibt drei Dateien:

public/status.json  für die Webseite, öffentlich. Hier kommt nur hinein, was collect()
                    ausdrücklich einträgt: keine Endpoints, Ports, Schlüssel,
                    Datenmengen und nichts zu privaten Tunneln.
metrics.json        alle Rohwerte für Grafana, nur für root und die Gruppe bird
state.json          Verlauf und Zählerstände für den nächsten Lauf
"""
import json
import os
import re
import signal
import socket
import ssl
import struct
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

SECOND = 0  # in jeder Minute
ROUND_MAX = 45
BUCKET = 900  # 15 Minuten
BUCKETS = 96  # 24 Stunden
HANDSHAKE_MAX = 300
REMOTE_MAX_AGE = 300  # ältere Werte eines anderen Routers gelten als Ausfall
HOUR = 3600
DNS_CHECK = 3  # Versuche, bevor der DNS-Server als ausgefallen gilt


def run(*cmd):
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as err:
        print(f"{cmd[0]}: {err}", file=sys.stderr)
        return None
    if res.returncode:
        print(f"{' '.join(cmd)}: {res.stderr.strip()}", file=sys.stderr)
        return None
    return res.stdout


def parse_protocols(text):
    """`birdc show protocols all` in {name: {...}} zerlegen."""
    protos, cur, chan = {}, None, None
    for line in text.splitlines():
        head = re.match(r"(\S+)\s+(\S+)\s+(\S+)\s+(up|start|down|stop)\s+([\d:.-]+)\s*(.*)$", line)
        if head:
            cur = {"type": head[2], "state": head[4], "since": head[5], "info": head[6].strip(), "channels": {}}
            protos[head[1]], chan = cur, None
        elif cur and (m := re.match(r"  Channel (\S+)", line)):
            chan = cur["channels"].setdefault(m[1], {
                "up": False, "imported": 0, "filtered": 0, "exported": 0, "preferred": 0, "import_limit": None, "updates": {}})
        elif cur and chan is None and (m := re.match(r"    Neighbor address: (\S+)", line)):
            cur["neighbor"] = m[1]
        elif cur and chan is None and (m := re.match(r"    Neighbor AS:\s+(\d+)", line)):
            cur["asn"] = int(m[1])
        elif chan is not None and (m := re.match(r"    State:\s+(\S+)", line)):
            chan["up"] = m[1] == "UP"
        elif chan is not None and (m := re.match(r"    Import limit:\s+(\d+)", line)):
            chan["import_limit"] = int(m[1])
        elif chan is not None and re.match(r"    Routes:", line):
            for count, what in re.findall(r"(\d+) (imported|filtered|exported|preferred)", line):
                chan[what] = int(count)
        elif chan is not None and (m := re.match(r"      (Import|Export) (updates|withdraws):\s+(.*)$", line)):
            names = ("received", "rejected", "filtered", "ignored", "accepted")
            chan["updates"][f"{m[1]}_{m[2]}".lower()] = {
                k: int(v) for k, v in zip(names, m[3].split()) if v.isdigit()}
    return protos


def parse_tables(text):
    """`birdc show route count` in {tabelle: {routes, networks}} zerlegen."""
    return {m[3]: {"routes": int(m[1]), "networks": int(m[2])}
            for m in re.finditer(r"of (\d+) routes for (\d+) networks in table (\S+)", text)}


def parse_bird(status, memory):
    """Version, Router-ID, Startzeiten und Speicher von BIRD."""
    def stamp(label):
        m = re.search(label + r" on (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", status)
        return int(datetime.fromisoformat(m[1]).timestamp()) if m else None

    version = re.search(r"^BIRD (\S+)$", status, re.M)
    router = re.search(r"Router ID is (\S+)", status)
    mem = re.search(r"^Total:\s+([\d.]+) (\S+)", memory, re.M)
    unit = {"B": 1, "kB": 1024, "MB": 1024**2, "GB": 1024**3}
    return {
        "version": version and version[1], "router_id": router and router[1],
        "boot": stamp("Last reboot"), "reconfigured": stamp("Last reconfiguration"),
        "memory_bytes": int(float(mem[1]) * unit[mem[2]]) if mem else None,
    }


def ping(address):
    """Kürzeste von drei Antwortzeiten in ms über den Tunnel oder None."""
    try:
        res = subprocess.run(["/usr/bin/ping", "-n", "-q", "-c", "3", "-i", "0.2", "-W", "1", address],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"= ([\d.]+)/", res.stdout)
    return round(float(m[1]), 1) if m else None


def nsd_stats(path):
    """Zähler von NSD über dessen Steuer-Socket. Es wird nur dieser eine Befehl gesendet."""
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(5)
            sock.connect(path)
            sock.sendall(b"NSDCT1 stats_noreset\n")
            data = b"".join(iter(lambda: sock.recv(4096), b""))
    except OSError as err:
        print(f"nsd: {err}", file=sys.stderr)
        return {}
    pairs = (line.split("=", 1) for line in data.decode().splitlines() if "=" in line)
    return {k: float(v) if "." in v else int(v) for k, v in pairs if re.fullmatch(r"[\d.]+", v)}


def soa_query(server, zone, recurse=False):
    """SOA einer Zone abfragen. Liefert (gültige Antwort, Zahl der gesendeten Anfragen)."""
    name = b"".join(bytes([len(p)]) + p.encode() for p in zone.split(".")) + b"\0"
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    for attempt in range(1, DNS_CHECK + 1):
        ident = os.urandom(2)
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as sock:
                sock.settimeout(1.5)
                sock.connect((server, 53))
                sock.send(ident + struct.pack(">5H", 0x0100 if recurse else 0, 1, 0, 0, 0) + name + struct.pack(">2H", 6, 1))
                data = sock.recv(4096)
        except OSError:
            continue
        if len(data) >= 12 and data[:2] == ident:
            flags, _, answers = struct.unpack(">3H", data[2:8])
            authoritative = recurse or flags & 0x0400
            return bool(answers and authoritative and not flags & 0xF), attempt
    return False, DNS_CHECK


def count_records(path):
    """Einträge einer Zonendatei zählen. Mehrzeilige Einträge in Klammern zählen einmal."""
    count = depth = 0
    try:
        lines = Path(path).read_text().splitlines()
    except OSError as err:
        print(f"zone: {err}", file=sys.stderr)
        return None
    for line in lines:
        line = line.split(";", 1)[0]
        if depth == 0 and line.strip() and not line.startswith("$"):
            count += 1
        depth += line.count("(") - line.count(")")
    return count


def dns_delta(raw, before, checks):
    """Neue Anfragen seit dem letzten Lauf, ohne die eigenen Prüfungen."""
    if not raw or not before:
        return {}
    if raw["num.queries"] < before.get("num.queries", 0) or raw.get("time.boot", 0) < before.get("time.boot", 0):
        before = {}  # NSD wurde neu gestartet und zählt wieder ab 0
    delta = {}
    for key, value in raw.items():
        if key == "num.queries" or key.startswith(("num.type.", "num.rcode.")):
            own = checks if key in ("num.queries", "num.type.SOA", "num.rcode.NOERROR") else 0
            delta[key] = max(0, value - before.get(key, 0) - own)
    return delta


def add_hour(hours, delta, ts):
    """Neue Anfragen in die laufende Stunde eintragen, Älteres als 24 Stunden fällt weg."""
    hour = ts - ts % HOUR
    hours = [h for h in hours if h[0] >= hour - 24 * HOUR]
    if not hours or hours[-1][0] != hour:
        hours.append([hour, {}])
    for key, value in delta.items():
        if value:
            hours[-1][1][key] = hours[-1][1].get(key, 0) + value
    return hours


def dns_summary(hours, ts):
    """Summen für die Webseite, nur volle Stunden: Einzelne Anfragen sind so nicht ablesbar."""
    full = [counts for start, counts in hours if start != ts - ts % HOUR]
    sums = {}
    for counts in full:
        for key, value in counts.items():
            sums[key] = sums.get(key, 0) + value
    return {"hours": len(full), "queries": sums.get("num.queries", 0), **{
        group: {k.removeprefix(f"num.{group}."): v for k, v in sums.items() if k.startswith(f"num.{group}.")}
        for group in ("type", "rcode")}}


def cert_expiry(address, name, ca):
    """Ablaufzeit des Zertifikats, wenn die Seite per HTTPS gültig antwortet."""
    try:
        ctx = ssl.create_default_context(cafile=ca)
        with socket.create_connection((address, 443), 5) as sock, ctx.wrap_socket(sock, server_hostname=name) as tls:
            return int(ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"]))
    except (OSError, ValueError) as err:
        print(f"tls: {err}", file=sys.stderr)
        return None


def parse_since(raw, now, previous):
    """BIRD nennt junge Zeiten als Uhrzeit, ältere nur als Datum.

    Eine schon bekannte genaue Zeit bleibt erhalten, solange das Datum passt.
    """
    if re.fullmatch(r"\d{4}-\d\d-\d\d", raw):
        if previous and previous.startswith(raw):
            return previous
        return raw
    m = re.match(r"(\d+):(\d+):(\d+)", raw)
    if not m:
        return None
    since = now.replace(hour=int(m[1]), minute=int(m[2]), second=int(m[3]), microsecond=0)
    if since > now + timedelta(seconds=5):
        since -= timedelta(days=1)
    return since.isoformat()


def to_unix(value):
    return int(datetime.fromisoformat(value).timestamp()) if value else None


def update_history(history, ok, ts):
    """Pro 15 Minuten [Beginn, erfolgreiche Prüfungen, alle Prüfungen]."""
    start = ts - ts % BUCKET
    if not history or history[-1][0] != start:
        history.append([start, 0, 0])
    history[-1][1] += int(ok)
    history[-1][2] += 1
    return [b for b in history if b[0] > start - BUCKET * BUCKETS]


def router_state(router):
    """ok, degraded oder down für einen Router. Ohne eigene Peers zählen nur die Dienste."""
    expected = [p for p in router["peers"] if p["expected"]]
    if not router["bird"] or (expected and not any(p["up"] for p in expected)):
        return "down"
    fine = all(p["up"] for p in expected) and router["rpki"] and router["dns"]["up"] \
        and all(router["roas"].values()) and all(router["routes"].values())
    return "ok" if fine else "degraded"


def fetch_metrics(url):
    """Metriken eines anderen Routers als {name: [(labels, wert), ...]}, leer bei Ausfall."""
    try:
        with urllib.request.urlopen(url, timeout=5) as res:
            text = res.read(5_000_000).decode()
    except (OSError, ValueError) as err:
        print(f"{url}: {err}", file=sys.stderr)
        return {}
    metrics = {}
    for line in text.splitlines():
        if m := re.match(r"(dn42_\w+)(?:\{(.*)\})? (\S+)$", line):
            labels = {k: json.loads(f'"{v}"') for k, v in re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', m[2] or "")}
            metrics.setdefault(m[1], []).append((labels, float(m[3])))
    return metrics


def remote_router(conf, old, ts):
    """Einen anderen eigenen Router aus seinen Metriken lesen, im selben Aufbau wie den lokalen.

    Übernommen werden nur BGP-Sessions, BIRD, Tabellen und der DNS-Server. Tunnel und
    Datenmengen aus den Metriken kommen nicht auf die Seite.
    Liefert (Router, Zustand für den nächsten Lauf).
    """
    metrics = fetch_metrics(conf["metrics"])

    def value(name, default=None, **labels):
        for have, number in metrics.get(name, []):
            if all(have.get(k) == v for k, v in labels.items()):
                return number
        return default

    def whole(name, **labels):
        number = value(name, **labels)
        return None if number is None else int(number)

    base = {"name": conf["name"], "location": conf["location"], "host": conf["host"]}
    old_dns, old_hist = old.get("dns", {}), old.get("history", {})
    if ts - value("dn42_collect_timestamp_seconds", 0) > REMOTE_MAX_AGE:
        # Letzte bekannte Peers weiter nennen, ihr Zustand ist aber unbekannt
        peers = [{**p, "up": None, "since": None, "handshake": None, "tunnel": None, "routes": None, "latency": None,
                  "history": old_hist.get(p["name"], [])} for p in old.get("peers", [])]
        return {**base, "reachable": False, "state": "unknown", "peers": peers, "dns": {"name": conf["dns"]}}, old

    info = {labels["peer"]: labels for labels, _ in metrics.get("dn42_peer_info", [])}
    peers, history = [], {}
    for labels, number in metrics.get("dn42_session_up", []):
        name = labels["peer"]
        if labels["type"] != "BGP" or name in conf["internal"]:
            continue
        who, up = {"peer": name, "type": "BGP"}, bool(number)
        start, latency = value("dn42_session_start_seconds", **who), value("dn42_peer_latency_seconds", **who)
        shake = value("dn42_wireguard_handshake_seconds", peer=name)
        routes = {fam: {
            **{kind: whole("dn42_peer_routes", **who, family=fam, kind=kind) or 0
               for kind in ("imported", "preferred", "exported")},
            **{key: whole("dn42_peer_updates_total", **who, family=fam, direction="import_updates", result=key) or 0
               for key in ("received", "filtered")},
        } for fam in ("ipv4", "ipv6")}
        asn = info.get(name, {}).get("asn", "")
        history[name] = update_history(old_hist.get(name, []), up, ts)
        peers.append({
            "name": name, "location": info.get(name, {}).get("location") or None, "asn": int(asn) if asn.isdigit() else None,
            "expected": bool(value("dn42_session_expected", 1, **who)), "up": up,
            "since": datetime.fromtimestamp(start).astimezone().isoformat() if up and start else None,
            "handshake": int(ts - shake) if shake else None, "tunnel": bool(shake) and ts - shake < HANDSHAKE_MAX,
            "routes": routes if up else None, "latency": round(latency * 1000, 1) if up and latency is not None else None,
            "history": history[name],
        })
    peers.sort(key=lambda p: p["name"].lower())

    server = conf["dns"].split(".")[0]
    raw = {}
    if (queries := whole("dn42_dns_queries_total", server=server)) is not None:
        raw["num.queries"] = queries
        for name, label, prefix in (("dn42_dns_queries_by_type_total", "type", "num.type."),
                                    ("dn42_dns_answers_total", "rcode", "num.rcode.")):
            for labels, number in metrics.get(name, []):
                if labels.get("server") == server:
                    raw[prefix + labels[label]] = int(number)
    checks = whole("dn42_dns_own_checks_total") or 0
    delta = dns_delta(raw, old_dns.get("raw", {}), max(0, checks - old_dns.get("checks", 0)))
    hours = add_hour(old_dns.get("hours", []), delta, ts)
    records = metrics.get("dn42_dns_records", [])

    def networks(table):
        return whole("dn42_table_networks", table=table) or 0

    bird = metrics.get("dn42_bird_info", [({}, 0)])[0][0]
    router = {
        **base, "reachable": True, "bird": bool(value("dn42_bird_up", 0)), "bird_info": {
            "version": bird.get("version"), "router_id": bird.get("router_id"),
            "boot": whole("dn42_bird_start_seconds"), "reconfigured": whole("dn42_bird_reconfigured_seconds"),
            "memory_bytes": whole("dn42_bird_memory_bytes"),
        },
        "origins": whole("dn42_origins") or 0, "rpki": bool(value("dn42_session_up", 0, type="RPKI")),
        "roas": {"ipv4": networks("dn42_roa"), "ipv6": networks("dn42_roa_v6")},
        "routes": {"ipv4": networks("master4"), "ipv6": networks("master6")}, "peers": peers,
        "dns": {"name": conf["dns"], "up": bool(value("dn42_dns_up", 0, server=server)),
                "resolvable": None,  # der Wert dort gilt für die Domain, nicht für diesen Server
                "zones": len(records), "records": int(sum(n for _, n in records)), **dns_summary(hours, ts)},
    }
    router["state"] = router_state(router)
    return router, {
        "peers": [{k: p[k] for k in ("name", "location", "asn", "expected")} for p in peers], "history": history,
        "dns": {"raw": raw or old_dns.get("raw", {}), "checks": checks, "hours": hours},
    }


def write_json(path, data, mode=0o644):
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    tmp.touch(mode=0o600)
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.chmod(mode)
    os.replace(tmp, path)


def collect(conf_file, state_dir):
    conf = json.loads(Path(conf_file).read_text())
    state_dir = Path(state_dir)
    state_file = state_dir / "state.json"
    try:
        state = json.loads(state_file.read_text())
    except (OSError, ValueError):
        state = {}
    old_since, old_hist = state.get("since", {}), state.get("history", {})
    proto_since = state.get("proto_since", {})
    now, ts = datetime.now().astimezone(), int(time.time())

    bird_out = run("/usr/sbin/birdc", "-r", "show", "protocols", "all")
    protos = parse_protocols(bird_out or "")
    tables = parse_tables(run("/usr/sbin/birdc", "-r", "show", "route", "count") or "")
    bird = parse_bird(run("/usr/sbin/birdc", "-r", "show", "status") or "",
                      run("/usr/sbin/birdc", "-r", "show", "memory") or "")
    primary = run("/usr/sbin/birdc", "-r", "show", "route", "primary") or ""
    origins = set(re.findall(r"\[AS(\d+)[ie?]\]", primary))
    wireguard = {}
    for line in (run("/usr/bin/wg", "show", "all", "latest-handshakes") or "").splitlines():
        iface, _, when = line.split("\t")
        entry = wireguard.setdefault(iface, {"handshake": 0, "rx_bytes": 0, "tx_bytes": 0})
        entry["handshake"] = max(int(when), entry["handshake"])
    for line in (run("/usr/bin/wg", "show", "all", "transfer") or "").splitlines():
        iface, _, rx, tx = line.split("\t")
        if iface in wireguard:
            wireguard[iface]["rx_bytes"] += int(rx)
            wireguard[iface]["tx_bytes"] += int(tx)
    with ThreadPoolExecutor(16) as pool:
        latency = dict(zip(protos, pool.map(
            lambda p: ping(p["neighbor"]) if "%" in p.get("neighbor", "") and p["info"].startswith("Established") else None,
            protos.values())))

    dns_conf, web_conf = conf["dns"], conf.get("dn42_web")
    old_dns = state.get("dns", {})
    raw = nsd_stats(dns_conf["control"])
    hours = add_hour(old_dns.get("hours", []), dns_delta(raw, old_dns.get("raw", {}), old_dns.get("checks", 0)), ts)
    # Erst nach dem Lesen der Zähler selbst fragen, dann passt der Abzug beim nächsten Lauf
    answers = [soa_query(dns_conf["server"], z["name"]) for z in dns_conf["zones"]]
    dns_up = all(ok for ok, _ in answers)
    checks_run = sum(sent for _, sent in answers)
    checks_total = old_dns.get("checks_total", 0) + checks_run
    hour = ts - ts % HOUR
    resolvable = old_dns.get("resolvable")
    if not resolvable or resolvable[0] != hour or not resolvable[1]:
        resolvable = [hour, soa_query(dns_conf["resolver"], dns_conf["zones"][0]["name"], recurse=True)[0]]
    records = {z["name"]: count_records(z["file"]) for z in dns_conf["zones"]}
    cert = cert_expiry(web_conf["address"], web_conf["name"], web_conf["ca"]) if web_conf else None

    since, history = {}, {}

    def session(peer):
        found = [protos[p] for p in peer["protocols"] if p in protos]
        up = bool(found) and all(p["info"].startswith("Established") for p in found)
        entry = {k: peer[k] for k in ("name", "location", "asn", "expected")}
        entry.update(up=up, since=None, handshake=None, tunnel=None, routes=None, latency=None)
        if up:
            entry["since"] = parse_since(found[0]["since"], now, old_since.get(peer["name"]))
            since[peer["name"]] = entry["since"]
            if peer.get("show_routes", True):
                entry["routes"] = {fam: {
                    "imported": sum(p["channels"].get(fam, {}).get("imported", 0) for p in found),
                    "preferred": sum(p["channels"].get(fam, {}).get("preferred", 0) for p in found),
                    "exported": sum(p["channels"].get(fam, {}).get("exported", 0) for p in found),
                    **{key: sum(p["channels"].get(fam, {}).get("updates", {}).get("import_updates", {}).get(key, 0)
                                for p in found) for key in ("received", "filtered")},
                } for fam in ("ipv4", "ipv6")}
                entry["latency"] = next((latency[p] for p in peer["protocols"] if latency.get(p) is not None), None)
        if iface := peer.get("interface"):
            last = wireguard.get(iface, {}).get("handshake", 0)
            entry["handshake"] = ts - last if last else None
            entry["tunnel"] = bool(last) and ts - last < HANDSHAKE_MAX
        entry["history"] = history[peer["name"]] = update_history(old_hist.get(peer["name"], []), up, ts)
        return entry

    peers = [session(p) for p in conf["peers"]]
    # Verbindungen zu den anderen eigenen Routern, von hier aus gesehen
    links = [session({"asn": None, "expected": True, **r["link"]})
             for r in conf.get("remotes", [])]

    rpki = protos.get(conf["rpki_protocol"], {}).get("info", "").startswith("Established")
    def networks(table):
        return tables.get(table, {}).get("networks", 0)

    roas = {"ipv4": networks("dn42_roa"), "ipv6": networks("dn42_roa_v6")}
    routes = {"ipv4": networks("master4"), "ipv6": networks("master6")}
    local = {
        "name": conf.get("name", conf["host"]), "location": conf.get("location"), "host": conf["host"], "reachable": True,
        "bird": bool(bird_out), "bird_info": bird, "origins": len(origins), "rpki": rpki, "roas": roas, "routes": routes,
        "peers": peers,
        "dns": {"name": dns_conf["name"], "up": dns_up, "resolvable": resolvable[1], "zones": len(records),
                "records": sum(n or 0 for n in records.values()), **dns_summary(hours, ts)},
    }
    local["state"] = router_state(local)
    routers, remotes = [local], {}
    for remote in conf.get("remotes", []):
        old = state.get("remotes", {}).get(remote["name"], {})
        try:
            router, remotes[remote["name"]] = remote_router(remote, old, ts)
        except (KeyError, ValueError) as err:  # unerwartete Werte dürfen die Seite nicht anhalten
            print(f"{remote['name']}: {err!r}", file=sys.stderr)
            router, remotes[remote["name"]] = remote_router({**remote, "metrics": "data:,"}, old, ts)
        routers.append(router)

    states = {r["state"] for r in routers}
    if not states & {"ok", "degraded"}:
        overall = "down"
    elif states == {"ok"} and all(l["up"] for l in links) and (cert or not web_conf):
        overall = "ok"
    else:
        overall = "degraded"

    public = state_dir / "public"
    public.mkdir(exist_ok=True)
    write_json(public / "status.json", {
        "generated": ts, "asn": conf["asn"], "overall": overall, "bucket_seconds": BUCKET, "buckets": BUCKETS,
        "routers": routers, "links": links,
        "dn42_web": {"name": web_conf["name"], "cert_expires": cert} if web_conf else None,
    })
    write_json(state_dir / "metrics.json", {
        "generated": ts, "bird": bird, "origins": len(origins),
        "protocols": {name: {
            "type": p["type"], "asn": p.get("asn"), "state": p["state"], "info": p["info"], "latency_ms": latency[name],
            "since": to_unix(parse_since(p["since"], now, proto_since.get(name))), "channels": p["channels"],
        } for name, p in protos.items()},
        "tables": tables, "wireguard": wireguard,
        "nsd": {"up": dns_up, "resolvable": resolvable[1], "stats": raw, "own_checks": checks_total, "records": records},
        "dn42_web": {"cert_expires": cert},
    }, 0o640)
    write_json(state_file, {
        "since": since, "history": history, "remotes": remotes,
        "proto_since": {n: parse_since(p["since"], now, proto_since.get(n)) for n, p in protos.items()},
        "dns": {"raw": raw or old_dns.get("raw", {}), "checks": checks_run + (0 if raw else old_dns.get("checks", 0)),
                "checks_total": checks_total, "hours": hours, "resolvable": resolvable},
    }, 0o640)


def main():
    args = sys.argv[1:]
    if args[0] == "--once":
        collect(*args[1:])
        return
    while True:
        signal.alarm(ROUND_MAX)  # hängt eine Messung, beendet das den Dienst und systemd startet ihn neu
        try:
            collect(*args)
        except Exception as err:  # nächste Minute neu versuchen
            print(f"Messung fehlgeschlagen: {err!r}", file=sys.stderr, flush=True)
        signal.alarm(0)
        time.sleep((SECOND - time.time()) % 60)


if __name__ == "__main__":
    main()
