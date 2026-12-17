// Runs the real extension filler against small copies of each ATS's form markup.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");

const FILLER = fs.readFileSync(path.join(__dirname, "..", "extension", "filler.js"), "utf8");
const PROFILE = JSON.parse(fs.readFileSync(path.join(__dirname, "..", process.env.HUNTER_PROFILE || "profile.json"), "utf8"));

function load(html) {
  const dom = new JSDOM(`<!doctype html><body>${html}</body>`, { runScripts: "outside-only" });
  dom.window.eval(FILLER);
  return dom.window;
}
const val = (w, sel) => w.document.querySelector(sel).value;

test("Greenhouse-style form: labels with for=", async () => {
  const w = load(`
    <label for="first_name">First Name *</label><input id="first_name" required>
    <label for="last_name">Last Name *</label><input id="last_name" required>
    <label for="email">Email *</label><input id="email" type="email" required>
    <label for="phone">Phone</label><input id="phone">
    <label for="q1">LinkedIn Profile</label><input id="q1">
    <label for="q2">Website</label><input id="q2">
    <label for="q3">Are you legally authorized to work in India? *</label>
      <select id="q3" required><option value="">Select...</option><option value="1">Yes</option><option value="0">No</option></select>
    <label for="q4">Will you now or in the future require visa sponsorship? *</label>
      <select id="q4" required><option value="">Select...</option><option value="1">Yes</option><option value="0">No</option></select>
    <label for="g">Gender</label><select id="g"><option value="">Select</option><option value="m">Male</option><option value="f">Female</option><option value="d">Decline To Self Identify</option></select>
    <label for="why">Why do you want to join us? Tell us about something you built. *</label><textarea id="why" required></textarea>`);
  const rep = await w.S27Filler.fillForm(w.document, PROFILE, { region: "india", resume: "ai_ml" });
  assert.equal(val(w, "#first_name"), PROFILE.first_name);
  assert.equal(val(w, "#last_name"), PROFILE.last_name);
  assert.equal(val(w, "#email"), PROFILE.email);
  assert.equal(val(w, "#phone"), PROFILE.phone);
  assert.equal(val(w, "#q1"), PROFILE.linkedin);
  assert.equal(val(w, "#q2"), PROFILE.website);
  assert.equal(val(w, "#q3"), "1", "authorized in India -> Yes");
  assert.equal(val(w, "#q4"), "0", "sponsorship for an India job -> No");
  assert.equal(val(w, "#g"), "d", "EEO -> decline");
  assert.equal(val(w, "#why"), "", "long free-text question is left for the user");
  assert.ok(rep.left.some((l) => l.includes("why do you want")), "and reported as needing the user");
});

test("Lever-style form: name attributes, org means current company", async () => {
  const w = load(`
    <div class="application-question"><div class="application-label">Full name ✱</div><input name="name" required></div>
    <div class="application-question"><div class="application-label">Email ✱</div><input name="email" type="email" required></div>
    <div class="application-question"><div class="application-label">Phone</div><input name="phone"></div>
    <div class="application-question"><div class="application-label">Current company</div><input name="org"></div>
    <div class="application-question"><div class="application-label">LinkedIn URL</div><input name="urls[LinkedIn]"></div>
    <div class="application-question"><div class="application-label">GitHub URL</div><input name="urls[GitHub]"></div>
    <div class="application-question"><div class="application-label">Portfolio URL</div><input name="urls[Portfolio]"></div>`);
  await w.S27Filler.fillForm(w.document, PROFILE, { region: "india", resume: "swe" });
  assert.equal(val(w, '[name="name"]'), PROFILE.full_name);
  assert.equal(val(w, '[name="org"]'), PROFILE.current_company);
  assert.equal(val(w, '[name="urls[LinkedIn]"]'), PROFILE.linkedin);
  assert.equal(val(w, '[name="urls[GitHub]"]'), PROFILE.github);
  assert.equal(val(w, '[name="urls[Portfolio]"]'), PROFILE.website);
});

test("Ashby-style form: system field names and label divs", async () => {
  const w = load(`
    <div><label for="_systemfield_name">Name</label><input id="_systemfield_name" required></div>
    <div><label for="_systemfield_email">Email</label><input id="_systemfield_email" type="email" required></div>
    <div><label for="a1">Expected graduation date</label><input id="a1"></div>
    <div><label for="a2">University</label><input id="a2"></div>
    <div><label for="a3">Current GPA</label><input id="a3"></div>
    <div><label for="a4">Where are you located?</label><input id="a4"></div>`);
  await w.S27Filler.fillForm(w.document, PROFILE, { region: "remote", resume: "ai_ml" });
  assert.equal(val(w, "#_systemfield_name"), PROFILE.full_name);
  assert.equal(val(w, "#a1"), "May 2028");
  assert.equal(val(w, "#a2"), PROFILE.school);
  assert.equal(val(w, "#a3"), "8.4");
  assert.equal(val(w, "#a4"), "Bengaluru, Karnataka, India");
});

