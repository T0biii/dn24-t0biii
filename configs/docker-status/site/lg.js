"use strict";
const $ = (id) => document.getElementById(id);

async function ask(event) {
  event.preventDefault();
  const router = $("router").value;
  const type = $("type").value;
  const target = $("target").value.trim();
  $("go").disabled = true;
  $("out").hidden = true;
  $("msg").textContent = type === "trace" ? "Läuft, das kann 20 Sekunden dauern …" : "Läuft …";
  try {
    const res = await fetch(`api/lg?${new URLSearchParams({ router, type, target })}`, { cache: "no-store" });
    if (res.status === 429) throw new Error("Zu viele Abfragen. Bitte warte kurz.");
    const body = await res.json().catch(() => ({ error: "Das Looking Glass antwortet nicht." }));
    if (body.error) throw new Error(body.error);
    $("msg").textContent = `${$("type").selectedOptions[0].text} ${target} von ${router}`;
    $("out").textContent = body.output || "Keine Ausgabe.";
    $("out").hidden = false;
  } catch (err) {
    $("msg").textContent = err instanceof TypeError ? "Das Looking Glass ist nicht erreichbar." : err.message;
  }
  $("go").disabled = false;
}

$("form").addEventListener("submit", ask);
for (const b of document.querySelectorAll("[data-target]")) {
  b.addEventListener("click", () => { $("target").value = b.dataset.target; $("target").focus(); });
}
