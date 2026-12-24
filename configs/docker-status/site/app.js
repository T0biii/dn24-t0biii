"use strict";
const STALE = 240; // Sekunden, der Timer läuft jede Minute
const ICONS = { good: "✓", warning: "!", critical: "✕", none: "–" };
const $ = (id) => document.getElementById(id);
const num = (n) => n.toLocaleString("de-DE");
let data = null;
let failed = false;

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function ago(sec) {
  sec = Math.max(0, Math.round(sec));
  if (sec < 90) return `vor ${sec} s`;
  if (sec < 5400) return `vor ${Math.round(sec / 60)} min`;
  return `vor ${Math.round(sec / 3600)} h`;
}

function when(value) {
  if (value.length === 10) { // nur Datum bekannt
    const [y, m, d] = value.split("-");
    return `${d}.${m}.${y}`;
  }
  return new Date(value).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" });
}

function duration(sec) {
  const d = Math.floor(sec / 86400), h = Math.floor(sec / 3600) % 24, m = Math.floor(sec / 60) % 60;
  if (d) return `${d} ${d === 1 ? "Tag" : "Tage"}, ${h} h`;
  return h ? `${h} h ${m} min` : `${m} min`;
}

const stamp = (ts) => when(new Date(ts * 1000).toISOString());
const time = (ts) => new Date(ts * 1000).toLocaleTimeString("de-DE", { timeStyle: "short" });

function icon(level) {
  const node = el("span", "icon", ICONS[level]);
  node.setAttribute("aria-hidden", "true");
  return node;
}

function badge(level, text) {
  const node = el("span", `state ${level}`);
  node.append(icon(level), el("span", "", text));
  return node;
}

function table(head, rows) {
  const node = el("table");
  if (head) {
    const tr = el("tr");
    tr.append(...head.map((h) => {
      const th = el(h ? "th" : "td", "", h);
      if (h) th.scope = "col";
      return th;
    }));
    const thead = el("thead");
    thead.append(tr);
    node.append(thead);
  }
  const body = el("tbody");
  for (const [label, ...cells] of rows) {
    const tr = el("tr");
    const th = el("th", "", label);
    th.scope = "row";
    tr.append(th, ...cells.map((c) => el("td", "", c)));
    body.append(tr);
  }
  node.append(body);
  return node;
}

const opened = new Set(); // aufgeklappte Details bleiben beim Neuladen der Daten offen

function details(key, title, ...content) {
  const node = el("details");
  node.open = opened.has(key);
  node.addEventListener("toggle", () => (node.open ? opened.add(key) : opened.delete(key)));
  node.append(el("summary", "muted", title), ...content);
  return node;
}

function bars(peer) {
  const wrap = el("div", "bars");
  const known = new Map(peer.history.map((b) => [b[0], b]));
  const size = data.bucket_seconds;
  const last = data.generated - (data.generated % size);
  let ok = 0, total = 0;
  for (let i = data.buckets - 1; i >= 0; i--) {
    const start = last - i * size;
    const b = known.get(start);
    let level = "none", label = "keine Daten";
    if (b) {
      ok += b[1];
      total += b[2];
      level = b[1] === b[2] ? "good" : b[1] ? "warning" : "critical";
      label = `${b[1]} von ${b[2]} Prüfungen verbunden`;
    }
    const bar = el("i", level);
    bar.title = `${time(start)} bis ${time(start + size)}: ${label}`;
    wrap.append(bar);
  }
  // Abrunden, damit 100 % wirklich ohne Ausfall heißt
  const pct = total ? `${(Math.floor((ok / total) * 1000) / 10).toLocaleString("de-DE")} % verbunden` : "keine Daten";
  wrap.setAttribute("role", "img");
  wrap.setAttribute("aria-label", `Letzte 24 Stunden: ${pct}`);
  return [wrap, pct];
}

