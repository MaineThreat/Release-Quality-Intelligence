// DevPlat Console. Calls the same /v1 API as every other surface. Errors show the API's message unchanged so the
// Console, CLI and MCP server all say the same thing (the cross-surface harness checks this).
"use strict";
const SHOW_API_MESSAGE = true;
const GENERIC = "Something went wrong. Try again.";
const token = (() => { try { return localStorage.getItem("devplat_token") || "dev-token"; } catch { return "dev-token"; } })();

async function api(method, path, body) {
  const r = await fetch(path, { method, headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined });
  const data = r.status === 204 ? null : await r.json();
  if (!r.ok) { const e = new Error(data.error.message); e.code = data.error.code; e.field = data.error.field; throw e; }
  return data;
}

function showError(e) {
  const box = document.getElementById("error");
  box.textContent = SHOW_API_MESSAGE ? e.message : GENERIC;
  box.hidden = false;
  if (e.field) { const f = document.getElementById(e.field); if (f) { f.setAttribute("aria-invalid", "true"); f.focus(); } }
}
function clearError() {
  const box = document.getElementById("error"); box.hidden = true; box.textContent = "";
  document.querySelectorAll("[aria-invalid]").forEach((el) => el.removeAttribute("aria-invalid"));
}

async function render() {
  const { projects } = await api("GET", "/v1/projects");
  const table = document.getElementById("projects"), body = table.querySelector("tbody");
  document.getElementById("empty").hidden = projects.length > 0;
  table.hidden = projects.length === 0;
  body.replaceChildren(...projects.map((p) => {
    const tr = document.createElement("tr"); tr.dataset.id = p.id;
    for (const [i, v] of [p.name, p.id, p.region, p.tier, p.description || ""].entries()) {
      const td = document.createElement("td"); td.textContent = v; if (i === 4) td.className = "desc"; tr.append(td);
    }
    const td = document.createElement("td"), b = document.createElement("button");
    b.type = "button"; b.className = "secondary"; b.textContent = "Delete"; b.setAttribute("aria-label", `Delete ${p.name}`);
    b.addEventListener("click", async () => {
      clearError();
      try { await api("DELETE", `/v1/projects/${p.id}`); document.getElementById("status").textContent = `Deleted ${p.name}.`; await render(); }
      catch (e) { showError(e); }
    });
    td.append(b); tr.append(td); return tr;
  }));
}

document.getElementById("create").addEventListener("submit", async (ev) => {
  ev.preventDefault(); clearError();
  const f = ev.target, body = { name: f.name.value.trim(), region: f.region.value };
  if (f.tier.value) body.tier = f.tier.value;
  if (f.description.value.trim()) body.description = f.description.value.trim();
  try {
    const p = await api("POST", "/v1/projects", body);
    document.getElementById("status").textContent = `Created ${p.name} (${p.id}).`;
    f.reset(); await render();
  } catch (e) { showError(e); }
});

render().catch(showError);
