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

const time = (ts) => new Date(ts * 1000).toLocaleTimeString("de-DE", { timeStyle: "short" });

function icon(level) {
  const node = el("span", "icon", ICONS[level]);
  node.setAttribute("aria-hidden", "true");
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
  const pct = (Math.floor((ok / total) * 1000) / 10).toLocaleString("de-DE");
  wrap.setAttribute("role", "img");
  wrap.setAttribute("aria-label", `Letzte 24 Stunden: ${pct} % der Prüfungen verbunden`);
  return [wrap, pct];
}

function peerCard(peer) {
  const level = peer.up ? "good" : peer.expected ? "critical" : "none";
  const card = el("article", "peer");
  const top = el("div", "row");
  const name = el("div");
  name.append(el("strong", "", peer.name), el("span", "muted", `  ${peer.location} · AS${peer.asn}`));
  const state = el("span", `state ${level}`);
  state.append(icon(level), el("span", "", peer.up ? "verbunden" : "nicht verbunden"));
  top.append(name, state);

  const facts = [];
  if (peer.since) facts.push(`BGP seit ${when(peer.since)}`);
  if (peer.routes) facts.push(`Routen: ${num(peer.routes.ipv4)} IPv4, ${num(peer.routes.ipv6)} IPv6`);
  if (peer.handshake !== null) facts.push(`Tunnel-Handshake ${ago(peer.handshake)}`);
  else if (peer.tunnel === false) facts.push("Kein Tunnel-Handshake");

  const [chart, pct] = bars(peer);
  const foot = el("div", "row muted");
  foot.append(el("span", "", "vor 24 h"), el("span", "", `${pct} % verbunden`), el("span", "", "jetzt"));
  card.append(top);
  if (facts.length) card.append(el("p", "muted", facts.join(" · ")));
  card.append(chart, foot);
  return card;
}

function tile(label, value, note) {
  const node = el("div", "tile");
  node.append(el("span", "muted", label), el("b", "", value), el("span", "muted", note));
  return node;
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
  $("who").textContent = `${data.host} · AS${data.asn}`;
  const main = data.peers.filter((p) => p.expected);
  const other = data.peers.filter((p) => !p.expected);
  $("tiles").replaceChildren(
    tile("Peers verbunden", `${main.filter((p) => p.up).length} von ${main.length}`, data.bird ? "BIRD läuft" : "BIRD antwortet nicht"),
    tile("Netze IPv4", num(data.routes.ipv4), "in der Routing-Tabelle"),
    tile("Netze IPv6", num(data.routes.ipv6), "in der Routing-Tabelle"),
    tile("Routenprüfung (ROA)", data.rpki ? "aktiv" : "getrennt", `${num(data.roas.ipv4 + data.roas.ipv6)} Einträge`),
  );
  $("active").replaceChildren(...main.map(peerCard));
  $("others").replaceChildren(...other.map(peerCard));
  $("othersec").hidden = !other.length;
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
