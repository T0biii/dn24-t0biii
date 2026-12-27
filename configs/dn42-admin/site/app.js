"use strict";
const $ = (id) => document.getElementById(id);
let routers = [], tab = "Peers", state = {}, turn = 0;

/** Baut Elemente nur aus Text, nie aus HTML. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k in node && k !== "list") node[k] = v;
    else node.setAttribute(k, v);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}
const button = (text, onclick, cls = "") => el("button", { type: "button", className: cls, onclick }, text);
const note = (text = "", cls = "") => { $("note").textContent = text; $("note").className = cls; };

async function api(path, body = {}) {
  let res, data;
  try {
    res = await fetch("/api/" + path, {
      method: "POST", headers: { "Content-Type": "application/json", "X-Dn42-Admin": "1" }, body: JSON.stringify(body),
    });
    data = await res.json();
  } catch { throw new Error("Keine Verbindung zur Verwaltung. Ist der Tunnel an?"); }
  if (res.status === 401) { $("dialog").close(); login(); }  // nach der Anmeldung lädt die Seite neu, auch alte Tabs sind dann aktuell
  if (!res.ok || data.ok === false) throw new Error(data.error || "Fehler " + res.status);
  return data;
}
const agent = (router, action, args = {}) => api("agent", { ...args, router, action });

/** Führt etwas aus, sperrt solange den Knopf und zeigt Fehler dort, wo man gerade ist. */
async function busy(event, work) {
  const b = event?.submitter || event?.currentTarget;
  if (b) b.disabled = true;
  try { return await work(); }
  catch (e) {
    const box = $("dialog").open && $("dialog").querySelector(".error");
    if (box) { box.textContent = e.message; box.scrollIntoView({ block: "nearest" }); } else note(e.message, "critical");
  } finally { if (b) b.disabled = false; }
}

function dialog(title, ...content) {
  const d = $("dialog");
  d.replaceChildren(el("h2", { style: "margin-top:0" }, title), el("div", {}, ...content),
    el("p", { className: "error critical", role: "alert", style: "white-space:pre-wrap" }));
  if (!d.open) d.showModal();
}
$("dialog").addEventListener("close", () => $("dialog").replaceChildren());
const closeButton = (text = "Schließen") => button(text, () => $("dialog").close());

function diffView(text) {
  return el("pre", {}, text.split("\n").map((l) => el("span",
    { className: /^\+(?!\+\+)/.test(l) ? "add" : /^-(?!--)/.test(l) ? "del" : "" }, l + "\n")));
}

/** Jede Änderung zeigt erst, was sie an den Dateien ändert. */
async function propose(router, action, args) {
  const p = await agent(router, action, args);
  dialog(p.title, el("p", { className: "muted" }, `Auf ${router}. Geprüft, noch nichts geändert.`), diffView(p.preview),
    el("div", { className: "buttons" },
      button("Übernehmen", (e) => busy(e, async () => {
        const r = await agent(router, action, { ...args, apply: true, base: p.base });
        $("dialog").close();
        let text = r.done + ".";
        for (const n of r.ns2 || []) text += n.ok ? ` ${n.router} hat die Zonen geholt.` : ` ${n.router} holt die Zonen spätestens in einer Stunde.`;
        await show();
        note(text, "good");
      }), "primary"), closeButton("Abbrechen")));
}

const field = (label, name, value = "", props = {}) =>
  el("label", {}, label, el("input", { name, value: value ?? "", autocomplete: "off", spellcheck: false, ...props }));
const select = (label, name, options, value) => el("label", {}, label,
  el("select", { name }, options.map(([v, t]) => el("option", { value: v, selected: String(v) === String(value) }, t))));
const values = (form) => Object.fromEntries([...new FormData(form)].map(([k, v]) => [k, v.trim()]));

const LATENCY = ["bis 2,7 ms", "bis 7,3 ms", "bis 20 ms", "bis 55 ms", "bis 148 ms", "bis 403 ms", "bis 1,1 s", "bis 3 s", "über 3 s"]
  .map((t, i) => [i + 1, `${i + 1}: ${t}`]);