test("Workday-style form: data-automation-id camelCase", async () => {
  const w = load(`
    <input data-automation-id="legalNameSection_firstName" aria-required="true">
    <input data-automation-id="legalNameSection_lastName" aria-required="true">
    <input data-automation-id="addressSection_city">
    <input data-automation-id="email">
    <input data-automation-id="phone-number">`);
  await w.S27Filler.fillForm(w.document, PROFILE, { region: "india", resume: "swe" });
  assert.equal(val(w, '[data-automation-id="legalNameSection_firstName"]'), PROFILE.first_name);
  assert.equal(val(w, '[data-automation-id="legalNameSection_lastName"]'), PROFILE.last_name);
  assert.equal(val(w, '[data-automation-id="addressSection_city"]'), "Bengaluru, Karnataka, India");
  assert.equal(val(w, '[data-automation-id="phone-number"]'), PROFILE.phone);
});

test("Traps: fields that look like ours but are not", async () => {
  const w = load(`
    <label for="t1">Company name of your reference</label><input id="t1">
    <label for="t2">Please state your motivation</label><input id="t2">
    <label for="t3">Tell us about a project you put on GitHub and what you learned from it</label><textarea id="t3"></textarea>
    <label for="t4">High school name</label><input id="t4">
    <label for="t5">Email</label><input id="t5" value="already@typed.com">
    <label for="t6">Will you require sponsorship?</label><select id="t6"><option value="">-</option><option value="y">Yes</option><option value="n">No</option></select>`);
  await w.S27Filler.fillForm(w.document, PROFILE, { region: null, resume: "general" });
  assert.equal(val(w, "#t1"), "", "reference company is not our name");
  assert.equal(val(w, "#t2"), "", "'state your…' is not the state field");
  assert.equal(val(w, "#t3"), "", "GitHub question is not the GitHub URL");
  assert.equal(val(w, "#t4"), "", "high school is not the university");
  assert.equal(val(w, "#t5"), "already@typed.com", "never overwrite typed values");
  assert.equal(val(w, "#t6"), "", "sponsorship left blank when the job's country is unknown");
});

test("Sponsorship answer flips for jobs abroad", async () => {
  const w = load(`<label for="s">Do you require visa sponsorship?</label><select id="s"><option value="">-</option><option value="y">Yes</option><option value="n">No</option></select>`);
  await w.S27Filler.fillForm(w.document, PROFILE, { region: "abroad", resume: "general" });
  assert.equal(val(w, "#s"), "y");
});

test("Radio groups pick by label text", async () => {
  const w = load(`
    <fieldset><legend>Are you authorized to work in India?</legend>
      <label><input type="radio" name="auth" value="a"> Yes</label><label><input type="radio" name="auth" value="b"> No</label></fieldset>
    <fieldset><legend>Are you willing to relocate?</legend>
      <label><input type="radio" name="rel" value="a"> Yes</label><label><input type="radio" name="rel" value="b"> No</label></fieldset>`);
  await w.S27Filler.fillForm(w.document, PROFILE, { region: "india", resume: "general" });
  assert.equal(w.document.querySelector('[name="auth"]:checked').value, "a");
  assert.equal(w.document.querySelector('[name="rel"]:checked').value, "a");
});

test("Graduation year select picks 2028", async () => {
  const w = load(`<label for="gy">Graduation year</label><select id="gy"><option>Select</option><option>2026</option><option>2027</option><option>2028</option><option>2029</option></select>`);
  await w.S27Filler.fillForm(w.document, PROFILE, { region: "india", resume: "general" });
  assert.equal(val(w, "#gy"), "2028");
});

test("Live Lever form captured from Hevo Data (2026-12-03)", async () => {
  const w = load(fs.readFileSync(path.join(__dirname, "fixtures", "lever_hevo.html"), "utf8"));
  const rep = await w.S27Filler.fillForm(w.document, PROFILE, { region: "india", resume: "swe" });
  assert.equal(val(w, '[name="name"]'), PROFILE.full_name);
  assert.equal(val(w, '[name="email"]'), PROFILE.email);
  assert.equal(val(w, '[name="phone"]'), PROFILE.phone);
  assert.equal(val(w, '[name="location"]'), "Bengaluru, Karnataka, India");
  assert.equal(val(w, '[name="org"]'), PROFILE.current_company);
  assert.equal(val(w, '[name="urls[LinkedIn]"]'), PROFILE.linkedin);
  assert.equal(val(w, '[name="cards[d1c87fc5][field0]"]'), PROFILE.current_ctc, "current CTC is the student answer");
  assert.equal(val(w, '[name="cards[d1c87fc5][field1]"]'), PROFILE.expected_stipend);
  assert.equal(val(w, '[name="cards[d1c87fc5][field2]"]'), PROFILE.notice_period);
  assert.equal(val(w, '[name="cards[d1c87fc5][field3]"]'), "", "work-from-office question is the user's call");
  assert.equal(rep.left.length, 1);
  assert.equal(w.document.querySelector("#btn-submit").dataset.s27, undefined, "submit button untouched");
});

