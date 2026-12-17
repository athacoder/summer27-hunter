// Job text comes from third-party sites, so every value goes through esc() before touching innerHTML.
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const safeUrl = (u) => (/^https:\/\//i.test(String(u)) ? esc(u) : "#");
const $ = (s) => document.querySelector(s);
const api = async (path, opts = {}) => {
  const r = await fetch(path, { headers: { "Content-Type": "application/json", "X-Hunter": "1" }, ...opts });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
};
const STATUSES = ["new", "shortlisted", "opened", "applied", "interview", "offer", "rejected", "skipped"];
const RESUMES = { ai_ml: "AI/ML", data_science: "Data science", data_analyst: "Data analyst", swe: "Software", general: "General" };
const ago = (t) => { if (!t) return "never"; const h = (Date.now() / 1000 - t) / 3600; return h < 1 ? `${Math.round(h * 60)} min ago` : h < 48 ? `${h.toFixed(1)} h ago` : `${Math.round(h / 24)} days ago`; };
let jobs = [];

async function loadStats() {
  const s = await api("/api/stats");
  const applied = (s.by_status.applied || 0) + (s.by_status.interview || 0) + (s.by_status.offer || 0);
  $("#sub").textContent = s.refreshing ? "Refreshing all sources…" : `Last refresh ${ago(s.last_refresh)} · ${s.boards - s.boards_failed}/${s.boards} boards answered`;
  $("#stats").innerHTML = [
    [s.by_region.india || 0, "open in India"], [s.by_region.remote || 0, "open remote"], [s.new_24h_india_remote, "new in 24 h (India + remote)"],
    [s.by_status.shortlisted || 0, "shortlisted"], [applied, "applied"], [s.by_status.interview || 0, "interviews"],
    [s.by_region.abroad || 0, "abroad (visa needed)"],
    [`${s.picks.A || 0} + ${s.picks.B || 0}`, "picks: tier A + tier B"],
    [`${s.mail.drafted || 0} / ${s.mail.sent || 0}`, "emails drafted / sent"],
  ].map(([n, l]) => `<div class="stat"><b>${n}</b><span>${l}</span></div>`).join("");
  $("#refreshBtn").disabled = s.refreshing;
  $("#refreshBtn").textContent = s.refreshing ? "Refreshing…" : "Refresh now";
  return s;
}

async function loadCheck() {
  const r = await api("/api/verify");
  const worst = r.checks.some((c) => c.status === "fail") ? "fail" : r.checks.some((c) => c.status === "warn") ? "warn" : r.checks.length ? "pass" : "";
  const b = $("#checkBadge");
  b.className = `badge ${worst}`;
  b.textContent = r.at ? `Self-check: ${worst} · ${ago(r.at)}` : "Self-check: not run";
  $("#check").innerHTML = `<div class="row"><button id="runCheck" class="primary">Run self-check (offline)</button><button id="runCheckOnline">Run with live re-fetch</button></div>` +
    r.checks.map((c) => `<div class="check ${c.status}"><span class="st">${c.status.toUpperCase()}</span><b>${esc(c.name)}</b> — ${esc(c.detail)}
      ${c.items.length ? `<ul>${c.items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>` : ""}</div>`).join("");
  $("#runCheck").onclick = () => runCheck(false);
  $("#runCheckOnline").onclick = () => runCheck(true);
}
async function runCheck(online) {
  $("#check").insertAdjacentHTML("afterbegin", `<p class="muted">Running${online ? " (re-fetching top jobs)" : ""}…</p>`);
  await api(`/api/verify?online=${online}`, { method: "POST" });
  loadCheck();
}

function params() {
  const region = [...document.querySelectorAll("#regionChips input:checked")].map((i) => i.value).join(",");
  return new URLSearchParams({ region, term: $("#term").value, family: $("#family").value, status: $("#status").value,
    q: $("#q").value.trim(), hide_flagged: $("#hideFlagged").checked });
}

async function loadJobs() {
  jobs = await api(`/api/jobs?${params()}`);
  $("#count").textContent = jobs.length >= 500 ? "Top 500 matches shown, best first. Narrow the filters to see others." : `${jobs.length} jobs, best match first`;
  $("#jobs").innerHTML = jobs.map((j, i) => `
    <div class="job ${["applied", "interview", "offer"].includes(j.status) ? "applied" : ""}">
      <div class="score">${j.score}<small>match</small><div class="bar"><i style="width:${j.score}%"></i></div></div>
      <div>
        <div class="title" data-i="${i}">${esc(j.title)}</div>
        <div class="meta"><b>${esc(j.company)}</b> · ${esc(j.locations.slice(0, 3).join(" · "))}${j.locations.length > 3 ? ` +${j.locations.length - 3}` : ""}
          <span class="tag region-${j.region}">${j.region}</span><span class="tag">${esc(j.term)}</span>
          ${j.flags.map((f) => `<span class="tag flag">${esc(f)}</span>`).join("")}
          <span class="muted">via ${esc(j.source)}</span></div>
      </div>
      <div class="actions">
        <select data-resume="${i}" title="Resume to attach">${Object.entries(RESUMES).map(([k, v]) => `<option value="${k}" ${k === j.resume ? "selected" : ""}>${v}</option>`).join("")}</select>
        <select data-status="${i}">${STATUSES.map((s) => `<option ${s === j.status ? "selected" : ""}>${s}</option>`).join("")}</select>
        <button class="primary" data-apply="${i}">Apply ↗</button>
      </div>
    </div>`).join("") || `<p class="muted">Nothing matches these filters yet. Indian Summer 2027 postings mostly appear from January; the server checks every 6 hours.</p>`;
}

let picks = [];
function pickCard(j, i) {
    const m = j.mail || {};
    const mail = m.status === "drafted" || m.status === "sent"
      ? `<span class="tag ${m.status === "sent" ? "region-india" : ""}">email ${m.status}: ${esc(m.to)}${m.kind === "general" ? " (general inbox)" : ""}</span>`
      : m.status === "no_address" ? `<span class="tag flag">no published email; apply via posting</span>` : "";
    const done = ["applied", "interview", "offer"].includes(j.status);
    return `<div class="job pick ${done ? "applied" : ""}">
      <div class="score">${j.score}<small>tier ${esc(j.tier)}</small><div class="bar"><i style="width:${j.score}%"></i></div></div>
      <div>
        <div class="title" data-i="${i}">${esc(j.title)}</div>
        <div class="meta"><b>${esc(j.company)}</b> · ${esc(j.locations.slice(0, 2).join(" · "))}
          <span class="tag region-${j.region}">${j.region}</span><span class="tag">${esc(j.term)}</span>${mail}</div>
        <ul class="reasons">${j.reasons.map((r) => `<li>${esc(r)}</li>`).join("") || "<li>no penalties</li>"}</ul>
        ${j.skills.length ? `<div class="meta">skills it asks for that you show: ${esc(j.skills.join(", "))}</div>` : ""}
        ${j.resume_note ? `<div class="meta">resume: ${esc(j.resume_note)}</div>` : ""}
        ${m.source ? `<div class="meta">address found on ${/^https:/.test(m.source) ? `<a href="${safeUrl(m.source)}" target="_blank" rel="noopener">${esc(m.source)}</a>` : esc(m.source)}</div>` : ""}
        ${m.status === "no_address" && m.note ? `<div class="meta">email: ${esc(m.note)}</div>` : ""}
        ${m.body ? `<details class="mail"><summary>Email${m.sent_at ? ` (sent ${new Date(m.sent_at * 1000).toLocaleDateString()})` : ""}: ${esc(m.subject)}</summary>
          <div class="mailbox"><div class="muted">To: ${esc(m.to)}</div><pre>${esc(m.body)}</pre></div></details>` : ""}
      </div>
      <div class="actions col-actions">
        ${j.resume ? `<a href="/api/resume/${encodeURIComponent(j.resume)}" target="_blank"><button>Resume PDF</button></a>` : ""}
        ${m.has_eml && m.status !== "sent" ? `<a href="/api/outreach/${encodeURIComponent(j.company)}/eml"><button title="Opens in Outlook/Thunderbird as an unsent draft with the resume attached">Email draft (.eml)</button></a>` : ""}
        ${m.status === "sent" ? ""
          : m.gmail_draft ? `<a href="${safeUrl(m.gmail_draft)}" target="_blank" rel="noopener"><button title="The draft saved in your Gmail; attach the resume, then send">Gmail draft ↗</button></a>`
          : m.gmail ? `<a href="${safeUrl(m.gmail)}" target="_blank" rel="noopener"><button title="Gmail compose window; attach the resume yourself">Open in Gmail</button></a>` : ""}
        ${m.status === "drafted" || m.status === "sent" ? `<button data-mail="${i}">${m.status === "sent" ? "Undo sent" : "Mark sent"}</button>` : ""}
        <select data-pstatus="${i}">${STATUSES.map((s) => `<option ${s === j.status ? "selected" : ""}>${s}</option>`).join("")}</select>
        <button class="primary" data-papply="${i}">Apply ↗</button>
      </div>
    </div>`;
}
async function loadPicks() {
  picks = await api("/api/picks");
  $("#picks").innerHTML = picks.map(pickCard).join("") || `<p class="muted">No picks yet. Run <code>python -m hunter.picks</code>.</p>`;
  // Same indices as the Picks tab, so both lists share the click handlers.
  $("#rpicks").innerHTML = picks.map((j, i) => (j.remote ? pickCard(j, i) : "")).join("")
    || `<p class="muted">No remote roles score 60 or more right now.</p>`;
}
async function loadRemote() {
  const [p] = await Promise.all([api("/api/remote-programs"), loadPicks()]);
  $("#programs").innerHTML = p.programs.map((x) => `
    <div class="job pick">
      <div class="score"><small>${esc(x.status)}</small></div>
      <div>
        <div class="title"><a href="${safeUrl(x.url)}" target="_blank" rel="noopener">${esc(x.name)}</a>
          ${x.stretch ? `<span class="tag flag">a step outside your main track</span>` : ""}</div>
        <div class="meta"><span class="tag">${esc(x.kind)}</span> checked ${esc(x.checked)}</div>
        <ul class="reasons"><li><b>When:</b> ${esc(x.when)}</li><li><b>Who:</b> ${esc(x.eligibility)}</li>
          <li><b>Pay:</b> ${esc(x.paid)}</li><li><b>Remote:</b> ${esc(x.remote)}</li></ul>
        <div class="meta"><b>Why it fits you:</b> ${esc(x.fit)}</div>
      </div>
    </div>`).join("");
  $("#ruled-out").innerHTML = p.ruled_out.map((x) => `<li><b>${esc(x.name)}:</b> ${esc(x.why)}</li>`).join("");
}
async function onPickClick(e) {
  const t = e.target;
  if (t.dataset.papply) {
    const j = picks[t.dataset.papply];
    if (!/^https:\/\//i.test(j.apply_url)) return;
    window.open(j.apply_url, "_blank", "noopener");
    if (["new", "shortlisted"].includes(j.status)) await setStatus(j, "opened");
    loadStats();
  } else if (t.dataset.mail) {
    const j = picks[t.dataset.mail];
    await api("/api/outreach/status", { method: "POST", body: JSON.stringify({ company: j.company, status: j.mail.status === "sent" ? "drafted" : "sent" }) });
    loadPicks(); loadStats();
  } else if (t.dataset.i) openDrawer(picks[t.dataset.i].key);
}
async function onPickChange(e) {
  const t = e.target;
  if (t.dataset.pstatus) { await setStatus(picks[t.dataset.pstatus], t.value); loadStats(); loadPicks(); }
}
for (const id of ["#picks", "#rpicks"]) {
  $(id).addEventListener("click", onPickClick);
  $(id).addEventListener("change", onPickChange);
}

async function setStatus(j, status, extra = {}) {
  await api("/api/status", { method: "POST", body: JSON.stringify({ key: j.key, status, resume: j.resume, ...extra }) });
  j.status = status;
}

$("#jobs").addEventListener("click", async (e) => {
  const t = e.target;
  if (t.dataset.apply) {
    const j = jobs[t.dataset.apply];
    if (!/^https:\/\//i.test(j.apply_url)) return;
    window.open(j.apply_url, "_blank", "noopener");
    if (["new", "shortlisted"].includes(j.status)) await setStatus(j, "opened");
    loadStats();
  } else if (t.dataset.i) openDrawer(jobs[t.dataset.i].key);
});
$("#jobs").addEventListener("change", async (e) => {
  const t = e.target;
  if (t.dataset.status) { await setStatus(jobs[t.dataset.status], t.value); loadStats(); loadJobs(); }
  if (t.dataset.resume) { const j = jobs[t.dataset.resume]; j.resume = t.value; await setStatus(j, j.status === "new" ? "shortlisted" : j.status); }
});

async function openDrawer(key) {
  const j = await api(`/api/jobs/${encodeURIComponent(key)}/detail`);
  $("#drawerBody").innerHTML = `
    <h2>${esc(j.title)}</h2>
    <div class="meta"><b>${esc(j.company)}</b> · ${esc(j.locations.join(" · "))}</div>
    <div class="meta"><span class="tag">${esc(j.term)}</span><span class="tag region-${j.region}">${j.region}</span>
      ${j.flags.map((f) => `<span class="tag flag">${esc(f)}</span>`).join("")} match ${j.score}
      ${j.matched.length ? ` · skills found: ${esc(j.matched.join(", "))}` : ""}</div>
    <div class="row"><a href="${safeUrl(j.apply_url)}" target="_blank" rel="noopener"><button class="primary">Open application ↗</button></a>
      <a href="${safeUrl(j.url)}" target="_blank" rel="noopener"><button>Posting ↗</button></a></div>
    <h3>Notes</h3><textarea id="notes" placeholder="Referral, contact, deadline…">${esc(j.notes || "")}</textarea>
    <div class="row"><button id="saveNotes">Save notes</button></div>
    <h3>Draft an answer (local Ollama, free)</h3>
    <textarea id="question">Why are you interested in this role at ${esc(j.company)}?</textarea>
    <div class="row"><button id="draftBtn">Draft</button><span class="muted" id="draftState"></span></div>
    <div id="draftOut"></div>
    <h3>Description</h3><div class="desc">${esc(j.description || "No description from this source. Open the posting.")}</div>`;
  $("#drawer").classList.remove("hidden");
  $("#saveNotes").onclick = async () => { await api("/api/status", { method: "POST", body: JSON.stringify({ key, status: j.status, notes: $("#notes").value }) }); $("#saveNotes").textContent = "Saved"; };
  $("#draftBtn").onclick = async () => {
    $("#draftState").textContent = "Writing with the local model (can take a minute)…";
    try {
      const d = await api("/api/draft", { method: "POST", body: JSON.stringify({ key, question: $("#question").value }) });
      $("#draftOut").innerHTML = `<div class="draftOut">${esc(d.answer)}</div><p class="muted">${esc(d.note)}</p>`;
      $("#draftState").textContent = "";
    } catch (err) { $("#draftState").textContent = err.message; }
  };
}
$("#closeDrawer").onclick = () => $("#drawer").classList.add("hidden");
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#drawer").classList.add("hidden"); });

async function loadOutreach() {
  const rows = await api("/api/outreach");
  const n = (s) => rows.filter((r) => r.status === s).length;
  const day = (t) => (t ? new Date(t * 1000).toLocaleDateString() : "");
  $("#outreachSummary").textContent = `${n("sent")} sent · ${n("drafted")} drafted, waiting for you · ${n("no_address")} companies with no usable address (apply through the posting)`;
  $("#outreach").innerHTML = `<table class="tbl"><thead><tr><th>Company</th><th>Role</th><th>Status</th><th>To</th><th>Where the address came from / why none</th><th></th></tr></thead><tbody>` +
    rows.map((r) => `<tr class="st-${esc(r.status)}"><td><b>${esc(r.company)}</b></td><td>${esc(r.title || "")}${r.score ? ` <span class="muted">(${r.score})</span>` : ""}</td>
      <td><span class="tag ${r.status === "sent" ? "region-india" : r.status === "no_address" ? "flag" : ""}">${esc(r.status.replace("_", " "))}</span> ${r.status === "sent" ? esc(day(r.sent_at)) : ""}</td>
      <td>${esc(r.to_addr || "-")}${r.kind === "general" ? ' <span class="muted">(general inbox)</span>' : ""}</td>
      <td class="muted">${/^https:/.test(r.source_url || "") ? `<a href="${safeUrl(r.source_url)}" target="_blank" rel="noopener">${esc(r.source_url)}</a>` : esc(r.source_url || r.note || "")}</td>
      <td>${r.gmail_draft_url && r.status !== "sent" ? `<a href="${safeUrl(r.gmail_draft_url)}" target="_blank" rel="noopener">Gmail draft ↗</a>` : ""}</td></tr>`).join("") +
    `</tbody></table>`;
}

async function loadBoard() {
  const all = await api("/api/jobs?region=&status=shortlisted,opened,applied,interview,offer,rejected&include_inactive=true");
  $("#board").innerHTML = ["shortlisted", "opened", "applied", "interview", "offer", "rejected"].map((s) => {
    const items = all.filter((j) => j.status === s);
    return `<div class="col"><h3>${s} (${items.length})</h3>${items.map((j) => `<div class="card" data-key="${esc(j.key)}"><b>${esc(j.company)}</b>${esc(j.title)}${j.active ? "" : ' <span class="tag flag">closed</span>'}${j.applied ? `<div class="muted">applied ${new Date(j.applied * 1000).toLocaleDateString()}</div>` : ""}</div>`).join("")}</div>`;
  }).join("");
}
$("#board").addEventListener("click", (e) => { const c = e.target.closest(".card"); if (c) openDrawer(c.dataset.key); });

async function loadLinks() {
  const l = await api("/api/links");
  $("#links").innerHTML = l.map((x) => `<a href="${safeUrl(x.url)}" target="_blank" rel="noopener"><b>${esc(x.name)}</b><br><span class="muted">${esc(new URL(x.url).host)}</span></a>`).join("");
}

document.querySelectorAll(".tabs button").forEach((b) => b.onclick = () => {
  document.querySelectorAll(".tabs button, .tab").forEach((x) => x.classList.remove("active"));
  b.classList.add("active"); $(`#tab-${b.dataset.tab}`).classList.add("active");
  ({ picks: loadPicks, remote: loadRemote, outreach: loadOutreach, tracker: loadBoard, links: loadLinks, check: loadCheck, jobs: loadJobs })[b.dataset.tab]?.();
});
document.querySelectorAll(".filters input, .filters select").forEach((el) => el.addEventListener(el.type === "search" ? "input" : "change", loadJobs));
$("#checkBadge").onclick = () => document.querySelector('.tabs [data-tab="check"]').click();
$("#refreshBtn").onclick = async () => { await api("/api/refresh", { method: "POST" }); loadStats(); };

let wasRefreshing = false;
setInterval(async () => { const s = await loadStats(); if (wasRefreshing && !s.refreshing) { loadJobs(); loadCheck(); } wasRefreshing = s.refreshing; }, 15000);
loadStats(); loadPicks(); loadJobs(); loadCheck();
