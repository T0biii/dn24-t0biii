#!/usr/bin/python3 -I
"""Weboberfläche zur Verwaltung der dn42-Router. Läuft ohne root auf Router 1.

Prüft Anmeldung und Herkunft und reicht Anfragen an die Agenten weiter: auf Router 1 über
einen Unix-Socket, in Wien per SSH mit einem Schlüssel, der dort nur den Agenten starten darf.
"""
import base64
import getpass
import hashlib
import hmac
import http.client
import json
import os
import pwd
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlencode, urlsplit

CONFIG = "/etc/dn42-admin/web.json"
SITE = os.path.join(os.path.dirname(os.path.realpath(__file__)), "site")
FILES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
         "/style.css": ("style.css", "text/css"),
         "/dn42-root-ca.crt": ("dn42-root-ca.crt", "application/x-x509-ca-cert")}
MAX_BODY = 32 * 1024
IDLE, LIFETIME = 3600, 12 * 3600
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}

HTTPS_ON = False
sessions, lock = {}, threading.Lock()
login_lock, blocked = threading.Lock(), {"fails": 0, "until": 0.0}
slots = threading.BoundedSemaphore(8)
logins = {}  # begonnene Anmeldungen über einen Anbieter, nach state
LOGIN_TIME, MAX_LOGINS = 600, 20


def make_hash(password):
    salt = secrets.token_bytes(16)
    return ":".join(base64.b64encode(x).decode() for x in (salt, hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)))


def password_ok(password, stored):
    salt, want = (base64.b64decode(x) for x in stored.strip().split(":"))
    return hmac.compare_digest(hashlib.scrypt(password.encode(), salt=salt, **SCRYPT), want)


def ask_agent(router, request):
    data = json.dumps(request).encode() + b"\n"
    try:
        if "socket" in router:
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(120)
                s.connect(router["socket"])
                s.sendall(data)
                s.shutdown(socket.SHUT_WR)
                raw = b"".join(iter(lambda: s.recv(65536), b""))
        else:
            raw = subprocess.run(router["command"], input=data, capture_output=True, timeout=120).stdout
        return json.loads(raw)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        print(f"{router['name']}: {type(e).__name__}", file=sys.stderr, flush=True)
        return {"ok": False, "offline": True,
                "error": f"{router['name']} antwortet nicht. Bei Änderungen vor einem neuen Versuch den Stand prüfen."}


class Refused(Exception):
    """Anmeldung über einen Anbieter abgelehnt: Kennung für die Seite, Grund fürs Journal."""

    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code


def credentials(name):
    """Client-ID und Secret, oder None, solange der Anbieter nicht eingerichtet ist."""
    try:
        with open(os.path.join(CFG["oauth"]["dir"], name + ".json"), encoding="utf-8") as f:
            data = json.load(f)
        return data["client_id"], data["client_secret"]
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"{name}: Zugangsdaten nicht lesbar ({type(e).__name__})", file=sys.stderr, flush=True)
        return None


def fetch(provider, url, form=None, auth=None):
    """HTTPS nur zum Host des Anbieters, ohne Weiterleitungen."""
    want, got = urlsplit(provider["url"]), urlsplit(url)
    if got.scheme != "https" or got.netloc != want.netloc:
        raise Refused("anbieter", f"unerwartete Adresse {url[:100]!r}")
    ca = provider.get("ca") or (os.path.join(SITE, "dn42-root-ca.crt") if got.hostname.endswith(".dn42") else None)
    headers = {"Accept": "application/json", "User-Agent": "dn42-admin"}
    if auth:
        headers["Authorization"] = auth
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        conn = http.client.HTTPSConnection(got.hostname, got.port, timeout=10, context=ssl.create_default_context(cafile=ca))
        try:
            conn.request("GET" if form is None else "POST", got.path or "/", form and urlencode(form), headers)
            answer = conn.getresponse()
            raw = answer.read(256 * 1024)
        finally:
            conn.close()
        data = json.loads(raw) if answer.status == 200 else None
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise Refused("anbieter", f"{got.path}: {type(e).__name__}") from None
    if not isinstance(data, dict):
        raise Refused("anbieter", f"{got.path}: Status {answer.status}")
    return data


