#!/usr/bin/python3
"""Anmeldung über Anbieter gegen einen nachgebauten OpenID-Anbieter. Ohne root, nur auf 127.0.0.1."""
import base64, hashlib, http.client, json, os, ssl, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

REPO = os.path.join(os.path.dirname(os.path.realpath(__file__)), "../..")
W = tempfile.mkdtemp()
HOST, SECRET = "admin.test", "geheim:+/ä"
subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "2",
                "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,DNS:admin.test",
                "-keyout", W + "/key", "-out", W + "/crt"], check=True, capture_output=True)
b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
codes, tweak, used = {}, {}, []


class Provider(BaseHTTPRequestHandler):
    def answer(self, data, status=200):
        raw = json.dumps(data).encode()
        self.send_response(status); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/.well-known/openid-configuration":
            return self.answer({"issuer": tweak.get("meta_iss", URL), "authorization_endpoint": URL + "/authorize",
                                "token_endpoint": tweak.get("token", URL + "/token"), "userinfo_endpoint": URL + "/userinfo"})
        assert self.path == "/userinfo" and self.headers["Authorization"] == "Bearer at"
        self.answer({"sub": tweak.get("info_sub", "s1"), "dn42": tweak.get("info")})

    def do_POST(self):
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
        if "client_secret" in form:
            assert "Authorization" not in self.headers
            user, how = [form["client_id"], form["client_secret"]], "post"
        else:
            user = [unquote(x) for x in base64.b64decode(self.headers["Authorization"].split()[1]).decode().split(":")]
            how = "basic"
        used.append(how)
        login = codes.pop(form["code"], None)
        if user != ["client1", SECRET] or not login or form["redirect_uri"] != login["redirect_uri"] \
                or b64(hashlib.sha256(form["code_verifier"].encode()).digest()) != login["code_challenge"]:
            return self.answer({"error": "invalid_grant"}, 400)
        claims = {"iss": URL, "aud": "client1", "sub": "s1", "exp": time.time() + 300, "nonce": login["nonce"],
                  "dn42": {"asn": 4242422449, "active_mnt": "T0BIII-MNT"}, **tweak.get("claims", {})}
        claims = {k: v for k, v in claims.items() if v is not None}
        self.answer({"access_token": "at", "id_token": f"{b64(b'{}')}.{b64(json.dumps(claims).encode())}.x"})

    def log_message(self, *a): pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(W + "/crt", W + "/key")
server.socket = ctx.wrap_socket(server.socket, server_side=True)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"https://localhost:{server.server_port}"
free = lambda: (lambda s: (s.bind(("127.0.0.1", 0)), s.getsockname()[1], s.close())[1])(__import__("socket").socket())
HTTP, HTTPS = free(), free()
os.mkdir(W + "/oauth")
json.dump({"client_id": "client1", "client_secret": SECRET}, open(W + "/oauth/eins.json", "w"))
providers = {n: {"label": n, "url": URL, "issuer": URL, "ca": W + "/crt"} for n in ("eins", "zwei", "drei")}
providers["drei"]["secret_in_body"] = True
json.dump({"client_id": "client1", "client_secret": SECRET}, open(W + "/oauth/drei.json", "w"))
json.dump({"listen": ["127.0.0.1", HTTP], "hosts": [HOST], "routers": [{"name": "r", "socket": "/x"}], "password_file": "/x",
           "tls": {"host": HOST, "port": HTTPS, "cert": W + "/crt", "key": W + "/key"},
           "oauth": {"asn": 4242422449, "maintainers": ["T0BIII-MNT"], "dir": W + "/oauth", "providers": providers}}, open(W + "/web.json", "w"))
web = subprocess.Popen([sys.executable, "-I", REPO + "/configs/dn42-admin/web.py", W + "/web.json"], stderr=open(W + "/log", "w"))
client = ssl.create_default_context(cafile=W + "/crt"); client.check_hostname = False


def call(method, path, cookie="", body=None, tls=True):
    c = http.client.HTTPSConnection("127.0.0.1", HTTPS, context=client) if tls else http.client.HTTPConnection("127.0.0.1", HTTP)
    head = {"Host": HOST, "Cookie": cookie}
    if body is not None:
        head |= {"Origin": ("https://" if tls else "http://") + HOST, "X-Dn42-Admin": "1", "Content-Type": "application/json"}
    c.request(method, path, body, head); r = c.getresponse(); raw = r.read(); c.close()
    return r, raw


def begin(name="eins"):
    r, _ = call("GET", "/auth/login/" + name)
    assert r.status == 303, r.status
    cookie = r.getheader("Set-Cookie")
    assert "SameSite=Lax" in cookie and "HttpOnly" in cookie and "Secure" in cookie
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.getheader("Location")).query).items()}
    assert q["scope"] == "openid dn42" and q["code_challenge_method"] == "S256" and q["redirect_uri"] == f"https://{HOST}/auth/callback/{name}"
    codes["c-" + q["state"]] = q
    return q, cookie.split(";")[0]