const BANDWIDTH = [[21, "ab 0,1 Mbit/s"], [22, "ab 1 Mbit/s"], [23, "ab 10 Mbit/s"], [24, "ab 100 Mbit/s"], [25, "ab 1 Gbit/s"]]
  .map(([v, t]) => [v, `${v}: ${t}`]);
const bytes = (n) => { let i = 0; while (n >= 1000 && i < 4) { n /= 1000; i++; } return `${n.toFixed(i ? 1 : 0)} ${["B", "kB", "MB", "GB", "TB"][i]}`; };
const age = (s) => s === null || s === undefined ? "nie" : s < 120 ? `vor ${s} s` : s < 7200 ? `vor ${Math.round(s / 60)} min` : `vor ${Math.round(s / 3600)} h`;
const facts = (pairs) => el("dl", {}, pairs.filter(([, v]) => v !== null && v !== undefined && v !== "").flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));

// --- Peers ---

function handover(own, port, key, mtu) {
  const text = [`ASN: ${own.asn}`, `Endpoint: ${own.host}:${port}`, `Public Key: ${key || "(Tunnel ist aus)"}`,
    `Link-Local: ${own.linklocal}`, `MTU: ${mtu || 1420}`, "MP-BGP über IPv6, Extended Next Hop: ja"].join("\n");
  return el("div", {}, el("pre", {}, text), el("div", { className: "buttons" }, button("Kopieren", async (e) => {
    const b = e.currentTarget;
    // navigator.clipboard gibt es nur über HTTPS
    const t = el("textarea", { value: text }); b.after(t); t.select();
    const ok = document.execCommand("copy"); t.remove();
    b.textContent = ok ? "Kopiert" : "Bitte von Hand markieren";
  })));
}

function peerForm(router, s, peer, draft) {
  const b = peer?.bird || {};
  const locked = peer && !b.editable ? { disabled: true } : {};
  const form = el("form", { onsubmit: (e) => { e.preventDefault(); busy(e, () => submit()); } },
    field("Kurzname (Interface)", "name", peer?.name || draft?.name, { required: true, maxLength: 15, disabled: !!(peer || draft), pattern: "[A-Za-z][A-Za-z0-9\\-]*" }),
    field("Anzeigename", "title", peer?.title, { required: true, maxLength: 60 }),
    field("Standort", "location", peer?.location, { required: true, maxLength: 60 }),
    field("ASN der Gegenseite", "asn", b.asn, { required: true, inputMode: "numeric", ...locked }),
    field("Endpoint (host:port, leer wenn die Gegenseite aufbaut)", "endpoint", peer?.endpoint),
    field("Link-Local-Adresse der Gegenseite", "neighbor", b.neighbor, { required: true, placeholder: "fe80::…", ...locked }),
    el("div", { className: "wide" }, field("Öffentlicher Schlüssel der Gegenseite", "peer_key", peer?.peer_key, { required: true })),
    field("Unser Port", "port", peer?.port || draft?.port || s.next_port, { required: true, inputMode: "numeric", disabled: !!draft }),
    field("MTU", "mtu", peer?.mtu || 1420, { required: true, inputMode: "numeric" }),
    peer && field("Keepalive in Sekunden (0 = aus)", "keepalive", peer.keepalive || 0, { inputMode: "numeric" }),
    field(peer?.psk ? "Preshared Key (leer = bleibt)" : "Preshared Key (falls verlangt)", "psk", "", { type: "password", autocomplete: "new-password" }),
    select("Latenz", "latency", LATENCY, b.latency || 3),
    select("Bandbreite", "bandwidth", BANDWIDTH, b.bandwidth || 24),
    peer?.psk && el("label", { className: "check wide" }, el("input", { type: "checkbox", name: "nopsk" }), "Preshared Key entfernen"),
    el("div", { className: "buttons wide" }, el("button", { className: "primary" }, "Vorschau"), closeButton("Abbrechen")));
  const before = values(form);
  const submit = () => {
    const v = values(form);
    if (peer) {
      for (const k of Object.keys(v)) if (v[k] === before[k]) delete v[k];
      if (v.nopsk) { delete v.nopsk; v.psk = ""; }
      v.name = peer.name;
      return propose(router, "peer-edit", v);
    }
    if (draft) v.name = draft.name;
    return propose(router, "peer-add", v);
  };
  dialog(peer ? `${peer.name} ändern` : `Neuer Peer auf ${router}`, peer && !b.editable &&
    el("p", { className: "warning" }, "Die BIRD-Datei dieses Peers hat einen eigenen Aufbau. BGP-Werte lassen sich hier nicht ändern."), form);
}

