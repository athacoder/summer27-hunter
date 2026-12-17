// Form filler. Pure DOM code so the same file runs in the extension and in Node tests (jsdom).
// It never clicks submit and never ticks consent boxes: those stay with the user.
(function (root) {
  "use strict";

  const norm = (s) => String(s || "")
    .replace(/([a-z])([A-Z])/g, "$1 $2")      // legalNameSection_firstName -> legal Name Section_first Name
    .replace(/[_\-\[\]:*]+/g, " ")
    .replace(/\s+/g, " ").trim().toLowerCase();

  function textOf(el) { return el ? (el.innerText || el.textContent || "") : ""; }

  // Everything that might describe a field, as one normalized string.
  function describe(el) {
    const doc = el.ownerDocument;
    const bits = [el.getAttribute("aria-label"), el.getAttribute("placeholder"), el.name, el.id,
      el.getAttribute("data-automation-id"), el.getAttribute("autocomplete")];
    if (el.id) {
      try { doc.querySelectorAll(`label[for="${CSS.escape(el.id)}"]`).forEach((l) => bits.push(textOf(l))); }
      catch { doc.querySelectorAll("label").forEach((l) => { if (l.htmlFor === el.id) bits.push(textOf(l)); }); }
    }
    const lb = el.getAttribute("aria-labelledby");
    if (lb) lb.split(/\s+/).forEach((id) => bits.push(textOf(doc.getElementById(id))));
    const wrap = el.closest("label");
    if (wrap) bits.push(textOf(wrap));
    bits.push(questionText(el));
    return norm(bits.filter(Boolean).join(" | "));
  }

  // The visible question for a field: nearest container with a label/legend, without the field's own option text.
  function questionText(el) {
    if (el.type !== "radio" && el.labels && el.labels.length) return textOf(el.labels[0]);
    const fs = el.closest("fieldset");
    if (fs) { const lg = fs.querySelector("legend"); if (lg) return textOf(lg); }
    let node = el.parentElement;
    for (let depth = 0; node && depth < 5; depth++, node = node.parentElement) {
      // Once the container holds another field, any label in it may belong to that field instead.
      const others = [...node.querySelectorAll("input, select, textarea")]
        .filter((f) => f !== el && !(el.type === "radio" && f.type === "radio" && f.name === el.name) && f.type !== "hidden");
      const lab = node.querySelector(":scope > label, :scope > legend, :scope > .label, :scope > [class*='label' i], :scope > [class*='question' i]");
      if (lab && !lab.contains(el) && !(lab.htmlFor && lab.htmlFor !== el.id)) return textOf(lab);
      if (others.length) break;
    }
    return "";
  }

  const EXCLUDE_NAME = /(company|school|university|employer|reference|referr|preferred|middle|emergency|manager|recruiter|nick|user ?name|file|resume|cover|signature|sign|attest|certif)/;
  const SIGNATURE = /signature|e ?sign|attest|certif/;
  const SELF_ID = '[data-automation-id*="selfIdentif" i], [data-automation-id*="disability" i]';

  // Ordered: first match wins, so specific rules go before general ones.
  function rules(p, ctx) {
    const loc = [p.current_city, p.state, p.country].filter(Boolean).join(", ");
    return [
      [/confirm.*e ?mail|e ?mail.*(confirm|again|re ?enter)/, p.email],
      [/e ?mail/, p.email],
      [/linked ?in/, p.linkedin],
      [/git ?hub/, p.github],
      [/first name|given name|fname|forename/, p.first_name, SIGNATURE],
      [/last name|surname|family name|lname/, p.last_name, SIGNATURE],
      [/(^|\| )(full )?name( \||$)|your name|candidate name|legal name|systemfield name/, p.full_name, EXCLUDE_NAME],
      [/country (phone )?code|phone code|dialing code/, p.phone_country_code],
      [/phone|mobile|contact number|\bcell\b/, ctx.hasCodeField ? p.phone_national : p.phone, /extension|type/],
      [/portfolio|personal (web)?site|website|blog|other (url|link|website)/, p.website],
      [/(current|present) (company|employer|organi[sz]ation)|(^|\| )org( \||$)/, p.current_company],
      [/high school/, null],
      [/school|university|college|institution|alma mater/, p.school, /degree|major|graduat|gpa/],
      [/major|discipline|field of study|speciali[sz]ation|branch|concentration/, p.major],
      [/degree|qualification|education level/, p.degree, /year|date|gpa|graduat/],
      [/(^|\W)(c|s)?gpa|grade point|cpi|percentage|cumulative/, `${p.gpa}`, /10th|12th|class (x|xii|10|12)\b|ssc|hsc|secondary|high school|matric/],
      [/graduat\w* (year|date)|expected graduation|year of (graduation|passing)|passing (out )?year|batch|class of/, ctx.gradValue],
      [/(^|\| )(current )?(city|location)( \||$)|where are you (based|located)|current location|city of residence|address section city/, loc, /relocat|prefer/],
      [/(^|\W)country(?! code)/, p.country, /citizen/],
      [/citizenship|nationality/, p.citizenship],
      [/(^|\| )state( \||$)|state ?\/ ?province|(^|\| )province|address section region/, p.state],
      [/how did you (hear|find|learn)|referral source|where did you (hear|find)/, p.how_heard],
      [/gender|sex( \||$)/, p.gender],
      [/race|ethnic/, p.race],
      [/veteran/, p.veteran],
      [/disabilit/, p.disability],
      [/pronoun/, p.pronouns],
      [/start date|available from|earliest|when can you (start|join)/, ctx.startValue],
      [/notice period/, p.notice_period],
      [/(current|present|last) (ctc|salary|compensation|stipend)/, p.current_ctc],
      [/stipend|salary|compensation|ctc/, p.expected_stipend],
    ];
  }

  // Returns undefined when no answer matches, null when one matches but we must not guess.
  function answerFor(desc, p, ctx) {
    for (const a of p.answers || []) {
      if (!new RegExp(a.match, "i").test(desc)) continue;
      if (a.answer !== undefined) return a.answer;
      if (ctx.region === "india") return a.answer_india;
      if (ctx.region === "abroad") return a.answer_abroad;
      return null; // region unknown: sponsorship answer differs by country, so leave it to the user
    }
    return undefined;
  }

  const QUESTION = /\?|^(are|do|did|will|would|have|has|is|can|could)\b/;

  // For a choice (select, radio, combobox) the answer library goes first: "Are you pursuing a degree…" wants Yes,
  // not the degree. A typed field wants the profile value ("Graduation Year" -> 2028), unless it is a Yes/No question.
  function valueFor(desc, p, ctx) {
    const a = answerFor(desc, p, ctx);
    if (a !== undefined && (ctx.choice || (/^(yes|no)$/i.test(a || "") && QUESTION.test(desc)))) return a;
    for (const [re, val, not] of rules(p, ctx)) {
      if (re.test(desc) && !(not && not.test(desc))) return val ?? null;
    }
    return a ?? null;
  }

  // React/Vue keep their own copy of input values; going through the native setter makes them notice.
  function setNative(el, value) {
    const proto = el.tagName === "TEXTAREA" ? root.HTMLTextAreaElement.prototype
      : el.tagName === "SELECT" ? root.HTMLSelectElement.prototype : root.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
    setter.call(el, value);
    for (const t of ["input", "change", "blur"]) el.dispatchEvent(new root.Event(t, { bubbles: true }));
  }

  const simplify = (s) => norm(s).replace(/[^a-z0-9+ ]/g, " ").replace(/\s+/g, " ").trim();

  function bestOption(options, want) {
    const w = simplify(want);
    if (!w) return null;
    const isYN = (t) => /^(yes|no)\b/.test(t);
    const real = options.map((o) => simplify(o.text)).filter((t) => t && !/^(select|choose|please)/.test(t));
    if (real.length && real.every(isYN) && !/^(yes|no)$/.test(w)) return null; // a school name is never a Yes/No answer
    // simplify() leaves only [a-z0-9+ ], so whole-word containment is a plain padded substring test.
    const wordIn = (a, b) => a.length >= 4 && ` ${b} `.includes(` ${a} `);
    const scored = options.map((o) => {
      const t = simplify(o.text);
      let s = 0;
      if (!t || /^(select|choose|please)/.test(t)) s = -1;
      else if (t === w) s = 100;
      else if (/^(yes|no)$/.test(w)) s = new RegExp(`^${w}\\b`).test(t) ? 90 : 0;
      else if (wordIn(t, w) || wordIn(w, t)) s = 60 + Math.min(t.length, w.length) / Math.max(t.length, w.length) * 30;
      else {
        const ww = new Set(w.split(" ").filter((x) => x.length > 2));
        const hit = t.split(" ").filter((x) => ww.has(x)).length;
        s = hit ? 20 + hit * 10 : 0;
      }
      // "Decline to self-identify" family
      if (/decline|not (wish|want)|prefer not/.test(w) && /decline|not (wish|want)|prefer not|don.?t wish/.test(t)) s = Math.max(s, 95);
      return [s, o];
    }).sort((a, b) => b[0] - a[0]);
    return scored[0] && scored[0][0] >= 30 ? scored[0][1] : null;
  }

  function visible(el) {
    if (el.type === "hidden" || el.disabled || el.readOnly) return false;
    // Dropzones hide the real file input, so judge it by the box around it.
    if (el.type === "file") {
      for (let n = el.parentElement, i = 0; n && i < 3; n = n.parentElement, i++) if (visible(n)) return true;
      return false;
    }
    // Pages can plant invisible fields to harvest autofill; only fill what a person can see.
    if (el.closest('[aria-hidden="true"]')) return false;
    const st = root.getComputedStyle ? root.getComputedStyle(el) : null;
    if (st && (st.display === "none" || st.visibility === "hidden")) return false;
    // Styled radios and checkboxes hide the real input (opacity 0, 1px) behind their label; that's not a trap.
    const toggle = el.type === "radio" || el.type === "checkbox";
    if (!toggle && st && parseFloat(st.opacity) === 0) return false;
    if (/jsdom/.test(root.navigator?.userAgent || "")) return true; // jsdom has no layout
    if (toggle) return true;
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1 && r.right > 0 && r.bottom > 0; // 1px "sr-only" boxes are not for people
  }

  function isRequired(el) {
    return el.required || el.getAttribute("aria-required") === "true" || /\*/.test(questionText(el) + (el.labels?.[0] ? textOf(el.labels[0]) : ""));
  }

  function mark(el, kind) {
    el.dataset.s27 = kind;
    el.style.outline = kind === "filled" ? "2px solid #51cf66" : "2px solid #ff922b";
    el.style.outlineOffset = "1px";
  }

  async function attachResume(input, fetchResume, variant) {
    const blob = await fetchResume(variant);
    if (!blob) return false;
    const file = new root.File([blob.data], blob.name, { type: "application/pdf" });
    const dt = new root.DataTransfer();
    dt.items.add(file);
    input.files = dt.files;
    input.dispatchEvent(new root.Event("input", { bubbles: true }));
    input.dispatchEvent(new root.Event("change", { bubbles: true }));
    return true;
  }

  async function fillForm(doc, p, ctx, deps = {}) {
    const report = { filled: [], attached: null, left: [], skipped: [] };
    const gradValue = (el) => {
      if (el.type === "month") return `${p.grad_year}-05`;
      if (el.type === "date") return `${p.grad_year}-05-31`;
      return /year/.test(describe(el)) && !/date|month/.test(describe(el)) ? p.grad_year : `${p.grad_month} ${p.grad_year}`;
    };
    const startValue = (el) => (el.type === "date" ? "2027-05-15" : el.type === "month" ? "2027-05" : "May 2027");
    const fields = [...doc.querySelectorAll("input, textarea, select")].filter(visible);
    const hasCodeField = fields.some((f) => /country (phone )?code|phone code|dialing code/.test(describe(f)));
    const radioGroups = new Map();

    for (const el of fields) {
      if (el.dataset.s27 === "filled") continue;
      const type = (el.type || "").toLowerCase();
      if (type === "radio") { const k = el.name || questionText(el); if (!radioGroups.has(k)) radioGroups.set(k, []); radioGroups.get(k).push(el); continue; }
      if (["checkbox", "submit", "button", "reset", "image", "search", "password"].includes(type)) continue;
      // Workday's voluntary self-ID page asks for a name and date as a signature: the user's own act.
      if (el.tagName !== "SELECT" && el.closest(SELF_ID)) continue;
      const desc = describe(el);

      if (type === "file") {
        if (/cover|transcript|portfolio|other|additional|photo|certificate/.test(desc) && !/resume|cv/.test(desc)) continue;
        if (report.attached || el.files?.length) continue;
        const looksResume = /resume|cv|r[eé]sum[eé]/.test(desc) || doc.querySelectorAll("input[type=file]").length === 1;
        if (looksResume && deps.fetchResume && await attachResume(el, deps.fetchResume, ctx.resume)) {
          report.attached = ctx.resume; mark(el.closest("div") || el, "filled");
        }
        continue;
      }

      // A long free-text question ("Tell us about a project on GitHub…") must not be mistaken for a GitHub URL field.
      const label = norm(questionText(el) || el.getAttribute("aria-label") || el.placeholder || el.name);
      if (el.tagName === "TEXTAREA" && label.length > 40) {
        if (isRequired(el) && !el.value) { report.left.push(label.slice(0, 80)); mark(el, "left"); }
        continue;
      }
      const choice = el.tagName === "SELECT" || el.getAttribute("role") === "combobox" || el.getAttribute("aria-autocomplete") === "list";
      let want = valueFor(desc, p, { ...ctx, choice, hasCodeField, gradValue: gradValue(el), startValue: startValue(el) });
      if (want === null || want === undefined || want === "") {
        if (isRequired(el) && !el.value) { report.left.push(desc.slice(0, 80)); mark(el, "left"); }
        continue;
      }
      if (el.tagName === "SELECT") {
        if (el.selectedIndex > 0 && el.value) continue;
        const opt = bestOption([...el.options], want);
        if (opt) { setNative(el, opt.value); report.filled.push(desc.slice(0, 50)); mark(el, "filled"); }
        else if (isRequired(el)) { report.left.push(desc.slice(0, 80)); mark(el, "left"); }
        continue;
      }
      if (el.value && el.value.trim()) continue; // never overwrite what's already there
      if (el.getAttribute("role") === "combobox" || el.getAttribute("aria-autocomplete") === "list") {
        if (await pickCombo(doc, el, want)) { report.filled.push(desc.slice(0, 50)); mark(el, "filled"); }
        else { report.left.push(desc.slice(0, 80)); mark(el, "left"); }
        continue;
      }
      setNative(el, want);
      // Typed inputs (month, date, number) silently drop a value in the wrong format.
      if (!el.value) { report.left.push(desc.slice(0, 80)); mark(el, "left"); continue; }
      report.filled.push(desc.slice(0, 50));
      mark(el, "filled");
    }

    for (const [, radios] of radioGroups) {
      if (radios.some((r) => r.checked)) continue;
      const q = norm(questionText(radios[0]) || radios[0].name);
      const want = valueFor(q, p, { ...ctx, choice: true, gradValue: `${p.grad_month} ${p.grad_year}`, startValue: "May 2027" });
      const opts = radios.map((r) => ({ text: textOf(r.closest("label")) || (r.labels?.[0] && textOf(r.labels[0])) || r.value, el: r }));
      const pick = want ? bestOption(opts, want) : null;
      if (pick) { pick.el.click(); if (!pick.el.checked) pick.el.checked = true; pick.el.dispatchEvent(new root.Event("change", { bubbles: true })); report.filled.push(q.slice(0, 50)); }
      else if (radios.some(isRequired)) report.left.push(q.slice(0, 80));
    }
    return report;
  }

  // Custom dropdowns (react-select on Greenhouse, Ashby, Workday): type, wait for options, click the best.
  async function pickCombo(doc, el, want) {
    el.focus();
    setNative(el, String(want).slice(0, 40));
    el.dispatchEvent(new root.KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    for (let i = 0; i < 10; i++) {
      await new Promise((r) => setTimeout(r, 150));
      const opts = [...doc.querySelectorAll('[role="option"]')].map((o) => ({ text: textOf(o), el: o }));
      if (opts.length) {
        const best = bestOption(opts, want);
        if (best) { best.el.click(); return true; }
        return false;
      }
    }
    return false;
  }

  // Long free-text questions the user should answer (or draft with the local model).
  function openQuestions(doc) {
    return [...doc.querySelectorAll("textarea")].filter((t) => visible(t) && !t.value.trim())
      .map((t) => ({ el: t, question: (questionText(t) || t.getAttribute("aria-label") || t.placeholder || "").trim() }))
      .filter((q) => q.question.length > 8);
  }

  const api = { fillForm, describe, valueFor, bestOption, openQuestions, norm };
  root.S27Filler = api;
  if (typeof module !== "undefined") module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
