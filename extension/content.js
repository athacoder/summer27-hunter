// Runs on career pages. Fills the form, shows a small panel, and records "applied" when you submit.
(() => {
  if (window.__s27Loaded) return;
  window.__s27Loaded = true;
  const F = window.S27Filler;
  const send = (msg) => new Promise((res) => chrome.runtime.sendMessage(msg, (r) => res(r || { ok: false, error: chrome.runtime.lastError?.message })));
  let job = null, jobUrl = null, profile = null, lastReport = null, filling = false;

  const looksLikeForm = () => document.querySelector('input[type=email], input[name*="email" i], input[type=file], [data-automation-id="email"]');

  async function context() {
    if (!profile) {
      const p = await send({ type: "profile" });
      if (!p.ok) { panel(`Hunter server is not running. Start <b>start.bat</b>, then press Alt+Shift+F.`); return null; }
      profile = p.data;
    }
    await matchJob();
    // Untracked page: the country is unknown, so sponsorship questions are left to the user rather than guessed.
    return { region: job?.region || null, resume: job?.resume || guessResume() };
  }

  // Single-page sites move to another posting without reloading; the tracked job must follow the URL.
  async function matchJob() {
    if (jobUrl === location.href) return job;
    jobUrl = location.href;
    const m = await send({ type: "match", url: location.href });
    job = m.ok ? m.data.job : null;
    lastReport = null;
    return job;
  }

  function guessResume() {
    const t = (document.title + " " + (document.querySelector("h1, h2")?.innerText || "")).toLowerCase();
    if (/\b(ai|ml|machine learning|llm|nlp|genai|research)\b/.test(t)) return "ai_ml";
    if (/data scien|quant|statistic/.test(t)) return "data_science";
    if (/analyst|analytics|business intelligence/.test(t)) return "data_analyst";
    if (/software|developer|engineer|sde|swe|backend|frontend|full ?stack/.test(t)) return "swe";
    return "general";
  }

  async function fetchResume(variant) {
    const r = await send({ type: "resume", variant });
    if (!r.ok) return null;
    const bin = atob(r.data.b64), arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return { data: arr, name: r.data.name };
  }

  async function fill() {
    if (filling) return;
    filling = true;
    try {
      const ctx = await context();
      if (!ctx) return;
      const rep = await F.fillForm(document, profile, ctx, { fetchResume });
      if (lastReport && rep.filled.length === 0 && !rep.attached) return; // nothing new on this step
      lastReport = rep;
      const open = F.openQuestions(document);
      panel(`<b>${rep.filled.length}</b> fields filled${rep.attached ? ` · resume <b>${escapeHtml(rep.attached)}</b> attached` : ""}` +
        (rep.left.length ? `<br><span style="color:#e8590c"><b>${rep.left.length}</b> need you (orange)</span>` : "<br>No required gaps found") +
        (open.length ? `<br>${open.length} open question(s) <button data-s27="draft">Draft with local AI</button>` : "") +
        (job ? `<br><small>${escapeHtml(job.company)} · ${escapeHtml(job.title)}</small>` : "<br><small>Not in your tracker (filled anyway)</small>"));
      if (job && ["new", "shortlisted"].includes(job.status)) send({ type: "status", key: job.key, status: "opened", resume: ctx.resume, only_from: ["new", "shortlisted"] });
    } finally { filling = false; }
  }

  async function draftAll() {
    const ctx = await context();
    for (const q of F.openQuestions(document)) {
      q.el.style.outline = "2px dashed #4c6ef5";
      const r = await send({ type: "draft", key: job?.key, question: q.question, title: document.title, page_text: document.body.innerText.slice(0, 4000) });
      if (r.ok && !q.el.value.trim()) {
        const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
        setter.call(q.el, r.data.answer);
        q.el.dispatchEvent(new Event("input", { bubbles: true }));
        q.el.dispatchEvent(new Event("change", { bubbles: true }));
      } else if (!r.ok) { panel(`Draft failed: ${escapeHtml(r.error)}`); return; }
    }
    panel("Drafts written into the empty questions (blue dashes). <b>Read and edit them</b> before you submit.");
  }

  const escapeHtml = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  function panel(html) {
    let el = document.getElementById("s27-panel");
    if (!el) {
      el = document.createElement("div");
      el.id = "s27-panel";
      el.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:2147483647;max-width:320px;background:#fff;color:#111;border:1px solid #ccd;border-radius:12px;box-shadow:0 8px 30px rgba(0,0,0,.18);padding:12px 14px;font:13px/1.45 'Segoe UI',system-ui,sans-serif";
      el.addEventListener("click", async (e) => {
        const a = e.target.dataset?.s27;
        if (a === "close") el.remove();
        if (a === "fill") { lastReport = null; fill(); }
        if (a === "draft") draftAll();
        if (a === "applied" && job) { await send({ type: "status", key: job.key, status: "applied", only_from: EARLY }); job.status = "applied"; panel("Marked <b>applied</b> in your tracker."); }
      });
      document.documentElement.appendChild(el);
    }
    el.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px"><b style="color:#3b5bdb">Summer '27 Hunter</b><span data-s27="close" style="cursor:pointer;font-size:16px">×</span></div>${html}
      <div style="margin-top:8px;display:flex;gap:6px"><button data-s27="fill">Fill again</button>${job ? '<button data-s27="applied">Mark applied</button>' : ""}</div>
      <div style="margin-top:6px;color:#667085;font-size:11px">Check everything, then press the site's Submit yourself.</div>`;
  }

  // Record "applied" only once the site confirms it. A Submit click alone can fail validation or captcha.
  const EARLY = ["new", "shortlisted", "opened"];
  const CONFIRMED = /thank(s| you) for (applying|your (application|interest))|application (has been |was )?(submitted|received)|we('ve| have) received your application/i;
  const CONFIRMED_ALL = new RegExp(CONFIRMED.source, "gi");
  let watching = false;
  document.addEventListener("click", (e) => {
    const b = e.target.closest?.("button, input[type=submit]");
    if (!b || !job || watching || b.closest("#s27-panel") || !/submit|send application/i.test(b.innerText || b.value || "")) return;
    watching = true;
    // "Thank you for your interest" may already be on the page before Submit; only new confirmation text counts.
    const count = () => (document.body.innerText.slice(0, 20000).match(CONFIRMED_ALL) || []).length;
    const before = count(), href = location.href, target = job;
    let tries = 0;
    const poll = setInterval(() => {
      if (count() > before || (location.href !== href && /thank|confirm|success/i.test(location.pathname))) {
        clearInterval(poll);
        send({ type: "status", key: target.key, status: "applied", only_from: EARLY });
        panel("Application confirmed by the site. Marked <b>applied</b>.");
      } else if (++tries > 30) { clearInterval(poll); watching = false; }
    }, 1000);
  }, true);

  chrome.runtime.onMessage.addListener((msg, _s, reply) => {
    if (msg?.type === "fill") { lastReport = null; fill().then(() => reply(lastReport)); return true; }
    if (msg?.type === "report") { reply({ job, report: lastReport }); return false; }
  });

  // Auto-fill only pages that match a job in your tracker; anything else waits for Alt+Shift+F.
  // Multi-step forms (Workday) get re-filled as each step loads.
  chrome.storage.local.get({ autofill: true }, async ({ autofill }) => {
    if (!autofill) return;
    if (!(await matchJob())) return;
    let timer = null;
    const tryFill = () => {
      clearTimeout(timer);
      timer = setTimeout(async () => { if (looksLikeForm() && (await matchJob())) fill(); }, 1200);
    };
    tryFill();
    new MutationObserver((muts) => {
      if (muts.some((m) => [...m.addedNodes].some((n) => n.nodeType === 1 && n.id !== "s27-panel" && n.querySelector?.("input, select, textarea")))) tryFill();
    }).observe(document.body, { childList: true, subtree: true });
  });
})();