function draftForm(router, s) {
  const form = el("form", { onsubmit: (e) => { e.preventDefault(); busy(e, async () => {
    const d = await agent(router, "draft", values(form));
    await show();
    dialog(`${d.name}: Angaben für die Gegenseite`, handover(s.own, d.port, d.public_key),
      el("div", { className: "buttons" }, closeButton()));
  }); } },
    field("Kurzname (Interface)", "name", "", { required: true, maxLength: 15 }),
    field("Unser Port", "port", s.next_port, { required: true, inputMode: "numeric" }),
    el("div", { className: "buttons wide" }, el("button", { className: "primary" }, "Schlüssel erzeugen"), closeButton("Abbrechen")));
  dialog(`Peer auf ${router} vorbereiten`, el("p", { className: "muted" },
    "Erzeugt Schlüssel und Port, damit du sie der Gegenseite nennen kannst. Der Tunnel entsteht erst mit ihren Angaben."), form);
}

const textDialog = (title, text) => dialog(title, el("pre", {}, text), el("div", { className: "buttons" }, closeButton()));

function peerCard(router, s, p) {
  const bad = p.checks.filter((c) => !c.ok);
  const act = (text, action, args, ask) => button(text, (e) => {
    if (!ask || confirm(ask)) return busy(e, async () => { const r = await agent(router, action, args); await show(); note(r.done + ".", "good"); });
  });
  const bgp = (p.sessions || []).map((x) => `${x.name}: ${x.info || x.state}${x.error ? ` (${x.error})` : ""}` +
    Object.entries(x.routes || {}).map(([f, r]) => `, ${f} ${r.in} rein / ${r.out} raus`).join("")).join("; ");
  return el("article", { className: "card" },
    el("div", { className: "row" },
      el("div", {}, el("h3", {}, p.title || p.name), el("span", { className: "muted" }, [p.name, p.location, p.bird?.asn && `AS${p.bird.asn}`].filter(Boolean).join(" · "))),
      el("strong", { className: bad.length ? "critical" : "good" }, bad.length ? `${bad.length} ${bad.length === 1 ? "Problem" : "Probleme"}` : "In Ordnung")),
    bad.length > 0 && el("p", { className: "critical" }, "Nicht erfüllt: " + bad.map((c) => c.label).join(", ")),
    facts([["Handshake", age(p.handshake_age)], ["Verkehr", p.up && `${bytes(p.rx || 0)} rein, ${bytes(p.tx || 0)} raus`], ["BGP", bgp]]),
    el("details", {}, el("summary", {}, "Einzelheiten und Aktionen"),
      facts([["Endpoint", p.endpoint || "Gegenseite baut auf"], ["Verbunden mit", p.endpoint_now], ["Unser Port", p.port], ["MTU", p.mtu],
        ["Nachbar", p.bird?.neighbor], ["Preshared Key", p.psk ? "ja" : "nein"],
        ["Klassen", p.bird?.latency && `Latenz ${p.bird.latency}, Bandbreite ${p.bird.bandwidth}, Verschlüsselung ${p.bird.crypto}`]]),
      el("div", { className: "buttons" },
        button("Ping", (e) => busy(e, async () => {
          const r = await agent(router, "ping", { name: p.name });
          textDialog(`Ping ${p.name}`, r.text + (r.latency ? `\nPassende Latenzklasse: ${r.latency}` + (p.bird?.latency ? `, eingestellt: ${p.bird.latency}` : "") : ""));
        })),
        (p.sessions || []).map((x) => button("BGP-Details", (e) => busy(e, async () =>
          textDialog(x.name, (await agent(router, "show", { what: "protocol", name: x.name })).text)))),
        button("Configs ansehen", (e) => busy(e, async () => textDialog(p.name, (await agent(router, "show", { what: "peerfile", name: p.name })).text))),
        button("Angaben für die Gegenseite", () => dialog(p.name, handover(s.own, p.port, p.public_key, p.mtu), el("div", { className: "buttons" }, closeButton())))),
      el("div", { className: "buttons" },
        (p.sessions || []).flatMap((x) => [
          act("BGP neu starten", "session", { name: x.name, do: "restart" }),
          x.state === "down" ? act("BGP einschalten", "session", { name: x.name, do: "enable" })
            : act("BGP ausschalten", "session", { name: x.name, do: "disable" }, `BGP zu ${p.name} ausschalten? Gilt, bis BIRD neu startet.`)]),
        p.up && act("Tunnel neu starten", "tunnel", { name: p.name, do: "restart" }),
        p.up ? act("Tunnel ausschalten", "tunnel", { name: p.name, do: "off" }, `Tunnel ${p.name} ausschalten? Er bleibt auch nach einem Neustart aus.`)
          : act("Tunnel einschalten", "tunnel", { name: p.name, do: "on" })),
      el("div", { className: "buttons" },
        button("Ändern", () => peerForm(router, s, p)),
        button("Entfernen", (e) => busy(e, () => propose(router, "peer-delete", { name: p.name })), "danger"))));
}

