// content.js against a stubbed chrome API: when it records "applied", and which job it records it for.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");

const SRC = (f) => fs.readFileSync(path.join(__dirname, "..", "extension", f), "utf8");

function load(html, jobsByUrl) {
  const dom = new JSDOM(`<!doctype html><body>${html}</body>`, { runScripts: "outside-only", url: "https://jobs.example.com/a" });
  const w = dom.window;
  Object.defineProperty(w.HTMLElement.prototype, "innerText", { get() { return this.textContent; } }); // jsdom lacks it
  const sent = [], ticks = [];
  w.setInterval = (fn) => { ticks.push(fn); return ticks.length; };
  w.clearInterval = () => {};
  w.chrome = {
    runtime: {
      sendMessage: (msg, cb) => {
        sent.push(msg);
        const job = jobsByUrl[msg.url];
        setTimeout(() => cb(msg.type === "match" ? { ok: true, data: { job: job || null } } : { ok: true, data: {} }), 0);
      },
      onMessage: { addListener() {} },
    },
    storage: { local: { get: (_d, cb) => cb({ autofill: true }) } },
  };
  w.eval(SRC("filler.js"));
  w.eval(SRC("content.js"));
  const settle = () => new Promise((r) => setTimeout(r, 20));
  const tick = (n) => { for (let i = 0; i < n; i++) ticks.forEach((f) => f()); };
  const applied = () => sent.filter((m) => m.type === "status" && m.status === "applied");
  return { w, sent, settle, tick, applied };
}

const JOB_A = { key: "k:a", company: "A", title: "Data Intern", status: "new", region: "india", resume: "general" };
const JOB_B = { key: "k:b", company: "B", title: "ML Intern", status: "new", region: "india", resume: "ai_ml" };

test("Confirmation text already on the page before Submit does not count", async () => {
  const t = load(`<p>Thank you for your interest in A.</p><button id="s">Submit application</button>`, { "https://jobs.example.com/a": JOB_A });
  await t.settle();
  t.w.document.getElementById("s").click();
  t.tick(5);
  assert.equal(t.applied().length, 0);
  t.w.document.body.insertAdjacentHTML("beforeend", "<p>Thank you for applying!</p>");
  t.tick(1);
  assert.equal(t.applied().length, 1);
  assert.equal(t.applied()[0].key, "k:a");
});

test("After in-page navigation the new posting is matched, not the old one", async () => {
  const t = load(`<button id="s">Submit</button>`, { "https://jobs.example.com/a": JOB_A, "https://jobs.example.com/b": JOB_B });
  await t.settle();
  t.w.history.pushState({}, "", "/b");
  t.w.document.body.insertAdjacentHTML("beforeend", `<label for="e">Email</label><input id="e" type="email">`);
  await new Promise((r) => setTimeout(r, 1300)); // content.js waits 1.2 s for multi-step forms to settle
  assert.ok(t.sent.some((m) => m.type === "match" && m.url.endsWith("/b")));
  t.w.document.getElementById("s").click();
  t.w.document.body.insertAdjacentHTML("beforeend", "<p>Application submitted</p>");
  t.tick(1);
  assert.equal(t.applied()[0]?.key, "k:b");
});
