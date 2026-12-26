"""Ablauf gegen echtes WireGuard, BIRD und nftables, wird von run.sh gestartet."""
import json
import os
import re
import subprocess
import time

W, REPO = os.environ["W"], os.environ["REPO"]


def sh(cmd, data=None):
    return subprocess.run(cmd, shell=True, input=data, capture_output=True, text=True, check=True).stdout


def ask(action, **args):
    p = subprocess.run([f"{REPO}/configs/dn42-admin/agent.py", "--config", f"{W}/agent.json"],
                       input=json.dumps({"action": action, **args}) + "\n", capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    r = json.loads(p.stdout)
    for secret in secrets():
        assert secret not in p.stdout + p.stderr, "Geheimer Schlüssel in der Ausgabe"
    if not r["ok"] and "Interner" in r["error"]:
        raise AssertionError(p.stderr)
    return r


def secrets():
    out = set()
    for f in os.listdir("/etc/wireguard"):
        t = open(f"/etc/wireguard/{f}").read()
        out |= {t.strip()} if f.endswith((".key", ".psk")) else set(re.findall(r"(?:PrivateKey|PresharedKey) = (\S+)", t))
    return out


def change(action, **args):
    p = ask(action, **args)
    assert p["ok"], p
    r = ask(action, **args, apply=True, base=p["base"])
    assert r["ok"], r
    return p, r


def refused(action, text, **args):
    r = ask(action, **args)
    assert not r["ok"] and text in r["error"], r


def tree():
    out = {}
    for root in ("/etc/bird", "/etc/wireguard", W + "/zones"):
        for d, _, fs in os.walk(root):
            out |= {f"{d}/{f}": open(f"{d}/{f}").read() for f in fs}
    return out | {f: open(f).read() for f in (W + "/dn42.nft", W + "/peers.json")}


def peer(name):
    return next((p for p in ask("status")["peers"] if p["name"] == name), None)


def step(text):
    print("ok:", text, flush=True)


# --- Anlegen mit echter Gegenstelle ---
start = tree()
s = ask("status")
assert s["ok"] and s["next_port"] == 42203 and [p["name"] for p in s["peers"]] == ["sidereal"], s
d = ask("draft", name="test-peer")
assert d["ok"] and d["port"] == 42203, d
refused("draft", "gibt es schon", name="test-peer")
key, psk = sh("wg genkey").strip(), sh("wg genpsk").strip()
new = dict(name="test-peer", title="Test", location="Labor", asn="4242420001", endpoint="10.99.0.2:5000",
           neighbor="fe80::9", peer_key=sh("wg pubkey", key).strip(), psk=psk, mtu="1420", latency="1", bandwidth="25")
p, _ = change("peer-add", **new)
assert psk not in json.dumps(p) and "fe80::9" in p["preview"]
open(W + "/peer/k", "w").write(key), open(W + "/peer/p", "w").write(psk)
sh(f"""ip -n peer link add w0 type wireguard
ip netns exec peer wg set w0 listen-port 5000 private-key {W}/peer/k peer {d['public_key']} preshared-key {W}/peer/p \
 endpoint 10.99.0.1:42203 allowed-ips fe80::/64,172.20.0.0/14,fd00::/8 persistent-keepalive 1
ip -n peer link set w0 up; ip -n peer addr add fe80::9/128 peer fe80::e0ef:e7e3 dev w0""")
open(W + "/peer/bird.conf", "w").write("""router id 10.99.0.2; protocol device {}
protocol static { route fd99:1:2::/48 unreachable; ipv6; }
protocol bgp r1 { local fe80::9 as 4242420001; neighbor fe80::e0ef:e7e3 as 4242422449; interface "w0"; direct; connect delay time 1;
 ipv4 { import all; export none; extended next hop on; }; ipv6 { import all; export all; }; }""")
sh(f"ip netns exec peer bird -c {W}/peer/bird.conf -s {W}/peer/ctl")
for _ in range(40):
    q = peer("test-peer")
    if all(c["ok"] for c in q["checks"]):
        break
    time.sleep(1)
assert all(c["ok"] for c in q["checks"]), q
assert q["sessions"][0]["info"] == "Established" and q["psk"] and '"test-peer"' in sh("nft list ruleset")
assert oct(os.stat("/etc/wireguard/test-peer.key").st_mode)[-3:] == "600"
assert oct(os.stat("/etc/bird/peers/test-peer.conf").st_mode)[-3:] == "644"  # BIRD läuft ohne root
r = ask("ping", name="test-peer")
assert r["ms"] is not None and r["latency"] <= 3, r
step("Peer vorbereitet und angelegt, Handshake, BGP Established, Firewall, Ping")

assert ask("session", name="test_peer", do="disable")["ok"] and peer("test-peer")["sessions"][0]["state"] == "down"
assert ask("session", name="test_peer", do="enable")["ok"]
refused("session", "Nur BGP", name="ibgp_dn42_02", do="disable")
assert ask("tunnel", name="test-peer", do="off")["ok"] and not peer("test-peer")["up"]
# Ein ausgeschalteter Tunnel bleibt beim Ändern aus
change("peer-edit", name="test-peer", mtu="1400")
assert not os.path.exists("/sys/class/net/test-peer")
assert ask("tunnel", name="test-peer", do="on")["ok"] and peer("test-peer")["up"]
step("Session und Tunnel schalten")

# --- Ändern, auch bei altem Format ---
other = sh("wg genkey | wg pubkey").strip()
change("peer-edit", name="sidereal", endpoint="[2001:db8::1]:5", neighbor="fe80::77", latency="5", peer_key=other,
       psk=sh("wg genpsk").strip(), title="Neu", port="42250")
t = open("/etc/wireguard/sidereal.conf").read()
assert "peer fe80::77\n" in t and "# von Hand ergänzt" in t and other in t and "Endpoint = [2001:db8::1]:5" in t, t
b = open("/etc/bird/peers/sidereal.conf").read()
assert "neighbor fe80::77 as" in b and b.count("(5,24,33)") == 4
q = peer("sidereal")
assert q["title"] == "Neu" and q["psk"] and q["port"] == "42250" and q["up"], q
change("peer-edit", name="sidereal", psk="", endpoint="")
assert not peer("sidereal")["psk"] and peer("sidereal")["endpoint"] is None
change("peer-edit", name="test-peer", psk="")
assert not os.path.exists("/etc/wireguard/test-peer.psk") and "preshared" not in open("/etc/wireguard/test-peer.conf").read()
sh(f"ip netns exec peer wg set w0 peer {d['public_key']} preshared-key /dev/null")
step("Peers ändern, von Hand ergänzte Zeilen bleiben")

# --- Eingaben, die nie in eine Datei gelangen dürfen ---
for k, v in {"name": "a;reboot", "endpoint": "x:1\nPostUp = id", "neighbor": "fe80::1; }", "asn": "1 }", "peer_key": "x",
             "title": "a\nb", "psk": "kurz", "latency": "0", "mtu": "9", "port": "42250"}.items():
    r = ask("peer-add", **{**new, "name": "bad", k: v})
    assert not r["ok"], (k, r)
for n in ("dn42-02", "handy", "../bird/bird", "lo"):
    assert not ask("peer-delete", name=n)["ok"]
refused("peer-add", "nicht auflösen", **{**new, "name": "bad", "endpoint": "gibt-es-nicht.invalid:1"})
refused("nope", "Unbekannte Aktion")
refused("show", "erwartet", what="route", target="1.1.1.1 all; configure")
assert ask("show", what="route", target="172.20.0.53")["ok"]
step("Ungültige Eingaben abgelehnt")

# --- Fehler beim Übernehmen: alter Stand kommt zurück ---
before = tree()
bad = {**new, "name": "bgp", "neighbor": "fe80::8"}  # Schlüsselwort in BIRD
r = ask("peer-add", **bad)
assert not r["ok"] and "bird" in r["error"], r
assert tree() == before
real = sh("which birdc").strip()
open(W + "/bin/birdc", "w").write(f'#!/bin/bash\n[ "$1" != configure ] || [ -e {W}/broke ] || {{ touch {W}/broke; echo kaputt; exit 0; }}\nexec {real} "$@"\n')
os.chmod(W + "/bin/birdc", 0o755)
p = ask("peer-add", **{**new, "name": "fails", "neighbor": "fe80::8"})
r = ask("peer-add", **{**new, "name": "fails", "neighbor": "fe80::8"}, apply=True, base=p["base"])
os.unlink(W + "/bin/birdc")
assert not r["ok"] and "wiederhergestellt" in r["error"], r
assert tree() == before and not os.path.exists("/sys/class/net/fails") and '"fails"' not in sh("nft list ruleset")
assert not os.path.exists(W + "/state/en-fails")
p = ask("peer-edit", name="sidereal", mtu="1300")
change("peer-edit", name="sidereal", mtu="1350")
refused("peer-edit", "seit der Vorschau", name="sidereal", mtu="1300", apply=True, base=p["base"])
step("Fehlgeschlagene Änderung zurückgerollt, veraltete Vorschau abgelehnt")

# --- DNS ---
Z, R4 = "t0biii.dn42", "16/28.124.22.172.in-addr.arpa"
zone = lambda n: next(z for z in ask("dns-list")["zones"] if z["name"] == n)
has = lambda z, *x: any((r["name"], r["type"], r["value"]) == x for r in zone(z)["records"])
serial = zone(Z)["serial"]
change("dns-change", zone=Z, new={"name": "web", "type": "A", "value": "172.22.124.26"}, ptr=True)
change("dns-change", zone=Z, new={"name": "web.t0biii.dn42", "type": "AAAA", "value": "fd5d:e0ef:e7e3::26"}, ptr=True)
assert has(Z, "web", "A", "172.22.124.26") and has(R4, "26", "PTR", "web.t0biii.dn42.")
assert any(r["value"] == "web.t0biii.dn42." for r in zone("3.e.7.e.f.e.0.e.d.5.d.f.ip6.arpa")["records"])
assert int(zone(Z)["serial"]) > int(serial)
change("dns-change", zone=Z, old={"name": "web", "type": "A", "value": "172.22.124.26"},
       new={"name": "web", "type": "A", "value": "172.22.124.27"}, ptr=True)
assert has(R4, "27", "PTR", "web.t0biii.dn42.") and not has(R4, "26", "PTR", "web.t0biii.dn42.")
# Erste Zeile eines Namens löschen, die zweite ohne Namen muss ihren behalten
change("dns-change", zone=Z, old={"name": "status", "type": "A", "value": "172.22.124.19"}, ptr=True)
assert has(Z, "status", "AAAA", "fd5d:e0ef:e7e3::80") and not has(Z, "status", "A", "172.22.124.19")
assert has(Z, "router2", "AAAA", "fd5d:e0ef:e7e3::30")
change("dns-change", zone=Z, new={"name": "@", "type": "TXT", "value": "hallo; welt (test)"})
assert has(Z, "@", "TXT", '"hallo; welt (test)"')
change("dns-change", zone=Z, new={"name": "www", "type": "CNAME", "value": "web.t0biii.dn42"})
refused("dns-change", "CNAME", zone=Z, new={"name": "www", "type": "A", "value": "172.22.124.27"})
refused("dns-change", "Registry", zone=Z, old={"name": "ns1", "type": "A", "value": "172.22.124.24"})
refused("dns-change", "Registry", zone=Z, new={"name": "ns1", "type": "A", "value": "172.22.124.27"})
refused("dns-change", "Name", zone=Z, new={"name": "a b\n$INCLUDE /etc/shadow", "type": "A", "value": "172.22.124.27"})
refused("dns-change", "TXT", zone=Z, new={"name": "t", "type": "TXT", "value": 'x"\nq IN A 1.1.1.1'})
conf = open(W + "/unbound.conf").read()
change("local-change", zone=Z, new={"name": "intern", "type": "A", "value": "172.22.124.28"})
change("local-change", zone=Z, new={"name": "intern", "type": "AAAA", "value": "fd5d:e0ef:e7e3::28"})
change("local-change", zone=Z, old={"name": "intern", "type": "A", "value": "172.22.124.28"},
       new={"name": "intern", "type": "A", "value": "172.22.124.29"})
t = open(W + "/unbound.conf").read()
assert t.count('"intern.t0biii.dn42." redirect') == 1 and "intern.t0biii.dn42. A 172.22.124.29" in t and "124.28" not in t
assert has(Z, "intern", "AAAA", "fd5d:e0ef:e7e3::28") and has(Z, "admin", "A", "172.22.124.25")
assert "intern" not in open(W + "/zones/t0biii.dn42.zone").read()
for r in (("A", "172.22.124.29"), ("AAAA", "fd5d:e0ef:e7e3::28")):
    change("local-change", zone=Z, old={"name": "intern", "type": r[0], "value": r[1]})
assert open(W + "/unbound.conf").read() == conf
refused("local-change", "gesperrt", zone=Z, old={"name": "admin", "type": "A", "value": "172.22.124.25"})
refused("local-change", "öffentlichen Zone", zone=Z, new={"name": "router", "type": "A", "value": "172.22.124.29"})
refused("local-change", "ganze Zone", zone=Z, new={"name": "@", "type": "A", "value": "172.22.124.29"})
step("DNS mit Reverse-Einträgen und Seriennummer")

# --- Entfernen und alles zurücknehmen ---
change("peer-delete", name="test-peer")
assert peer("test-peer") is None and not os.path.exists("/sys/class/net/test-peer") and '"test-peer"' not in sh("nft list ruleset")
h = ask("history")["changes"]
assert h[0]["title"] == "test-peer: Peer entfernt" and h[0]["undo"]
change("undo", id=h[0]["id"])
for _ in range(150):
    # BIRD wartet nach einem Abbruch bis zu einer Minute
    if all(c["ok"] for c in peer("test-peer")["checks"]):
        break
    time.sleep(1)
assert all(c["ok"] for c in peer("test-peer")["checks"]), peer("test-peer")
last = zone(Z)["serial"]
for h in h[1:]:
    change("undo", id=h["id"])
now = tree()
norm = lambda k, v: json.loads(v) if k.endswith("json") else re.sub(r"\b20\d{8}\b", "SERIAL", v)
assert {k: norm(k, v) for k, v in now.items()} == {k: norm(k, v) for k, v in start.items()}
assert int(zone(Z)["serial"]) >= int(last)
assert peer("sidereal")["up"]
step("Peer entfernt und wiederhergestellt, danach jede Änderung bis zum Anfang zurückgenommen")