function peersView() {
  return routers.map((router) => {
    const s = state[router];
    if (s.error) return el("section", {}, el("h2", {}, router), el("p", { className: "critical" }, s.error));
    return el("section", {},
      el("div", { className: "row" }, el("h2", {}, `${router} (${s.location})`), el("div", { className: "buttons", style: "margin-top:0" },
        button("Peer vorbereiten", () => draftForm(router, s)), button("Neuer Peer", () => peerForm(router, s), "primary"))),
      s.drafts.map((d) => el("article", { className: "card" },
        el("div", { className: "row" }, el("div", {}, el("h3", {}, d.name), el("span", { className: "muted" }, `vorbereitet, Port ${d.port}`)),
          el("div", { className: "buttons", style: "margin-top:0" },
            button("Angaben für die Gegenseite", () => dialog(d.name, handover(s.own, d.port, d.public_key), el("div", { className: "buttons" }, closeButton()))),
            button("Fertig anlegen", () => peerForm(router, s, null, d)),
            button("Verwerfen", (e) => busy(e, () => propose(router, "draft-delete", { name: d.name })), "danger"))))),
      s.peers.filter((p) => !p.internal).map((p) => peerCard(router, s, p)),
      el("details", {}, el("summary", {}, "Eigene Tunnel (hier nur ansehen)"), el("div", { className: "scroll" }, el("table", {},
        s.peers.filter((p) => p.internal).map((p) => el("tr", {}, el("td", {}, p.name), el("td", {}, `Port ${p.port}`),
          el("td", {}, p.up ? `Handshake ${age(p.handshake_age)}` : "aus")))))));
  });
}

// --- BIRD ---

function birdView() {
  const out = el("pre", { hidden: true });
  const form = el("form", { onsubmit: (e) => { e.preventDefault(); busy(e, async () => {
    const v = values(form);
    out.textContent = (await agent(v.router, "show", { what: "route", target: v.target })).text;
    out.hidden = false;
  }); } }, select("Router", "router", routers.map((r) => [r, r])), field("Adresse oder Netz", "target", "", { required: true, placeholder: "172.20.0.53" }),
  el("div", { className: "buttons wide" }, el("button", { className: "primary" }, "Route nachschlagen")));
  return [...routers.map((r) => el("section", {}, el("h2", {}, r), state[r].error ? el("p", { className: "critical" }, state[r].error) :
    el("div", { className: "scroll" }, el("table", {}, el("tr", {}, ["Protokoll", "Zustand", "Seit", "Routen rein / raus", ""].map((t) => el("th", {}, t))),
      state[r].protocols.map((p) => el("tr", {}, el("td", {}, p.name),
        el("td", { className: p.state === "up" ? "good" : "critical" }, p.info || p.state), el("td", {}, p.since),
        el("td", {}, Object.entries(p.routes).map(([f, n]) => `${f}: ${n.in} / ${n.out}`).join(", ")),
        el("td", {}, button("Details", (e) => busy(e, async () => textDialog(p.name, (await agent(r, "show", { what: "protocol", name: p.name })).text)))))))))),
  el("section", {}, el("h2", {}, "Route nachschlagen"), form, out)];
}

