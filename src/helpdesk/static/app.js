const $ = (id) => document.getElementById(id);
function cell(tr, text) { const td = document.createElement("td"); td.textContent = String(text); tr.appendChild(td); return td; }
$("new").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const r = await fetch("/api/tickets", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: $("title").value, body: $("body").value, customer_email: $("email").value }) });
  const b = await r.json().catch(() => ({}));
  $("msg").textContent = r.ok ? `Ticket #${b.id} created: ${b.category} / ${b.priority}` + (b.triage.needs_human ? " — waiting for an agent to confirm." : ".")
                              : `Could not create the ticket: ${typeof b.detail === "string" ? b.detail : "check the fields"}`;
  if (r.ok) ev.target.reset();
});
$("load").addEventListener("click", async () => {
  const s = $("filter").value;
  const r = await fetch("/api/tickets" + (s ? "?status=" + encodeURIComponent(s) : ""), { headers: { "X-Agent-Token": $("token").value } });
  const rows = $("rows"); rows.replaceChildren();
  if (!r.ok) { $("msg").textContent = `Queue unavailable (${r.status})`; return; }
  const tickets = await r.json();
  $("msg").textContent = `Loaded ${tickets.length} ticket${tickets.length === 1 ? "" : "s"}.`;
  for (const t of tickets) {
    const tr = document.createElement("tr"); tr.dataset.id = t.id;
    cell(tr, t.id);
    const title = cell(tr, "");
    if (window.__UNSAFE_TITLES) title.innerHTML = t.title; else title.textContent = t.title;
    cell(tr, t.category); cell(tr, t.priority); cell(tr, t.status);
    const tri = cell(tr, "");
    const b = document.createElement("span"); b.className = "badge " + (t.triage.needs_human ? "human" : "ai");
    b.textContent = t.triage.needs_human ? "needs human" : `AI ${Math.round(t.triage.confidence * 100)}%`; tri.appendChild(b);
    rows.appendChild(tr);
  }
});