// ---- Regressions from the independent review (2026-12-03) ----
const YN = (id, q) => `<label for="${id}">${q}</label><select id="${id}"><option value="">Select</option><option value="y">Yes</option><option value="n">No</option></select>`;

test("Yes/No questions about degree or university get Yes, not a substring hit on 'techNOlogy'", async () => {
  const w = load(YN("a", "Are you currently pursuing a degree in Computer Science or a related field?") +
                 YN("b", "Are you currently enrolled at a university?") +
                 YN("c", "Which university do you attend?"));
  await w.S27Filler.fillForm(w.document, PROFILE, { region: "india", resume: "general" });
  assert.equal(val(w, "#a"), "y");
  assert.equal(val(w, "#b"), "y");
  assert.equal(val(w, "#c"), "", "a Yes/No list never receives a school name");
});

test("School marks, phone code, 'excellent', and signatures are not mistaken", async () => {
  const w = load(`
    <label for="p10">Class 10 percentage</label><input id="p10">
    <label for="p12">12th Percentage</label><input id="p12">
    <label for="cg">CGPA</label><input id="cg">
    <input data-automation-id="countryPhoneCode">
    <input data-automation-id="phone-number">
    <label for="ex">Excellent communication? Describe briefly</label><input id="ex">
    <label for="sig">Electronic signature (type your full legal name)</label><input id="sig">`);
  await w.S27Filler.fillForm(w.document, PROFILE, { region: "india", resume: "general" });
  assert.equal(val(w, "#p10"), "");
  assert.equal(val(w, "#p12"), "");
  assert.equal(val(w, "#cg"), "8.4");
  assert.equal(val(w, '[data-automation-id="countryPhoneCode"]'), "+91");
  assert.equal(val(w, '[data-automation-id="phone-number"]'), PROFILE.phone_national, "national number when a code field exists");
  assert.equal(val(w, "#ex"), "");
  assert.equal(val(w, "#sig"), "", "signatures are the user's own act");
});

test("Hidden or transparent inputs are never filled", async () => {
  const w = load(`<label for="h1">Email</label><input id="h1" style="opacity:0">
                  <div aria-hidden="true"><label for="h2">Phone</label><input id="h2"></div>`);
  await w.S27Filler.fillForm(w.document, PROFILE, { region: "india", resume: "general" });
  assert.equal(val(w, "#h1"), "");
  assert.equal(val(w, "#h2"), "");
});

// ---- Second review pass ----
test("Typed fields keep typed values; answers only drive choices", async () => {
  const w = load(`
    <label for="gy">Graduation Year</label><input id="gy">
    <label for="gm">Expected graduation date</label><input id="gm" type="month">
    <label for="sd">Start date</label><input id="sd" type="date">
    <label for="dg">Degree currently pursuing</label><input id="dg">
    <label for="cs">Current salary</label><input id="cs">
    <label for="rc">Preferred relocation city</label><input id="rc">`);
  await w.S27Filler.fillForm(w.document, PROFILE, { region: "india", resume: "general" });
  assert.equal(val(w, "#gy"), "2028");
  assert.equal(val(w, "#gm"), "2028-05");
  assert.equal(val(w, "#sd"), "2027-05-15");
  assert.equal(val(w, "#dg"), PROFILE.degree);
  assert.equal(val(w, "#cs"), PROFILE.current_ctc);
  assert.notEqual(val(w, "#rc"), "Yes");
});

test("Required radios styled through their label are filled or reported", async () => {
  const w = load(`<fieldset><legend>Will you require visa sponsorship? *</legend>
    <label><input type="radio" name="v" value="y" style="opacity:0" required> Yes</label>
    <label><input type="radio" name="v" value="n" style="opacity:0" required> No</label></fieldset>`);
  const rep = await w.S27Filler.fillForm(w.document, PROFILE, { region: null, resume: "general" });
  assert.equal(w.document.querySelector('[name="v"]:checked'), null, "unknown region: not guessed");
  assert.equal(rep.left.length, 1, "but reported as needing the user");
  const w2 = load(w.document.body.innerHTML);
  await w2.S27Filler.fillForm(w2.document, PROFILE, { region: "india", resume: "general" });
  assert.equal(w2.document.querySelector('[name="v"]:checked').value, "n");
});

test("Workday self-identification name is not filled", async () => {
  const w = load(`<div data-automation-id="selfIdentifiedDisabilityData"><label for="n">Name</label><input id="n" data-automation-id="name"></div>`);
  await w.S27Filler.fillForm(w.document, PROFILE, { region: "india", resume: "general" });
  assert.equal(val(w, "#n"), "");
});