// --- DNS ---

const HINTS = { A: "172.22.124.25", AAAA: "fd5d:e0ef:e7e3::25", CNAME: "router.t0biii.dn42", TXT: "beliebiger Text", MX: "10 mail.t0biii.dn42",
  SRV: "0 5 443 host.t0biii.dn42", PTR: "host.t0biii.dn42", NS: "ns1.example.dn42", CAA: '0 issue "…"' };

function recordForm(zone, types, old, local = false) {
  if (local) types = ["A", "AAAA"];
  const value = field("Wert", "value", old?.value, { required: true });
  const type = select("Typ", "type", types.map((t) => [t, t]), old?.type || (zone.reverse ? "PTR" : "AAAA"));
  const hint = () => { value.querySelector("input").placeholder = HINTS[type.querySelector("select").value]; };
  type.addEventListener("change", hint); hint();
  const form = el("form", { onsubmit: (e) => { e.preventDefault(); busy(e, () => {
    const v = values(form);
    return propose(routers[0], local || v.local ? "local-change" : "dns-change", { zone: zone.name, old, new: { name: v.name, type: v.type, value: v.value, ttl: v.ttl }, ptr: !!v.ptr });
  }); } },
  field(`Name (@ für ${zone.name} selbst)`, "name", old?.name, { required: true }), type, el("div", { className: "wide" }, value),
  !local && field("TTL in Sekunden (leer = Vorgabe der Zone)", "ttl", old?.ttl, { inputMode: "numeric" }),
  !zone.reverse && !old && el("label", { className: "check" }, el("input", { type: "checkbox", name: "local" }), "Nur für eigene Geräte, nicht im öffentlichen dn42 (A und AAAA)"),
  !zone.reverse && !local && el("label", { className: "check" }, el("input", { type: "checkbox", name: "ptr", checked: true }), "Reverse-Eintrag mitpflegen"),
  el("div", { className: "buttons wide" }, el("button", { className: "primary" }, "Vorschau"), closeButton("Abbrechen")));
  dialog(old ? "Eintrag ändern" : "Neuer Eintrag", form);
}

async function dnsView() {
  const d = await agent(routers[0], "dns-list");
  return [el("p", { className: "muted" }, "Gepflegt wird auf ns1 in München. ns2 in Wien holt jede Änderung gleich danach ab. Namen mit „nur eigene Geräte“ kennt nur dein eigener Resolver, im öffentlichen dn42 gibt es sie nicht."),
    ...d.zones.map((z) => el("section", {}, el("div", { className: "row" }, el("div", {}, el("h2", { style: "margin-bottom:0" }, z.name),
      el("span", { className: "muted" }, z.error || `Seriennummer ${z.serial}`)), !z.error && button("Neuer Eintrag", () => recordForm(z, d.types), "primary")),
    el("div", { className: "scroll" }, el("table", {}, el("tr", {}, ["Name", "Typ", "Wert", ""].map((t) => el("th", {}, t))),
      z.records.map((r) => { const old = { name: r.name, type: r.type, value: r.value, ttl: r.ttl }, action = r.local ? "local-change" : "dns-change";
        return el("tr", {}, el("td", {}, r.name), el("td", {}, r.type), el("td", {}, r.value, r.local && el("span", { className: "tag" }, "nur eigene Geräte")),
          el("td", {}, r.fixed ? el("span", { className: "muted" }, r.local ? "diese Seite" : "Registry") : [
          button("Ändern", () => recordForm(z, d.types, old, r.local)), " ",
          button("Entfernen", (e) => busy(e, () => propose(routers[0], action, { zone: z.name, old, ptr: true })), "danger")])); })))))];
}

// --- Verlauf ---

