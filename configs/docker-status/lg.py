#!/usr/bin/env python3
"""Looking Glass für die Statusseite.

Nimmt über dn42-lg.socket Anfragen an und kennt genau drei Abfragen: route, ping
und trace. Das Ziel muss eine gültige IP oder ein Präfix sein und geht nie durch
eine Shell. ping und trace laufen nur zu fremden dn42-Adressen, für die BIRD eine
Route hat.

Aufruf: lg.py eigener-name [anderer-router=http://adresse:port ...]
Anfragen für einen anderen Router prüft diese Instanz zuerst selbst und gibt sie dann
an lg.py dort weiter. Das Limit pro Besucher setzt nginx auf Router 1 für alle Router.
"""
import ipaddress
import json
import re
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, urlencode, urlsplit

DN42 = [ipaddress.ip_network(n) for n in ("172.20.0.0/14", "172.31.0.0/16", "10.0.0.0/8", "fd00::/8")]
# Ohne 10.0.0.0/8, weil dort auch Netze des Hosters liegen können
PROBE = [ipaddress.ip_network(n) for n in ("172.20.0.0/14", "172.31.0.0/16", "fd00::/8")]
OWN = [ipaddress.ip_network(n) for n in ("172.22.124.16/28", "fd5d:e0ef:e7e3::/48")]
MAX_OUTPUT = 20000
SLOTS = threading.BoundedSemaphore(3)
NAME = sys.argv[1] if len(sys.argv) > 1 else ""
REMOTES = dict(arg.split("=", 1) for arg in sys.argv[2:])


class Refused(Exception):
    def __init__(self, status, text):
        super().__init__(text)
        self.status = status


def within(net, allowed):
    return any(net.version == a.version and net.subnet_of(a) for a in allowed)


def run(cmd, timeout):
    try:
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Refused(504, "Die Abfrage hat zu lange gedauert.") from None
    except OSError as err:
        print(f"{cmd[0]}: {err}", file=sys.stderr)
        raise Refused(500, "Die Abfrage ist auf diesem Router nicht möglich.") from None
    return res.stdout[:MAX_OUTPUT]


def parse_target(kind, raw):
    if len(raw) > 50 or not re.fullmatch(r"[0-9a-fA-F:.]+(/\d{1,3})?", raw):
        raise Refused(400, "Bitte eine IP-Adresse oder ein Präfix angeben, keinen Namen.")
    try:
        net = ipaddress.ip_network(raw, strict=False)
    except ValueError:
        raise Refused(400, "Das ist keine gültige IP-Adresse und kein gültiges Präfix.") from None
    if not within(net, DN42):
        raise Refused(400, "Nur Adressen aus dem dn42 sind möglich.")
    if kind != "route":
        if "/" in raw:
            raise Refused(400, "Ping und Traceroute brauchen eine einzelne IP-Adresse.")
        if within(net, OWN) or not within(net, PROBE):
            raise Refused(400, "Zu dieser Adresse sind Ping und Traceroute gesperrt.")
    return net


def show_route(net, *opts):
    target = str(net.network_address) if net.prefixlen == net.max_prefixlen else str(net)
    out = run(["/usr/sbin/birdc", "-r", "show", "route", "for", target,
               "table", f"master{net.version}", *opts], 10)
    lines = [l for l in out.splitlines() if not re.match(r"BIRD .* ready\.|Access restricted", l)]
    return "\n".join(lines).strip()


def query(kind, raw):
    net = parse_target(kind, raw)
    if kind == "route":
        return show_route(net, "all")
    # Ohne dn42-Route ginge das Paket über die Default-Route ins Internet
    if " unicast [" not in show_route(net, "primary"):
        raise Refused(404, "Für diese Adresse gibt es keine Route im dn42.")
    addr = str(net.network_address)
    if kind == "ping":
        return run(["/usr/bin/ping", "-n", "-c", "4", "-i", "0.3", "-W", "1", addr], 10)
    return run(["/usr/bin/traceroute", "-n", "-I", "-q", "1", "-w", "1", "-m", "20", addr], 25)


def forward(router, kind, raw):
    """Abfrage auf einem anderen eigenen Router ausführen lassen."""
    parse_target(kind, raw)
    url = f"{REMOTES[router]}/?{urlencode({'type': kind, 'target': raw, 'router': router})}"
    try:
        try:
            res = urllib.request.urlopen(url, timeout=36)
        except urllib.error.HTTPError as err:  # abgelehnte Abfrage, der Grund steht in der Antwort
            res = err
        with res:
            status, body = res.status, json.loads(res.read(200_000))
        if status == 200:
            return str(body["output"])[:MAX_OUTPUT]
        reason = str(body["error"])
    except (OSError, ValueError, KeyError, TypeError) as err:
        print(f"{router}: {err!r}", file=sys.stderr)
        raise Refused(502, f"{router} ist gerade nicht erreichbar.") from None
    raise Refused(status, reason)


class Handler(BaseHTTPRequestHandler):
    server_version = "lg"
    sys_version = ""
    timeout = 10

    def do_GET(self):
        params = parse_qs(urlsplit(self.path).query)
        kind, target = (params.get(k, [""])[0].strip() for k in ("type", "target"))
        router = params.get("router", [NAME])[0]
        try:
            if kind not in ("route", "ping", "trace"):
                raise Refused(400, "Unbekannte Abfrage.")
            if router != NAME and router not in REMOTES:
                raise Refused(400, "Unbekannter Router.")
            if not SLOTS.acquire(blocking=False):
                raise Refused(503, "Gerade laufen zu viele Abfragen. Bitte gleich noch einmal versuchen.")
            try:
                status, body = 200, {"output": query(kind, target) if router == NAME else forward(router, kind, target)}
            finally:
                SLOTS.release()
        except Refused as err:
            status, body = err.status, {"error": str(err)}
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass  # keine Abfragen protokollieren


class Server(ThreadingMixIn, HTTPServer):
    address_family = socket.AF_UNIX
    daemon_threads = True


if __name__ == "__main__":
    server = Server("", Handler, bind_and_activate=False)
    server.socket.close()
    server.socket = socket.socket(fileno=3)  # von systemd geöffnet
    server.serve_forever()
