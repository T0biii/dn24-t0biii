#!/usr/bin/env python3
"""Schreibt die dn42-Werte als Metriken für node-exporter (Textfile Collector).

BIRD, WireGuard und NSD fragt schon collect.py der Statusseite ab, hier wird nur dessen
metrics.json umgewandelt. Dazu kommen der eigene Resolver und die Container.
Vom Resolver werden nur Summen gelesen, nie abgefragte Namen.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

MAX_AGE = 180  # ältere Werte weglassen, dann zeigt Grafana eine Lücke statt alter Zahlen
CGROUP = Path("/sys/fs/cgroup/system.slice")

lines, seen = [], set()


def add(name, value, kind="gauge", /, **labels):
    if value is None:
        return
    if name not in seen:
        seen.add(name)
        lines.append(f"# TYPE {name} {kind}")
    text = ",".join(f"{k}={json.dumps(str(v), ensure_ascii=False)}" for k, v in labels.items())
    lines.append(f"{name}{{{text}}} {float(value)!r}")


def total(name, value, /, **labels):
    add(name, value, "counter", **labels)


def run(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=True).stdout
    except (OSError, subprocess.SubprocessError) as err:
        print(f"{cmd[0]}: {err}", file=sys.stderr)
        return ""


def query_types(stats, server, prefix):
    """Anfragen je Typ. Typen ohne eine einzige Anfrage bleiben weg."""
    for key, value in stats.items():
        if key.startswith(prefix) and value:
            total("dn42_dns_queries_by_type_total", value, server=server, type=key[len(prefix):])


def answers(stats, server, prefix):
    for key, value in stats.items():
        if key.startswith(prefix):
            total("dn42_dns_answers_total", value, server=server, rcode=key[len(prefix):])


def status(data, peers):
    by_proto = {proto: p for p in peers for proto in p["protocols"]}
    by_iface = {p["interface"]: p for p in peers if p.get("interface")}

    bird = data.get("bird") or {}
    add("dn42_bird_up", bool(bird))
    if bird:
        add("dn42_bird_info", 1, version=bird.get("version"), router_id=bird.get("router_id"))
        add("dn42_bird_start_seconds", bird.get("boot"))
        add("dn42_bird_reconfigured_seconds", bird.get("reconfigured"))
        add("dn42_bird_memory_bytes", bird.get("memory_bytes"))
    add("dn42_origins", data.get("origins"))

    for proto, p in (data.get("protocols") or {}).items():
        if p["type"] not in ("BGP", "RPKI"):
            continue
        peer = by_proto.get(proto, {})
        who = {"peer": peer.get("name", proto), "type": p["type"]}
        up = p["info"].startswith("Established")
        add("dn42_session_up", up, **who)
        add("dn42_session_expected", peer.get("expected", True), **who)
        add("dn42_session_start_seconds", p["since"] if up else None, **who)
        add("dn42_peer_latency_seconds", p["latency_ms"] / 1000 if p.get("latency_ms") is not None else None, **who)
        for family, chan in p["channels"].items():
            for kind in ("imported", "filtered", "exported", "preferred"):
                add("dn42_peer_routes", chan.get(kind), **who, family=family, kind=kind)
            add("dn42_peer_import_limit", chan.get("import_limit"), **who, family=family)
            for direction, results in chan.get("updates", {}).items():
                for result, value in results.items():
                    total("dn42_peer_updates_total", value, **who, family=family, direction=direction, result=result)

    for table, t in (data.get("tables") or {}).items():
        add("dn42_table_routes", t["routes"], table=table)
        add("dn42_table_networks", t["networks"], table=table)

    for iface, w in (data.get("wireguard") or {}).items():
        who = {"interface": iface, "peer": by_iface.get(iface, {}).get("name", iface)}
        add("dn42_wireguard_handshake_seconds", w["handshake"] or None, **who)
        total("dn42_wireguard_receive_bytes_total", w["rx_bytes"], **who)
        total("dn42_wireguard_transmit_bytes_total", w["tx_bytes"], **who)

    nsd = data.get("nsd") or {}
    add("dn42_dns_up", nsd.get("up", False), server="ns1")
    add("dn42_dns_resolvable", nsd.get("resolvable"))
    stats = nsd.get("stats") or {}
    total("dn42_dns_queries_total", stats.get("num.queries"), server="ns1")
    total("dn42_dns_own_checks_total", nsd.get("own_checks"))
    total("dn42_dns_dropped_total", stats.get("num.dropped"), server="ns1")
    query_types(stats, "ns1", "num.type.")
    answers(stats, "ns1", "num.rcode.")
    for zone, count in (nsd.get("records") or {}).items():
        add("dn42_dns_records", count, zone=zone)
    add("dn42_web_cert_expires_seconds", (data.get("dn42_web") or {}).get("cert_expires"))


def resolver():
    out = run("/usr/bin/docker", "exec", "dn42resolver", "unbound-control", "stats_noreset")
    stats = {}
    for line in out.splitlines():
        key, _, value = line.partition("=")
        if not key.startswith(("thread", "histogram")):
            stats[key] = float(value)
    add("dn42_dns_up", bool(stats), server="resolver")
    if not stats:
        return
    total("dn42_dns_queries_total", stats["total.num.queries"], server="resolver")
    total("dn42_resolver_cache_hits_total", stats["total.num.cachehits"])
    total("dn42_resolver_cache_misses_total", stats["total.num.cachemiss"])
    total("dn42_resolver_dnssec_total", stats["num.answer.secure"], result="secure")
    total("dn42_resolver_dnssec_total", stats["num.answer.bogus"], result="bogus")
    add("dn42_resolver_recursion_seconds", stats["total.recursion.time.avg"], stat="avg")
    add("dn42_resolver_recursion_seconds", stats["total.recursion.time.median"], stat="median")
    add("dn42_resolver_cache_entries", stats["msg.cache.count"], cache="message")
    add("dn42_resolver_cache_entries", stats["rrset.cache.count"], cache="rrset")
    query_types(stats, "resolver", "num.query.type.")
    answers(stats, "resolver", "num.answer.rcode.")


def containers():
    out = run("/usr/bin/docker", "ps", "-a", "--no-trunc", "--format", "{{.ID}} {{.Names}} {{.State}}")
    for line in out.splitlines():
        cid, name, state = line.split()
        if not name.startswith("dn42"):
            continue
        add("dn42_container_up", state == "running", name=name)
        group = CGROUP / f"docker-{cid}.scope"
        try:
            cpu = dict(row.split() for row in (group / "cpu.stat").read_text().splitlines())
            memory = int((group / "memory.current").read_text())
            limit = (group / "memory.max").read_text().strip()
        except OSError:
            continue  # läuft nicht
        total("dn42_container_cpu_seconds_total", int(cpu["usage_usec"]) / 1e6, name=name)
        add("dn42_container_memory_bytes", memory, name=name)
        add("dn42_container_memory_limit_bytes", None if limit == "max" else int(limit), name=name)


def main():
    source, peers_file, target = map(Path, sys.argv[1:4])
    try:
        data = json.loads(source.read_text())
        peers = json.loads(peers_file.read_text())["peers"]
        add("dn42_collect_timestamp_seconds", data["generated"])
        if time.time() - data["generated"] < MAX_AGE:
            status(data, peers)
    except (OSError, ValueError) as err:
        print(f"{source}: {err}", file=sys.stderr)
    resolver()
    containers()
    # Prometheus will alle Zeilen einer Metrik am Stück
    lines.sort(key=lambda s: (s.split()[2] if s[0] == "#" else s.split("{")[0], s[0] != "#"))
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    tmp.chmod(0o644)
    os.replace(tmp, target)


if __name__ == "__main__":
    main()