def discover(provider):
    meta = fetch(provider, provider["url"] + "/.well-known/openid-configuration")
    if meta.get("issuer") != provider["issuer"]:
        raise Refused("anbieter", "falscher issuer in der Konfiguration")
    return meta


def text(data, key):
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise Refused("anbieter", f"{key} fehlt in der Antwort")
    return value


def identity(provider, client, meta, code, login):
    """Tauscht den Code ein und liefert die dn42-Angaben zum angemeldeten Konto."""
    form, basic = {"grant_type": "authorization_code", "code": code, "redirect_uri": login["redirect_uri"],
                   "code_verifier": login["verifier"]}, None
    if provider.get("secret_in_body"):  # client_secret_post, sonst client_secret_basic
        form.update(client_id=client[0], client_secret=client[1])
    else:
        basic = "Basic " + base64.b64encode(":".join(quote(x, safe="") for x in client).encode()).decode()
    answer = fetch(provider, text(meta, "token_endpoint"), form, basic)
    # Das Token kommt über TLS direkt vom Anbieter. Dann darf die Prüfung des Zertifikats
    # die der Signatur ersetzen (OpenID Connect Core 3.1.3.7, Punkt 6).
    try:
        part = text(answer, "id_token").split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        aud = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
        valid = claims["iss"] == provider["issuer"] and aud == [client[0]] \
            and claims.get("azp", client[0]) == client[0] and claims["exp"] > time.time() - 60 \
            and hmac.compare_digest(claims["nonce"].encode(), login["nonce"].encode())
        sub = claims["sub"]
    except (IndexError, KeyError, ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise Refused("anbieter", "ID-Token ungültig")
    info = claims.get("dn42")
    if not isinstance(info, dict) or "asn" not in info:
        user = fetch(provider, text(meta, "userinfo_endpoint"), auth="Bearer " + text(answer, "access_token"))
        if user.get("sub") != sub:
            raise Refused("anbieter", "UserInfo gehört zu einem anderen Konto")
        info = user.get("dn42")
    return info if isinstance(info, dict) else {}


def check_owner(info):
    """Nur das eigene AS. Nennt der Anbieter den Maintainer, muss auch der stimmen."""
    asn = str(info.get("asn", "")).upper().removeprefix("AS")
    if asn != str(CFG["oauth"]["asn"]):
        raise Refused("konto", f"AS {asn[:20]!r} ist nicht zugelassen, Felder: {sorted(info)}"[:300])
    mnt = info.get("active_mnt") or info.get("mnt")
    known = [str(x) for x in (mnt if isinstance(mnt, list) else [mnt] if mnt else [])]  # Kioubit schickt eine Liste
    if known and not set(known) & set(CFG["oauth"]["maintainers"]):
        raise Refused("konto", f"Maintainer {', '.join(known)[:80]!r} ist nicht zugelassen")
    return ", ".join([f"AS{asn}", *known])


class Handler(BaseHTTPRequestHandler):
    timeout = 15
    server_version, sys_version = "dn42-admin", ""

    @property
    def secure(self):
        return isinstance(self.connection, ssl.SSLSocket)

    @property
    def cookie_name(self):
        return "__Host-dn42admin" if self.secure else "dn42admin"

    def make_cookie(self, value, age):
        return f"{self.cookie_name}={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict" \
            + ("; Secure" if self.secure else "")

    def send(self, status, body, ctype="application/json", cookie=None):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                         "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def host_ok(self):
        """Gegen DNS-Rebinding: nur die eigenen Namen gelten."""
        return self.headers.get("Host", "").lower() in ([CFG["tls"]["host"]] if self.secure else CFG["hosts"])

    def session(self):
        try:
            token = SimpleCookie(self.headers.get("Cookie", ""))[self.cookie_name].value
        except (KeyError, CookieError):
            return None
        now = time.time()
        with lock:
            for t in [t for t, s in sessions.items() if now - s["seen"] > IDLE or now - s["start"] > LIFETIME]:
                del sessions[t]
            if token in sessions:
                sessions[token]["seen"] = now
                return token
        return None

    def new_session(self, how):
        token, now = secrets.token_urlsafe(32), time.time()
        with lock:
            sessions[token] = {"start": now, "seen": now}
        print(f"{self.client_address[0]}: angemeldet ({how})", file=sys.stderr, flush=True)
        return self.make_cookie(token, LIFETIME)

    def go(self, location, *cookies):
        self.send_response(303)
        self.send_header("Location", location)
        for c in cookies:
            self.send_header("Set-Cookie", c)
        for name, value in (("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"), ("Content-Length", "0")):
            self.send_header(name, value)
        self.end_headers()

    def provider_login(self, step, name, query):
        """Anmeldung über einen Anbieter: Code-Flow mit PKCE, state und nonce, an diesen Browser gebunden."""
        # Lax, weil der Browser von der fremden Seite zurückkommt. Die Sitzung selbst bleibt Strict.
        flow = lambda value, age: f"__Host-dn42login={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Lax; Secure"
        provider = CFG["oauth"]["providers"][name]
        if not slots.acquire(blocking=False):
            return self.go("/#anbieter")
        try:
            client = credentials(name)
            if not client:
                raise Refused("anbieter", "nicht eingerichtet")
            if step == "login":
                where = text(discover(provider), "authorization_endpoint")
                if not where.startswith("https://"):
                    raise Refused("anbieter", "Anmeldeseite ohne HTTPS")
                state, binding, login = secrets.token_urlsafe(32), secrets.token_urlsafe(32), {
                    "provider": name, "nonce": secrets.token_urlsafe(32), "verifier": secrets.token_urlsafe(48),
                    "redirect_uri": f"https://{CFG['tls']['host']}/auth/callback/{name}", "until": time.time() + LOGIN_TIME}
                login["binding"] = binding
                with lock:
                    for old in [s for s, v in logins.items() if v["until"] < time.time()]:
                        del logins[old]
                    while len(logins) >= MAX_LOGINS:
                        del logins[next(iter(logins))]
                    logins[state] = login
                challenge = base64.urlsafe_b64encode(hashlib.sha256(login["verifier"].encode()).digest()).rstrip(b"=")
                return self.go(where + ("&" if "?" in where else "?") + urlencode({
                    "response_type": "code", "client_id": client[0], "redirect_uri": login["redirect_uri"],
                    "scope": "openid dn42", "state": state, "nonce": login["nonce"],
                    "code_challenge": challenge.decode(), "code_challenge_method": "S256"}), flow(binding, LOGIN_TIME))
            args = {k: v[0] for k, v in parse_qs(query, max_num_fields=20).items()}
            with lock:
                login = logins.pop(args.get("state"), None)  # gilt nur einmal
            try:
                binding = SimpleCookie(self.headers.get("Cookie", ""))["__Host-dn42login"].value
            except (KeyError, CookieError):
                binding = ""
            if not login or login["provider"] != name or login["until"] < time.time() \
                    or not hmac.compare_digest(login["binding"].encode(), binding.encode()):
                raise Refused("abgelaufen", "state unbekannt oder abgelaufen")
            if args.get("iss", provider["issuer"]) != provider["issuer"]:
                raise Refused("anbieter", "Antwort von einem anderen issuer")
            if "code" not in args:
                raise Refused("abbruch", f"Anbieter meldet {args.get('error', '')[:50]!r}")
            who = check_owner(identity(provider, client, discover(provider), args["code"], login))
            return self.go("/", flow("", 0), self.new_session(f"{name}, {who}"))
        except (Refused, ValueError) as e:
            print(f"{self.client_address[0]}: Anmeldung über {name} fehlgeschlagen: {e}", file=sys.stderr, flush=True)
            return self.go("/#" + getattr(e, "code", "anbieter"), flow("", 0))
        finally:
            slots.release()

    def do_GET(self):
        if not self.host_ok():
            return self.send(421, {"error": "Unbekannter Name"})
        path, _, query = self.path.partition("?")
        parts = path.split("/")
        if self.secure and len(parts) == 4 and parts[1] == "auth" and parts[2] in ("login", "callback") \
                and parts[3] in CFG.get("oauth", {}).get("providers", {}):
            return self.provider_login(parts[2], parts[3], query)
        if self.path not in FILES:
            return self.send(404, {"error": "Nicht gefunden"})
        name, ctype = FILES[self.path]
        with open(os.path.join(SITE, name), "rb") as f:
            data = f.read()
        if name == "index.html" and HTTPS_ON:
            data = data.replace(b'data-https="no"', b'data-https="yes"')
        self.send(200, data, ctype)

    def do_POST(self):
        origin = self.headers.get("Origin", "")
        # Eigener Header und JSON: Fremde Seiten können das ohne CORS-Freigabe nicht senden
        if not self.host_ok() or origin != ("https://" if self.secure else "http://") + self.headers["Host"].lower() \
                or self.headers.get("X-Dn42-Admin") != "1" \
                or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            self.close_connection = True
            return self.send(403, {"error": "Abgelehnt"})
        try:
            size = int(self.headers.get("Content-Length", ""))
            if not 0 < size <= MAX_BODY:
                raise ValueError
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            self.close_connection = True
            return self.send(400, {"error": "Ungültige Anfrage"})
        if self.path == "/api/login":
            return self.login(body)
        if self.path == "/api/providers":
            known = CFG["oauth"]["providers"] if self.secure and "oauth" in CFG else {}
            return self.send(200, {"ok": True, "providers": [
                {"id": n, "label": p["label"]} for n, p in known.items() if credentials(n)]})
        token = self.session()
        if not token:
            return self.send(401, {"error": "Bitte anmelden"})
        if self.path == "/api/logout":
            with lock:
                sessions.pop(token, None)
            return self.send(200, {"ok": True}, cookie=self.make_cookie("", 0))
        if self.path == "/api/routers":
            return self.send(200, {"ok": True, "routers": [r["name"] for r in CFG["routers"]]})
        if self.path != "/api/agent":
            return self.send(404, {"error": "Nicht gefunden"})
        name = body.pop("router", None)
        router = next((r for r in CFG["routers"] if r["name"] == name), None)
        if not router:
            return self.send(400, {"error": "Unbekannter Router"})
        if not slots.acquire(blocking=False):
            return self.send(503, {"error": "Gerade laufen zu viele Anfragen"})
        try:
            answer = ask_agent(router, body)
            if answer.get("done"):
                print(f"{self.client_address[0]} {router['name']}: {answer['done']}", file=sys.stderr, flush=True)
            if answer.get("dns"):
                # Schlägt das fehl, holt ns2 die Zone spätestens nach einer Stunde selbst
                answer["ns2"] = [dict(ask_agent(r, {"action": "dns-refresh"}), router=r["name"])
                                 for r in CFG["routers"] if r.get("secondary_dns")]
        finally:
            slots.release()
        self.send(200, answer)

    def login(self, body):
        with login_lock:  # eine Prüfung zur Zeit, scrypt braucht 32 MB
            if time.time() < blocked["until"]:
                return self.send(429, {"error": "Zu viele Fehlversuche. Bitte in einer Minute noch einmal."})
            with open(CFG["password_file"], encoding="ascii") as f:
                ok = password_ok(str(body.get("password", ""))[:1000], f.read())
            if not ok:
                blocked["fails"] += 1
                if blocked["fails"] >= 5:
                    blocked.update(fails=0, until=time.time() + 60)
                print(f"{self.client_address[0]}: Anmeldung fehlgeschlagen", file=sys.stderr, flush=True)
                return self.send(403, {"error": "Falsches Passwort"})
            blocked["fails"] = 0
        self.send(200, {"ok": True}, cookie=self.new_session("Passwort"))

    def log_message(self, *args):
        pass


class Redirect(Handler):
    """Port 80, sobald "redirect" eingeschaltet ist. Das Root-Zertifikat gibt es weiter per HTTP."""

    def do_GET(self):
        if self.path == "/dn42-root-ca.crt":
            return super().do_GET()
        self.send_response(307)
        self.send_header("Location", f"https://{CFG['tls']['host']}/")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        self.close_connection = True
        self.send(403, {"error": "Nur noch über HTTPS"})


class TLSServer(ThreadingHTTPServer):
    """Liest ein erneuertes Zertifikat bei der nächsten Verbindung, Anmeldungen bleiben bestehen."""

    def __init__(self, address, handler, cert, key):
        super().__init__(address, handler)
        self.cert, self.key, self.stamp = cert, key, None
        self.load()

    def load(self):
        stamp = os.stat(self.cert).st_mtime_ns, os.stat(self.key).st_mtime_ns
        if stamp != self.stamp:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(self.cert, self.key)
            self.context, self.stamp = context, stamp

    def get_request(self):
        sock, address = super().get_request()
        try:
            self.load()
        except (OSError, ssl.SSLError) as e:
            print(f"Zertifikat nicht lesbar: {type(e).__name__}", file=sys.stderr, flush=True)
        # Handshake erst im Thread der Verbindung, sonst hält eine langsame alle anderen auf
        return self.context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), address

    def handle_error(self, request, address):
        if not isinstance(sys.exc_info()[1], (OSError, ssl.SSLError)):
            super().handle_error(request, address)


