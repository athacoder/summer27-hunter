const send = (msg) => new Promise((res) => chrome.runtime.sendMessage(msg, (r) => res(r || { ok: false })));
const $ = (s) => document.querySelector(s);
let tab, job;

(async () => {
  [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const ping = await send({ type: "ping" });
  $("#server").innerHTML = ping.ok ? '<span class="ok">Server running</span>' : '<span class="bad">Server off: run start.bat</span>';
  if (ping.ok && tab?.url?.startsWith("http")) {
    const m = await send({ type: "match", url: tab.url });
    job = m.ok ? m.data.job : null;
    $("#job").textContent = job ? `${job.company} · ${job.title} (${job.status})` : "This page is not in your tracker.";
  }
  $("#applied").disabled = !job;
  const { autofill } = await chrome.storage.local.get({ autofill: true });
  $("#auto").checked = autofill;
})();

$("#fill").onclick = async () => {
  try { await chrome.tabs.sendMessage(tab.id, { type: "fill" }); }
  catch {
    await chrome.scripting.executeScript({ target: { tabId: tab.id, allFrames: true }, files: ["filler.js", "content.js"] });
    await chrome.tabs.sendMessage(tab.id, { type: "fill" });
  }
  window.close();
};
$("#applied").onclick = async () => { if (job) { await send({ type: "status", key: job.key, status: "applied", only_from: ["new", "shortlisted", "opened"] }); $("#job").textContent += " → applied"; } };
$("#dash").onclick = () => chrome.tabs.create({ url: "http://127.0.0.1:8777/" });
$("#auto").onchange = (e) => chrome.storage.local.set({ autofill: e.target.checked });
