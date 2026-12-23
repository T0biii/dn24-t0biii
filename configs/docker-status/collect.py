#!/usr/bin/env python3
"""Sammelt den dn42-Zustand für die Statusseite.

Läuft per systemd-Timer auf dem Host. Der Webcontainer bekommt nur die fertige
JSON-Datei zu sehen, keinen Zugriff auf BIRD, WireGuard oder Docker.
In die Ausgabe kommen nur die unten gebauten Felder, keine IPs, Ports oder Schlüssel.
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

BUCKET = 900  # 15 Minuten
BUCKETS = 96  # 24 Stunden
HANDSHAKE_MAX = 300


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
            chan = cur["channels"].setdefault(m[1], {"up": False, "imported": 0, "exported": 0})
        elif chan is not None and (m := re.match(r"    State:\s+(\S+)", line)):
            chan["up"] = m[1] == "UP"
        elif chan is not None and (m := re.match(r"    Routes:\s+(\d+) imported,(?: \d+ filtered,)? (\d+) exported", line)):
            chan["imported"], chan["exported"] = int(m[1]), int(m[2])
    return protos


def parse_tables(text):
    """`birdc show route count` in {tabelle: anzahl netze} zerlegen."""
    return {m[2]: int(m[1]) for m in re.finditer(r"for (\d+) networks in table (\S+)", text)}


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


def update_history(history, ok, ts):
    """Pro 15 Minuten [Beginn, erfolgreiche Prüfungen, alle Prüfungen]."""
    start = ts - ts % BUCKET
    if not history or history[-1][0] != start:
        history.append([start, 0, 0])
    history[-1][1] += int(ok)
    history[-1][2] += 1
    return [b for b in history if b[0] > start - BUCKET * BUCKETS]


def write_json(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.chmod(0o644)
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
    now, ts = datetime.now().astimezone(), int(time.time())

    bird_out = run("/usr/sbin/birdc", "-r", "show", "protocols", "all")
    protos = parse_protocols(bird_out or "")
    tables = parse_tables(run("/usr/sbin/birdc", "-r", "show", "route", "count") or "")
    handshakes = {}
    for line in (run("/usr/bin/wg", "show", "all", "latest-handshakes") or "").splitlines():
        iface, _, when = line.split("\t")
        handshakes[iface] = max(int(when), handshakes.get(iface, 0))

    since, history, peers = {}, {}, []
    for peer in conf["peers"]:
        found = [protos[p] for p in peer["protocols"] if p in protos]
        up = bool(found) and all(p["info"].startswith("Established") for p in found)
        entry = {k: peer[k] for k in ("name", "location", "asn", "expected")}
        entry.update(up=up, since=None, handshake=None, tunnel=None, routes=None)
        if up:
            entry["since"] = parse_since(found[0]["since"], now, old_since.get(peer["name"]))
            since[peer["name"]] = entry["since"]
            if peer.get("show_routes", True):
                entry["routes"] = {
                    fam: sum(p["channels"].get(fam, {}).get("imported", 0) for p in found) for fam in ("ipv4", "ipv6")
                }
        if iface := peer.get("interface"):
            last = handshakes.get(iface, 0)
            entry["handshake"] = ts - last if last else None
            entry["tunnel"] = bool(last) and ts - last < HANDSHAKE_MAX
        entry["history"] = history[peer["name"]] = update_history(old_hist.get(peer["name"], []), up, ts)
        peers.append(entry)

    rpki = protos.get(conf["rpki_protocol"], {}).get("info", "").startswith("Established")
    roas = {"ipv4": tables.get("dn42_roa", 0), "ipv6": tables.get("dn42_roa_v6", 0)}
    routes = {"ipv4": tables.get("master4", 0), "ipv6": tables.get("master6", 0)}
    expected = [p for p in peers if p["expected"]]
    if not bird_out or not any(p["up"] for p in expected):
        overall = "down"
    elif all(p["up"] for p in expected) and rpki and all(roas.values()) and all(routes.values()):
        overall = "ok"
    else:
        overall = "degraded"

    public = state_dir / "public"
    public.mkdir(exist_ok=True)
    write_json(public / "status.json", {
        "generated": ts, "host": conf["host"], "asn": conf["asn"], "overall": overall,
        "bird": bool(bird_out), "rpki": rpki, "roas": roas, "routes": routes,
        "bucket_seconds": BUCKET, "buckets": BUCKETS, "peers": peers,
    })
    write_json(state_file, {"since": since, "history": history})


if __name__ == "__main__":
    main()
