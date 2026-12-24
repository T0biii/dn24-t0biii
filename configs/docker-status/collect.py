#!/usr/bin/env python3
"""Sammelt den dn42-Zustand für die Statusseite.

Läuft per systemd-Timer auf dem Host und schreibt drei Dateien:

public/status.json  für die Webseite, öffentlich. Hier kommt nur hinein, was main()
                    ausdrücklich einträgt: keine Endpoints, Ports, Schlüssel,
                    Datenmengen und nichts zu privaten Tunneln.
metrics.json        alle Rohwerte für Grafana, nur für root und die Gruppe bird
state.json          Verlauf und Zählerstände für den nächsten Lauf
"""
import json
import os
import re
import socket
import ssl
import struct
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

BUCKET = 900  # 15 Minuten
BUCKETS = 96  # 24 Stunden
HANDSHAKE_MAX = 300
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


def dns_delta(raw, old, checks):
    """Neue Anfragen seit dem letzten Lauf, ohne die eigenen Prüfungen."""
    before = old.get("raw", {})
    if not raw or not before:
        return {}
    if raw.get("time.boot", 0) < before.get("time.boot", 0):
        before = {}  # NSD wurde neu gestartet und zählt wieder ab 0
    delta = {}
    for key, value in raw.items():
        if key == "num.queries" or key.startswith(("num.type.", "num.rcode.")):
            own = checks if key in ("num.queries", "num.type.SOA", "num.rcode.NOERROR") else 0
            delta[key] = max(0, value - before.get(key, 0) - own)
    return delta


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


def write_json(path, data, mode=0o644):
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    tmp.touch(mode=0o600)
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.chmod(mode)
    os.replace(tmp, path)


def main():
    conf = json.loads(Path(sys.argv[1]).read_text())
    state_dir = Path(sys.argv[2])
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
    delta = dns_delta(raw, old_dns, old_dns.get("checks", 0))
    hour = ts - ts % HOUR
    hours = [h for h in old_dns.get("hours", []) if h[0] >= hour - 24 * HOUR]
    if not hours or hours[-1][0] != hour:
        hours.append([hour, {}])
    for key, value in delta.items():
        if value:
            hours[-1][1][key] = hours[-1][1].get(key, 0) + value
    # Erst nach dem Lesen der Zähler selbst fragen, dann passt der Abzug beim nächsten Lauf
    answers = [soa_query(dns_conf["server"], z["name"]) for z in dns_conf["zones"]]
    dns_up = all(ok for ok, _ in answers)
    checks_run = sum(sent for _, sent in answers)
    checks_total = old_dns.get("checks_total", 0) + checks_run
    resolvable = old_dns.get("resolvable")
    if not resolvable or resolvable[0] != hour or not resolvable[1]:
        resolvable = [hour, soa_query(dns_conf["resolver"], dns_conf["zones"][0]["name"], recurse=True)[0]]
    records = {z["name"]: count_records(z["file"]) for z in dns_conf["zones"]}
    # Öffentlich nur volle Stunden, damit einzelne Anfragen nicht zeitlich ablesbar sind
    sums = {}
    for start, counts in hours:
        if start != hour:
            for key, value in counts.items():
                sums[key] = sums.get(key, 0) + value
    full_hours = sum(1 for h in hours if h[0] != hour)
    cert = cert_expiry(web_conf["address"], web_conf["name"], web_conf["ca"]) if web_conf else None

    since, history, peers = {}, {}, []
    for peer in conf["peers"]:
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
        peers.append(entry)

    rpki = protos.get(conf["rpki_protocol"], {}).get("info", "").startswith("Established")
    def networks(table):
        return tables.get(table, {}).get("networks", 0)

    roas = {"ipv4": networks("dn42_roa"), "ipv6": networks("dn42_roa_v6")}
    routes = {"ipv4": networks("master4"), "ipv6": networks("master6")}
    expected = [p for p in peers if p["expected"]]
    if not bird_out or not any(p["up"] for p in expected):
        overall = "down"
    elif all(p["up"] for p in expected) and rpki and all(roas.values()) and all(routes.values()) \
            and dns_up and cert:
        overall = "ok"
    else:
        overall = "degraded"

    public = state_dir / "public"
    public.mkdir(exist_ok=True)
    write_json(public / "status.json", {
        "generated": ts, "host": conf["host"], "asn": conf["asn"], "overall": overall,
        "bird": bool(bird_out), "bird_info": bird, "origins": len(origins), "rpki": rpki, "roas": roas, "routes": routes,
        "bucket_seconds": BUCKET, "buckets": BUCKETS, "peers": peers,
        "dns": {
            "name": dns_conf["name"], "up": dns_up, "resolvable": resolvable[1],
            "zones": len(records), "records": sum(n or 0 for n in records.values()),
            "hours": full_hours, "queries": sums.get("num.queries", 0),
            **{group: {k.removeprefix(f"num.{group}."): v for k, v in sums.items() if k.startswith(f"num.{group}.")}
               for group in ("type", "rcode")},
        },
        "dn42_web": {"name": web_conf and web_conf["name"], "cert_expires": cert},
    })
    write_json(state_dir / "metrics.json", {
        "generated": ts, "bird": bird, "origins": len(origins),
        "protocols": {name: {
            "type": p["type"], "state": p["state"], "info": p["info"], "latency_ms": latency[name],
            "since": to_unix(parse_since(p["since"], now, proto_since.get(name))), "channels": p["channels"],
        } for name, p in protos.items()},
        "tables": tables, "wireguard": wireguard,
        "nsd": {"up": dns_up, "resolvable": resolvable[1], "stats": raw, "own_checks": checks_total, "records": records},
        "dn42_web": {"cert_expires": cert},
    }, 0o640)
    write_json(state_file, {
        "since": since, "history": history,
        "proto_since": {n: parse_since(p["since"], now, proto_since.get(n)) for n, p in protos.items()},
        "dns": {"raw": raw or old_dns.get("raw", {}), "checks": checks_run + (0 if raw else old_dns.get("checks", 0)),
                "checks_total": checks_total, "hours": hours, "resolvable": resolvable},
    }, 0o640)


if __name__ == "__main__":
    main()