// up ist null, wenn der Router gerade keine Werte liefert
function peerCard(peer, router) {
  const level = peer.up ? "good" : peer.expected && peer.up !== null ? "critical" : "none";
  const card = el("article", "peer");
  const top = el("div", "row");
  const name = el("div");
  const about = [peer.location, peer.asn && `AS${peer.asn}`].filter(Boolean).join(" · ");
  name.append(el("strong", "", peer.name), el("span", "muted", `  ${about}`));
  top.append(name, badge(level, peer.up ? "verbunden" : peer.up === null ? "unbekannt" : "nicht verbunden"));

  const facts = [];
  if (peer.since) facts.push(`BGP seit ${when(peer.since)}`);
  if (peer.latency !== null) facts.push(`Latenz ${num(peer.latency)} ms`);
  if (peer.handshake !== null) facts.push(`Tunnel-Handshake ${ago(peer.handshake)}`);
  else if (peer.tunnel === false) facts.push("Kein Tunnel-Handshake");

  const [chart, pct] = bars(peer);
  const foot = el("div", "row muted");
  foot.append(el("span", "", "vor 24 h"), el("span", "", pct), el("span", "", "jetzt"));
  card.append(top);
  if (facts.length) card.append(el("p", "muted", facts.join(" · ")));
  card.append(chart, foot);
  if (peer.routes) {
    const { ipv4, ipv6 } = peer.routes;
    const row = (label, key) => [label, num(ipv4[key]), num(ipv6[key])];
    card.append(details(`${router}/${peer.name}`, `Routen: ${num(ipv4.imported)} IPv4, ${num(ipv6.imported)} IPv6`,
      table(["", "IPv4", "IPv6"], [
        row("Angenommen", "imported"),
        row("Davon als bester Weg genutzt", "preferred"),
        row("An den Peer weitergegeben", "exported"),
        row("Updates empfangen", "received"),
        row("Updates vom Filter verworfen", "filtered"),
      ]), el("p", "muted", "Updates zählen seit dem Aufbau der BGP-Session.")));
  }
  return card;
}

// Karte für einen Dienst auf einem Router, der gerade keine Werte liefert
function unknownCard(title) {
  const card = el("article", "peer");
  const top = el("div", "row");
  top.append(el("strong", "", title), badge("none", "unbekannt"));
  card.append(top);
  return card;
}

function dnsCard(router) {
  const dns = router.dns;
  if (!router.reachable) return unknownCard(dns.name);
  const card = el("article", "peer");
  const top = el("div", "row");
  const name = el("div");
  name.append(el("strong", "", dns.name), el("span", "muted", `  ${router.name}`));
  top.append(name, badge(dns.up ? "good" : "critical", dns.up ? "antwortet" : "antwortet nicht"));
  const list = (counts) => Object.entries(counts).sort((a, b) => b[1] - a[1]).map(([k, v]) => [k, num(v)]);
  card.append(top, table(null, [
    ...(dns.resolvable === null ? [] : [["Im dn42 auflösbar", dns.resolvable ? "ja" : "nein"]]),
    ["Zonen", num(dns.zones)],
    ["Einträge", num(dns.records)],
    [dns.hours > 1 ? `Anfragen in ${dns.hours} Stunden` : "Anfragen in einer Stunde", dns.hours ? num(dns.queries) : "wird noch gezählt"],
  ]));
  if (dns.queries) {
    card.append(details(dns.name, "Anfragen nach Typ und Antwort",
      table(["Typ", "Anfragen"], list(dns.type)), table(["Antwort", "Anfragen"], list(dns.rcode))));
  }
  return card;
}

function birdCard(router) {
  if (!router.reachable) return unknownCard(router.name);
  const bird = router.bird_info;
  const card = el("article", "peer");
  const top = el("div", "row");
  top.append(el("strong", "", router.name), badge(router.bird ? "good" : "critical", router.bird ? "läuft" : "antwortet nicht"));
  const rows = [];
  if (bird.version) rows.push(["Version", bird.version]);
  if (bird.router_id) rows.push(["Router-ID", bird.router_id]);
  if (bird.boot) rows.push(["Läuft seit", `${stamp(bird.boot)} (${duration(data.generated - bird.boot)})`]);
  if (bird.reconfigured) rows.push(["Config zuletzt geladen", stamp(bird.reconfigured)]);
  if (bird.memory_bytes) rows.push(["Speicher", `${num(Math.round(bird.memory_bytes / 104857.6) / 10)} MB`]);
  rows.push(["Sichtbare Netzbetreiber (AS)", num(router.origins)]);
  rows.push(["ROA-Einträge", `${num(router.roas.ipv4)} IPv4, ${num(router.roas.ipv6)} IPv6`]);
  card.append(top, table(null, rows));
  return card;
}