def wait_for_cert(tls):
    """Ohne Zertifikat läuft nur HTTP. Sobald es da ist, startet systemd den Dienst neu."""
    while not os.path.exists(tls["cert"]):
        time.sleep(10)
    time.sleep(2)
    os._exit(0)


def acme(mode, fqdn, value):
    """TXT-Eintrag für die Prüfung der CA setzen oder entfernen, auf beiden Nameservern."""
    zone = CFG["acme_zone"]
    name = fqdn.rstrip(".").removesuffix("." + zone)
    if not name.startswith("_acme-challenge.") or mode not in ("present", "cleanup"):
        sys.exit("Unerwarteter Aufruf")
    change = {"action": "dns-change", "zone": zone}
    if mode == "present":
        change["new"] = {"name": name, "type": "TXT", "value": value, "ttl": 60}
    else:
        change["old"] = {"name": name, "type": "TXT", "value": f'"{value}"'}
    local = next(r for r in CFG["routers"] if "socket" in r)
    plan = ask_agent(local, change)
    done = plan if not plan["ok"] else ask_agent(local, {**change, "apply": True, "base": plan["base"]})
    if not done["ok"]:
        sys.exit(done["error"])
    for r in CFG["routers"]:
        if r.get("secondary_dns") and not ask_agent(r, {"action": "dns-refresh"})["ok"]:
            print(f"{r['name']}: Zonen nicht abgeholt, die Prüfung kann scheitern", file=sys.stderr)


