// All calls to the local server go through here: the service worker has host permission for 127.0.0.1,
// so the server needs no CORS and web pages can't read your profile.
const SERVER = "http://127.0.0.1:8777";

async function call(path, opts = {}) {
  const r = await fetch(SERVER + path, { headers: { "Content-Type": "application/json", "X-Hunter": "1" }, ...opts });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r;
}

const handlers = {
  async ping() { return (await call("/api/stats")).json(); },
  async profile() { return (await call("/api/profile")).json(); },
  async match({ url }) { return (await call(`/api/match?url=${encodeURIComponent(url)}`)).json(); },
  async resume({ variant }) {
    const r = await call(`/api/resume/${encodeURIComponent(variant)}`);
    const name = (r.headers.get("content-disposition") || "").match(/filename="?([^";]+)/)?.[1] || "resume.pdf";
    const buf = new Uint8Array(await r.arrayBuffer());
    let bin = ""; for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
    return { name, b64: btoa(bin) };
  },
  async status({ key, status, resume, only_from }) {
    return (await call("/api/status", { method: "POST", body: JSON.stringify({ key, status, resume, only_from }) })).json();
  },
  async draft(body) { return (await call("/api/draft", { method: "POST", body: JSON.stringify(body) })).json(); },
};

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  const h = handlers[msg?.type];
  if (!h) return false;
  h(msg).then((data) => reply({ ok: true, data }), (e) => reply({ ok: false, error: String(e.message || e) }));
  return true; // async reply
});

async function fillTab(tabId) {
  try {
    await chrome.tabs.sendMessage(tabId, { type: "fill" });
  } catch {
    // Not a known ATS host, so no content script yet: inject on demand (activeTab grants this one tab).
    await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, files: ["filler.js", "content.js"] });
    await chrome.tabs.sendMessage(tabId, { type: "fill" });
  }
}

chrome.commands.onCommand.addListener(async (cmd) => {
  if (cmd !== "fill") return;
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tab) fillTab(tab.id);
});