def finish(q, cookie, name="eins", extra=""):
    r, _ = call("GET", f"/auth/callback/{name}?code=c-{q['state']}&state={q['state']}{extra}", cookie)
    session = [c for c in r.msg.get_all("Set-Cookie", []) if c.startswith("__Host-dn42admin=")]
    return r.getheader("Location"), session[0] if session else None


def refused(code, why, **kw):
    tweak.clear(); tweak.update(kw)
    q, cookie = begin()
    where, session = finish(q, cookie)
    assert (where, session) == ("/#" + code, None), (why, where, session)
    tweak.clear(); print("ok: abgelehnt,", why)


try:
    for _ in range(50):
        try: call("GET", "/"); break
        except OSError: time.sleep(.1)
    r, raw = call("POST", "/api/providers", body="{}")
    assert [p["id"] for p in json.loads(raw)["providers"]] == ["eins", "drei"]
    assert json.loads(call("POST", "/api/providers", body="{}", tls=False)[1])["providers"] == []
    assert call("GET", "/auth/login/eins", tls=False)[0].status == 404
    assert call("GET", "/auth/login/vier")[0].status == 404 and call("GET", "/auth/login/zwei")[0].getheader("Location") == "/#anbieter"
    print("ok: nur eingerichtete Anbieter, nur über HTTPS")

    q, cookie = begin()
    where, session = finish(q, cookie, extra="&iss=" + URL)
    assert where == "/" and "SameSite=Strict" in session
    assert call("POST", "/api/routers", session.split(";")[0], "{}")[0].status == 200
    assert finish(q, cookie) == ("/#abgelaufen", None)
    print("ok: angemeldet, state gilt nur einmal")
    assert finish(*begin("drei"), "drei")[0] == "/" and used == ["basic", "post"]
    print("ok: Secret im Header und im Body")
    for claims, info in (({"dn42": {"asn": "AS4242422449"}}, None), ({"dn42": None}, {"asn": "4242422449", "mnt": "T0BIII-MNT"}),
                         ({"dn42": {"asn": "4242422449", "mnt": ["T0BIII-MNT"]}}, None)):
        tweak.clear(); tweak.update(claims=claims, info=info)
        assert finish(*begin())[0] == "/"
    print("ok: AS als Text und aus UserInfo")

    refused("konto", "fremdes AS", claims={"dn42": {"asn": 4242420000, "active_mnt": "T0BIII-MNT"}})
    refused("konto", "fremder Maintainer", claims={"dn42": {"asn": 4242422449, "active_mnt": "X-MNT"}})
    refused("konto", "Liste ohne unseren Maintainer", claims={"dn42": {"asn": 4242422449, "mnt": ["X-MNT"]}})
    refused("konto", "fremdes AS mit Liste", claims={"dn42": {"asn": 4242420000, "mnt": ["T0BIII-MNT"]}})
    refused("konto", "kein AS", claims={"dn42": None}, info=None)
    refused("anbieter", "falsche nonce", claims={"nonce": "x"})
    refused("anbieter", "keine nonce", claims={"nonce": None})
    refused("anbieter", "Token für andere Anwendung", claims={"aud": "x"})
    refused("anbieter", "falscher issuer", claims={"iss": "https://x"})
    refused("anbieter", "abgelaufenes Token", claims={"exp": time.time() - 999})
    refused("anbieter", "UserInfo eines anderen Kontos", claims={"dn42": None}, info={"asn": 4242422449}, info_sub="s2")
    refused("anbieter", "Token-Adresse auf fremdem Host", token="https://127.0.0.1:1/token")
    q, cookie = begin()
    assert finish(q, "")[0] == "/#abgelaufen"
    q, _ = begin(); assert finish(q, begin()[1])[0] == "/#abgelaufen"
    q, cookie = begin(); assert finish(q, cookie, "zwei")[1] is None
    q, cookie = begin(); assert finish(q, cookie, extra="&iss=https://x") == ("/#anbieter", None)
    q, cookie = begin()
    r, _ = call("GET", f"/auth/callback/eins?error=access_denied&state={q['state']}", cookie)
    assert r.getheader("Location") == "/#abbruch"
    print("ok: anderer Browser, anderer Anbieter, Abbruch")
    first, cookie = begin()
    for _ in range(20): begin()
    assert finish(first, cookie)[0] == "/#abgelaufen"
    log = open(W + "/log").read()
    assert SECRET not in log and "c-" + q["state"] not in log and "Traceback" not in log, log
    print("ok: höchstens 20 offene Anmeldungen, keine Geheimnisse im Journal")
finally:
    web.terminate()
    if "-v" in sys.argv: print(open(W + "/log").read())
    subprocess.run(["rm", "-r", W])