def store_credentials(name):
    """Fragt Client-ID und Secret ab, damit beides nicht in der Shell-History landet."""
    if name not in CFG["oauth"]["providers"]:
        sys.exit("Anbieter: " + ", ".join(CFG["oauth"]["providers"]))
    if os.geteuid() != 0:
        sys.exit("Bitte als root ausführen")
    print(f"Umleitungs-URI beim Anbieter: https://{CFG['tls']['host']}/auth/callback/{name}")
    client = input("Client-ID: ").strip()
    secret = getpass.getpass("Client-Secret (bleibt unsichtbar): ").strip()
    if not client or not secret:
        sys.exit("Leer, nichts gespeichert")
    path = os.path.join(CFG["oauth"]["dir"], name + ".json")
    with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump({"client_id": client, "client_secret": secret}, f)
        os.fchown(f.fileno(), 0, pwd.getpwnam("dn42admin").pw_gid)
        os.fchmod(f.fileno(), 0o640)
    os.replace(path + ".new", path)
    print(f"Gespeichert in {path}. Der Anbieter erscheint jetzt auf der Anmeldeseite.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--hash"]:
        first = getpass.getpass("Neues Passwort (mindestens 12 Zeichen): ")
        if len(first) < 12 or first != getpass.getpass("Wiederholen: "):
            sys.exit("Zu kurz oder nicht gleich")
        print(make_hash(first))
    elif sys.argv[1:2] in (["--acme"], ["--oauth"]):
        with open(CONFIG, encoding="utf-8") as f:
            CFG = json.load(f)
        if sys.argv[1] == "--acme":
            acme(*sys.argv[2:5])
        else:
            store_credentials("".join(sys.argv[2:3]))
    else:
        with open(sys.argv[1] if len(sys.argv) > 1 else CONFIG, encoding="utf-8") as f:
            CFG = json.load(f)
        host, port = CFG["listen"]
        # Die Adresse auf dn42svc kann beim Booten noch fehlen, systemd versucht es dann erneut
        tls, plain = CFG.get("tls"), Handler
        if tls and os.path.exists(tls["cert"]):
            secure = TLSServer((host, tls["port"]), Handler, tls["cert"], tls["key"])
            threading.Thread(target=secure.serve_forever, daemon=True).start()
            HTTPS_ON = True
            plain = Redirect if tls.get("redirect") else Handler
        elif tls:
            threading.Thread(target=wait_for_cert, args=(tls,), daemon=True).start()
        ThreadingHTTPServer((host, port), plain).serve_forever()