async function historyView() {
  const all = await Promise.all(routers.map((r) => agent(r, "history").catch((e) => ({ error: e.message }))));
  return [el("p", { className: "muted" }, "Vor jeder Änderung wird der alte Stand gesichert. Zurücknehmen geht von der neuesten Änderung an rückwärts."),
    ...all.map((h, i) => el("section", {}, el("h2", {}, routers[i]), h.error ? el("p", { className: "critical" }, h.error) :
      h.changes.length === 0 ? el("p", { className: "muted" }, "Noch keine Änderungen.") : el("div", { className: "scroll" }, el("table", {},
        h.changes.map((c) => el("tr", {}, el("td", {}, new Date(c.time * 1000).toLocaleString("de-DE")), el("td", {}, c.title),
          el("td", {}, c.undo && button("Zurücknehmen", (e) => busy(e, () => propose(routers[i], "undo", { id: c.id })))))))))) ];
}

// --- Rahmen ---

const TABS = { Peers: peersView, BIRD: birdView, DNS: dnsView, Verlauf: historyView };

async function show(next = tab) {
  const mine = ++turn;
  tab = next;
  sessionStorage.setItem("tab", tab);
  $("nav").hidden = false;
  $("nav").replaceChildren(...Object.keys(TABS).map((t) => el("button", { type: "button", onclick: () => { note(); show(t); }, ...(t === tab ? { "aria-current": "page" } : {}) }, t)),
    button("Neu laden", () => location.reload()), button("Abmelden", (e) => busy(e, async () => { await api("logout"); login(); })));
  $("view").replaceChildren(el("p", { className: "muted" }, "Lade …"));
  try {
    if (tab === "Peers" || tab === "BIRD") {
      const all = await Promise.all(routers.map((r) => agent(r, "status").catch((e) => ({ error: e.message }))));
      all.forEach((s, i) => { state[routers[i]] = s; });
    }
    const content = await TABS[tab]();
    if (mine === turn) $("view").replaceChildren(...content);
  } catch (e) { if (mine === turn) $("view").replaceChildren(el("p", { className: "critical" }, e.message)); }
}

function login() {
  turn++;
  $("nav").hidden = true;
  const form = el("form", { onsubmit: (e) => { e.preventDefault(); busy(e, async () => { await api("login", values(form)); location.reload(); }); } },
    el("label", { className: "wide" }, "Passwort", el("input", { type: "password", name: "password", required: true, autocomplete: "current-password" })),
    el("div", { className: "buttons wide" }, el("button", { className: "primary" }, "Anmelden")));
  const providers = el("div", { hidden: true });
  $("view").replaceChildren(el("section", { className: "card" }, providers, form));
  form.querySelector("input").focus();
  api("providers").then((p) => {
    if (!p.providers.length) return;
    providers.append(el("p", { className: "muted" }, "Mit deinem AS anmelden über"),
      el("div", { className: "buttons" }, p.providers.map((x) => el("a", { className: "button", href: "/auth/login/" + x.id }, x.label))),
      el("p", { className: "muted", style: "margin-top:20px" }, "Oder mit dem Passwort"));
    providers.hidden = false;
  }).catch(() => {});
}

async function start() {
  routers = (await api("routers")).routers;
  const last = sessionStorage.getItem("tab");
  await show(last in TABS ? last : tab);
}
// Den Hinweis auf HTTPS erst zeigen, wenn es ein Zertifikat gibt
$("plain").hidden = location.protocol === "https:" || document.querySelector("main").dataset.https !== "yes";
const REFUSED = {
  "#abbruch": "Die Anmeldung wurde beim Anbieter abgebrochen.",
  "#abgelaufen": "Die Anmeldung ist abgelaufen. Bitte noch einmal versuchen.",
  "#konto": "Dieses Konto gehört nicht zum AS dieser Verwaltung.",
  "#anbieter": "Die Anmeldung über diesen Anbieter klappt gerade nicht. Das Passwort geht weiter.",
};
if (REFUSED[location.hash]) { note(REFUSED[location.hash], "critical"); history.replaceState(null, "", "/"); }
start().catch(() => {});