const STATES = {
  ok: ["good", "läuft"],
  degraded: ["warning", "eingeschränkt"],
  down: ["critical", "keine Verbindung ins dn42"],
  unknown: ["critical", "nicht erreichbar"],
};

function routerCard(router) {
  const card = el("article", "peer");
  const top = el("div", "row");
  const name = el("div");
  name.append(el("strong", "", router.name), el("span", "muted", `  ${router.location}`));
  top.append(name, badge(...STATES[router.state]));
  card.append(top);
  if (!router.reachable) {
    card.append(el("p", "muted", "Der Router liefert gerade keine Werte. Seine Peers können trotzdem verbunden sein."));
    return card;
  }
  const main = router.peers.filter((p) => p.expected);
  card.append(table(null, [
    ["Hostname", router.host],
    ["Peers verbunden", main.length ? `${main.filter((p) => p.up).length} von ${main.length}` : "noch keine eigenen"],
    ["Netze im dn42", `${num(router.routes.ipv4)} IPv4, ${num(router.routes.ipv6)} IPv6`],
    ["BIRD", router.bird ? "läuft" : "antwortet nicht"],
    ["Routenprüfung (ROA)", router.rpki ? "aktiv" : "getrennt"],
    [`DNS ${router.dns.name.split(".")[0]}`, router.dns.up ? "antwortet" : "antwortet nicht"],
  ]));
  return card;
}

// Peers unter dem Namen ihres Routers. Ohne eigene Peers steht dort der Text aus empty.
function peerGroups(filter, empty) {
  const nodes = [];
  for (const router of data.routers) {
    const peers = router.peers.filter(filter);
    if (!peers.length && !empty) continue;
    nodes.push(el("h3", "", `${router.name}, ${router.location}`));
    if (peers.length) nodes.push(...peers.map((p) => peerCard(p, router.name)));
    else nodes.push(el("p", "muted", router.reachable ? empty : "Keine Werte vom Router."));
  }
  return nodes;
}

function banner() {
  let level, text, note;
  if (!data) {
    if (!failed) return;
    [level, text, note] = ["none", "Status unbekannt", "Die Statusdaten sind nicht erreichbar."];
  } else {
    const age = Date.now() / 1000 - data.generated;
    note = `Letzte Prüfung ${ago(age)}`;
    if (age > STALE) {
      [level, text] = ["none", "Status unbekannt, die Daten sind veraltet"];
    } else {
      [level, text] = {
        ok: ["good", "Alles läuft"],
        degraded: ["warning", "Eingeschränkt"],
        down: ["critical", "Keine Verbindung ins dn42"],
      }[data.overall];
    }
  }
  $("banner").className = `banner ${level}`;
  $("banner").querySelector(".icon").textContent = ICONS[level];
  if ($("headline").textContent !== text) $("headline").textContent = text;
  $("updated").textContent = note;
}

function render() {
  $("who").textContent = `AS${data.asn} · ${data.routers.length} Router`;
  $("routers").replaceChildren(...data.routers.map(routerCard));
  $("links").replaceChildren(...data.links.map((l) => peerCard(l, "links")));
  $("linksec").hidden = !data.links.length;
  $("active").replaceChildren(...peerGroups((p) => p.expected, "Noch keine eigenen Peers, der Weg ins dn42 geht über den anderen Router."));
  const other = peerGroups((p) => !p.expected);
  $("others").replaceChildren(...other);
  $("othersec").hidden = !other.length;
  $("dns").replaceChildren(...data.routers.map(dnsCard),
    el("p", "muted note", "Anfragen zählen nur in vollen Stunden, ohne die eigenen Prüfungen dieser Seite."));
  const web = data.dn42_web;
  $("bird").replaceChildren(...data.routers.map(birdCard), el("p", "muted note", web.cert_expires
    ? `Das Zertifikat für ${web.name} gilt bis ${new Date(web.cert_expires * 1000).toLocaleDateString("de-DE")}.`
    : `${web.name} ist per HTTPS nicht erreichbar.`));
}

async function load() {
  try {
    const res = await fetch("status.json", { cache: "no-store" });
    if (!res.ok) throw new Error(res.status);
    data = await res.json();
    render();
  } catch (err) {
    failed = true;
    console.error(err);
  }
  banner();
}

load();
setInterval(load, 60000);
setInterval(banner, 5000);
