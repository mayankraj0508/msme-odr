"use strict";
const $ = (id) => document.getElementById(id);
const all = (selector) => Array.from(document.querySelectorAll(selector));
const field = (key) => $("review-" + key);
const nav = all("nav button");
const money = (n) =>
  n == null ? "—" : n.toLocaleString("en-IN", { style: "currency", currency: "INR" });
const t = (en, hi) => (document.documentElement.lang === "hi" ? hi : en);
const state = {
  step: 1,
  invoice: null,
  breakdown: null,
  analysis: null,
  selected: null,
  notice: null,
  raw: false,
};
let online = null,
  busy = false,
  originalFile = null;
function node(tag, text, cls) {
  const el = document.createElement(tag);
  el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function localize() {
  for (const el of all("[data-hi]")) {
    el.dataset.en ??= el.textContent;
    el.textContent = t(el.dataset.en, el.dataset.hi);
  }
}
function show(id, msg) {
  const el = $(id);
  el.hidden = !msg;
  el.textContent = msg || "";
}
function error(msg) {
  show("error", msg);
  $("error").focus();
  $("error").scrollIntoView({ block: "center" });
}
async function api(path, body, timeout = 90000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  const form = body instanceof FormData;
  try {
    const res = await fetch(window.location.origin + path, {
      signal: controller.signal,
      cache: "no-store",
      ...(body
        ? {
            method: "POST",
            headers: form ? {} : { "Content-Type": "application/json" },
            body: form ? body : JSON.stringify(body),
          }
        : {}),
    });
    if (path.endsWith(".pdf") && res.ok) return await res.blob();
    const data = await res.json().catch(() => null);
    if (!res.ok || !data) {
      const detail = data?.detail;
      const msg = Array.isArray(detail)
        ? detail.map((x) => x.loc?.slice(1).join(" ") + " " + x.msg).join(". ")
        : detail;
      throw new Error(
        `HTTP ${res.status} · ${res.status < 500 && typeof msg === "string" ? msg : t("Server unavailable. Retry after it wakes up. Your edits are safe.", "सर्वर उपलब्ध नहीं है। फिर कोशिश करें। आपके बदलाव सुरक्षित हैं।")}`,
      );
    }
    return data;
  } catch (e) {
    if (e.name === "AbortError" || e instanceof TypeError)
      throw new Error(
        t(
          "Connection timed out or failed. Wait for the service and retry. Your edits are safe.",
          "कनेक्शन विफल हुआ। थोड़ी देर बाद फिर कोशिश करें। आपके बदलाव सुरक्षित हैं।",
        ),
      );
    throw e;
  } finally {
    clearTimeout(timer);
  }
}
async function run(action) {
  if (busy) return;
  busy = true;
  $("workspace").inert = true;
  document.querySelector("nav").inert = true;
  show("error");
  show(
    "status",
    t(
      "Working… A sleeping service can take a minute.",
      "प्रक्रिया जारी है। सर्वर शुरू होने में एक मिनट लग सकता है।",
    ),
  );
  document.body.setAttribute("aria-busy", "true");
  try {
    await action();
  } catch (e) {
    error(e.message);
  } finally {
    busy = false;
    $("workspace").inert = false;
    document.querySelector("nav").inert = false;
    document.body.removeAttribute("aria-busy");
    show("status");
  }
}
function healthLabel() {
  $("health").classList.toggle("ok", online === true);
  $("health").textContent =
    online === null ? t("Checking", "जाँच") : online ? t("Online", "ऑनलाइन") : t("Retrying", "पुनः जाँच");
}
async function health() {
  try {
    online = (await api("/health", null, 15000)).status === "ok";
  } catch {
    online = false;
  }
  healthLabel();
  setTimeout(health, online ? 60000 : 8000);
}
function step(n, jump = true) {
  state.step = n;
  nav.forEach((button, i) => {
    $("step" + (i + 1)).hidden = i + 1 !== n;
    button.disabled = i === 1 ? !state.analysis : i === 2 ? !state.notice : false;
    if (i + 1 === n) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
    button.querySelector("b").textContent = i + 1 < n ? "✓" : i + 1;
  });
  $("title").textContent = [
    t("Resolve a delayed payment", "विलंबित भुगतान का समाधान"),
    t("Compare settlement terms", "समझौते की शर्तें देखें"),
    t("Conciliation notice", "सुलह नोटिस"),
  ][n - 1];
  $("intro").textContent = [
    t(
      "Check your invoice, compare settlement terms and draft a conciliation notice.",
      "चालान जाँचें, विकल्पों की तुलना करें और सुलह नोटिस बनाएँ।",
    ),
    t(
      "Choose one proposal. All three retain the undisputed principal.",
      "एक प्रस्ताव चुनें। तीनों में अविवादित मूलधन शामिल है।",
    ),
    t(
      "English discussion draft with a Hindi summary. No legal advice, filing or Council award.",
      "अंग्रेज़ी मसौदा और हिंदी सार। यह कानूनी सलाह, आवेदन या परिषद का निर्णय नहीं है।",
    ),
  ][n - 1];
  if (jump) {
    show("error");
    show("status");
    $("title").focus();
    window.scrollTo(0, 0);
  }
}
nav.forEach(
  (button, i) =>
    (button.onclick = () => {
      if (!busy) step(i + 1);
    }),
);
all(".back").forEach((button) => (button.onclick = () => step(state.step - 1)));
function readiness() {
  const count = all("aside input:checked").length;
  $("count").textContent = count + " / 5";
  document.querySelector("progress").value = count;
  if (!state.invoice) return;
  const names = {
    invoice_number: t("invoice number", "चालान संख्या"),
    invoice_date: t("invoice date", "चालान तिथि"),
    seller: t("supplier", "आपूर्तिकर्ता"),
    buyer: t("buyer", "खरीदार"),
    acceptance_date: t("acceptance date", "स्वीकृति तिथि"),
    udyam_number: t("Udyam", "उद्यम"),
  };
  const missing = Object.keys(names)
    .filter((k) => !field(k).value.trim())
    .map((k) => names[k]);
  if (field("agreement").checked && !field("due_date").value)
    missing.push(t("agreed due date", "देय तिथि"));
  $("missing").textContent = missing.length
    ? t("Check missing fields — ", "अनुपलब्ध विवरण जाँचें — ") + missing.join(", ")
    : "";
}
all("aside input").forEach((el) => (el.onchange = readiness));
function summary() {
  const b = state.breakdown,
    strip = $("invoice-facts");
  strip.hidden = !state.invoice;
  strip.classList.toggle("pending", !b);
  $("audit").hidden = !b;
  if (!b) {
    strip.textContent = t(
      "Review fields and recalculate to update your estimate.",
      "अनुमान के लिए विवरण जाँचें और फिर गणना करें।",
    );
    return;
  }
  strip.replaceChildren();
  const chosen = state.analysis?.settlement_options.find((o) => o.id === state.selected);
  for (const [label, value, extra] of [
    [t("Gross principal", "कुल मूलधन"), money(b.invoice_amount)],
    [
      t("Balance", "शेष"),
      money(b.remaining_balance),
      t("Disputed ", "विवादित ") + money(b.disputed_amount),
    ],
    [t("Days overdue", "विलंब के दिन"), b.days_overdue],
    [t("Est. interest", "अनुमानित ब्याज"), money(b.accrued_interest)],
    [t("Selected total", "चयनित कुल"), money(chosen?.total_payable)],
  ]) {
    const box = node("div", "");
    box.append(
      node("small", label),
      node("strong", value, typeof value === "number" && value ? "tag warn" : ""),
    );
    if (extra) box.append(node("small", extra));
    strip.append(box);
  }
}
function audit() {
  const b = state.breakdown;
  if (!b) return;
  const math = $("math");
  math.replaceChildren(
    node("h3", t("`15 · Payment deadline", "धारा 15 · भुगतान की तिथि") + " · " + b.payment_deadline),
    node("p", b.rule_applied),
    node("h3", t("`16 · Monthly rests", "धारा 16 · मासिक चक्रवृद्धि") + " · " + b.as_of),
    node(
      "p",
      t(
        "Segment interest = (outstanding + rested interest) × 3 × bank rate (%) / 1200 × days / month days. Rounded only at the end. Verify historical RBI rates.",
        "खंड ब्याज = (शेष मूलधन + पिछला चक्रवृद्धि ब्याज) × 3 × बैंक दर (%) / 1200 × दिन / महीने के दिन। ऐतिहासिक दरें जाँचें।",
      ),
    ),
    node(
      "p",
      t("Configured rate ", "निर्धारित दर ") +
        b.configured_bank_rate_percent +
        "% · " +
        t("Initial override ", "नई दर ") +
        (b.bank_rate_override ? b.bank_rate_override + "%" : "—") +
        " · " +
        t("Undisputed principal ", "अविवादित मूलधन ") +
        money(b.principal),
    ),
  );
  for (const p of b.payments) math.append(node("p", `${p.date} · ${p.kind} − ${money(p.amount)}`));
  for (const r of b.rate_periods) math.append(node("p", `${r.effective_from} · ${r.bank_rate_percent}%`));
  if (b.ledger.length) {
    const scroll = node("div", "", "scroll");
    scroll.tabIndex = 0;
    const table = document.createElement("table");
    const head = table.createTHead().insertRow();
    for (const label of t(
      ["From – to", "Days / month", "Principal", "Rested", "Bank rate", "Source", "Interest ₹", "Rest"],
      ["अवधि", "दिन / माह", "मूलधन", "जुड़ा ब्याज", "बैंक दर", "स्रोत", "ब्याज ₹", "चक्र"],
    ))
      head.append(node("th", label));
    const body = table.createTBody();
    for (const row of b.ledger) {
      const line = body.insertRow();
      for (const value of [
        row.start + " – " + row.end,
        row.days + " / " + row.month_days,
        money(row.principal),
        money(row.rested_interest),
        row.bank_rate_percent + "%",
        row.source,
        row.interest.toFixed(6),
        row.monthly_rest ? "✓" : "—",
      ])
        line.insertCell().textContent = value;
    }
    scroll.append(table);
    math.append(scroll);
  }
  math.append(
    node("h3", t("`18 · Conciliation", "धारा 18 · सुलह")),
    node(
      "p",
      t(
        "An eligible party may refer the dispute to the MSEFC for conciliation. Failed conciliation may lead to arbitration. A draft files nothing and is never an award.",
        "पात्र पक्ष सुलह के लिए विवाद परिषद को भेज सकता है। सुलह विफल होने पर मध्यस्थता हो सकती है। मसौदा आवेदन या निर्णय नहीं है।",
      ),
    ),
  );
}
const hints = ["seller_gstin", "buyer_gstin", "udyam_number"];
const keys = [
  "seller",
  "buyer",
  "invoice_number",
  "invoice_date",
  "acceptance_date",
  "due_date",
  "amount",
  "disputed_amount",
  "bank_rate_percent",
  ...hints,
];
function badges() {
  const labels = {
    missing: t("Missing", "अनुपलब्ध"),
    checksum_pass: t("Checksum passes", "चेकसम सही"),
    format_pass: t("Format matches", "प्रारूप सही"),
    invalid_state: t("Check state code", "राज्य कोड जाँचें"),
    invalid_checksum: t("Checksum failed", "चेकसम गलत"),
    invalid_format: t("Check format", "प्रारूप जाँचें"),
  };
  for (const key of hints) {
    const value = field(key).value.trim().toUpperCase();
    const status = value === (state.invoice[key] || "") ? state.checks[key] : null;
    $(key).textContent = labels[status] || t("Recalculate to check", "फिर गणना करें");
    $(key).className = status?.endsWith("_pass") ? "good" : status && status !== "missing" ? "warn" : "";
  }
}
function roleGate() {
  const valid = field("seller").value.trim() && field("buyer").value.trim() && $("confirm").checked;
  $("analyze-btn").disabled = !valid;
}
function discardNotice() {
  state.notice = null;
  nav[2].disabled = true;
  $("notice-body").replaceChildren();
}
function dirty(e) {
  if (["review-seller", "review-buyer", "swap"].includes(e?.target?.id)) $("confirm").checked = false;
  if (e?.target === field("amount")) state.manualAmount = true;
  state.breakdown = state.analysis = state.selected = null;
  nav[1].disabled = true;
  $("notice-btn").disabled = true;
  discardNotice();
  summary();
  roleGate();
  readiness();
  badges();
}
$("review-form").oninput = dirty;
$("review-form").addEventListener(
  "invalid",
  (e) => {
    const group = e.target.closest("details");
    if (group) group.open = true;
  },
  true,
);
$("swap").onclick = () => {
  for (const suffix of ["", "_gstin"]) {
    const a = field("seller" + suffix),
      b = field("buyer" + suffix);
    [a.value, b.value] = [b.value, a.value];
  }
  $("confirm").checked = false;
  dirty();
};
function addRow(payment) {
  const row = node("div", "", "row");
  // Only constant markup is inserted. Invoice and API values always use textContent.
  row.innerHTML =
    (payment
      ? '<label><span data-hi="प्रकार">Type</span><select name="kind"><option value="payment" data-hi="भुगतान">Payment</option><option value="credit" data-hi="क्रेडिट नोट">Credit note</option></select></label>'
      : "") +
    '<label><span data-hi="प्रभावी तिथि">Effective date</span><input type="date" name="' +
    (payment ? "date" : "effective_from") +
    '" required></label>' +
    (payment
      ? '<label><span data-hi="राशि ₹">Amount ₹</span><input type="number" name="amount" required min=".01" step=".01"></label>'
      : '<label><span data-hi="बैंक दर %">Bank rate %</span><input type="number" name="bank_rate_percent" min=".000001" max="100" step=".000001" required></label>') +
    '<button type="button" data-hi="हटाएँ">Remove</button>';
  row.querySelector("button").onclick = () => {
    row.remove();
    dirty();
  };
  $(payment ? "payments" : "rate_periods").append(row);
  localize();
  dirty();
  fileLabel();
  row.querySelector("input").focus();
}
$("add-payment").onclick = () => addRow(true);
$("add-rate").onclick = () => addRow(false);
function rows(id) {
  return all("#" + id + " .row").map((row) =>
    Object.fromEntries(
      Array.from(row.querySelectorAll("input,select"), (el) => [
        el.name,
        el.type === "number" ? el.valueAsNumber : el.value,
      ]),
    ),
  );
}
function edited() {
  const data = { ...state.invoice };
  for (const key of keys) {
    const el = field(key);
    data[key] = el.type === "number" ? (el.value ? el.valueAsNumber : null) : el.value.trim() || null;
    if (hints.includes(key) && data[key]) data[key] = data[key].toUpperCase();
  }
  data.has_written_agreement = field("agreement").checked;
  data.confirmed_roles = $("confirm").checked ? { seller: data.seller, buyer: data.buyer } : null;
  if (state.manualAmount) data.amount_source = "entered amount";
  data.payments = rows("payments");
  data.rate_periods = rows("rate_periods");
  return data;
}
function fileLabel() {
  const file = $("invoice-file").files[0];
  $("filename").textContent =
    file?.name || originalFile || t("Drop your invoice PDF here", "चालान की PDF यहाँ छोड़ें");
  $("upload-btn").hidden = !file;
  $("choose").classList.toggle("primary", !file);
  $("choose").querySelector("span").textContent =
    file || originalFile ? t("Change PDF", "PDF बदलें") : t("Choose PDF", "PDF चुनें");
}
function extractedSource() {
  $("source").textContent =
    `${originalFile} · ${state.invoice.extraction_method.toUpperCase()} · ${state.invoice.amount_source}`;
}
async function read(file) {
  if (!file || !file.name.toLowerCase().endsWith(".pdf") || file.size > 5242880 || !file.size)
    throw new Error(t("Choose a non-empty PDF up to 5 MiB.", "5 MiB तक की PDF चुनें।"));
  const form = new FormData();
  form.append("file", file);
  const result = await api("/upload-case", form);
  if (
    state.invoice &&
    !window.confirm(
      t("Replace your reviewed case with this new extraction?", "क्या मौजूदा विवरण नए चालान से बदलें?"),
    )
  )
    return;
  originalFile = file.name;
  $("upload").classList.add("loaded");
  $("review-form").reset();
  $("notice-format").value = "markdown";
  $("recipient-role").value = "buyer";
  $("review-form").hidden = false;
  all("#review-form details").forEach((el) => (el.open = false));
  $("payments").replaceChildren();
  $("rate_periods").replaceChildren();
  all("aside input").forEach((el) => (el.checked = false));
  state.invoice = result.extracted_data;
  state.invoice.raw_text_preview = "";
  state.manualAmount = false;
  state.checks = result.identifier_checks;
  for (const key of keys) field(key).value = state.invoice[key] ?? "";
  field("agreement").checked = state.invoice.has_written_agreement;
  $("notes").replaceChildren(...state.invoice.extraction_notes.map((note) => node("p", note)));
  dirty();
  state.breakdown = result.interest_breakdown;
  fileLabel();
  extractedSource();
  summary();
  audit();
  $("audit").open = false;
  $("review-form").scrollIntoView({ block: "start" });
}
$("choose").onclick = () => $("invoice-file").click();
$("invoice-file").onchange = fileLabel;
$("drop").ondragover = (e) => {
  e.preventDefault();
  $("drop").classList.add("active");
};
$("drop").ondragleave = () => $("drop").classList.remove("active");
document.ondragover = (e) => e.preventDefault();
document.ondrop = (e) => {
  e.preventDefault();
  $("drop").classList.remove("active");
  if (!busy && state.step === 1 && e.dataTransfer.files.length === 1) {
    $("invoice-file").files = e.dataTransfer.files;
    fileLabel();
  }
};
$("upload").onsubmit = (e) => {
  e.preventDefault();
  run(() => read($("invoice-file").files[0]));
};
$("sample").onclick = () =>
  run(async () => {
    const blob = await api("/sample-invoice.pdf");
    const sample = new File([blob], "sample-invoice.pdf", { type: "application/pdf" });
    $("invoice-file").value = "";
    await read(sample);
  });
async function review() {
  const invoice = edited();
  const b = await api("/review-case", invoice);
  if (state.analysis && JSON.stringify(state.breakdown) !== JSON.stringify(b)) {
    state.analysis = null;
    state.selected = null;
    nav[1].disabled = true;
    discardNotice();
  }
  state.invoice = invoice;
  state.breakdown = b;
  state.checks = b.identifier_checks;
  badges();
  summary();
  audit();
  extractedSource();
}
$("review-btn").onclick = () => {
  if ($("review-form").reportValidity())
    run(async () => {
      await review();
      $("audit").open = true;
      $("audit").scrollIntoView({ block: "center" });
    });
};
function currentCase() {
  return { extracted_data: state.invoice, interest_breakdown: state.breakdown };
}
$("review-form").onsubmit = (e) => {
  e.preventDefault();
  if ($("analyze-btn").disabled) return;
  run(async () => {
    await review();
    if (!state.breakdown.roles_confirmed)
      throw new Error(t("Confirm both parties.", "दोनों पक्षों की पुष्टि करें।"));
    const analysis = await api("/analyze-dispute", {
      ...currentCase(),
      // Optional party notes stay in this tab and never affect financial terms.
      installments: $("installments").valueAsNumber,
    });
    if (JSON.stringify(analysis) !== JSON.stringify(state.analysis)) {
      state.selected = null;
      discardNotice();
    }
    state.analysis = analysis;
    matrix();
    step(2);
  });
};
function matrix() {
  const a = state.analysis;
  if (!a) return;
  const risk = a.risk_level;
  $("risk").className = "tag " + { low: "good", medium: "warn", high: "danger" }[risk];
  $("risk").textContent = t(
    "Delay band · " + risk,
    "विलंब · " + { low: "कम", medium: "मध्यम", high: "अधिक" }[risk],
  );
  all(".roles").forEach(
    (el) =>
      (el.textContent = `✓ ${t("Roles confirmed", "पक्ष पुष्ट")} · ${t("Supplier", "आपूर्तिकर्ता")} — ${a.seller} · ${t("Buyer", "खरीदार")} — ${a.buyer}`),
  );
  $("options").replaceChildren();
  for (const [i, o] of a.settlement_options.entries()) {
    const card = node("button", "", "option-card step-card");
    card.dataset.optionId = o.id;
    const label = t(
      o.title,
      ["शीघ्र भुगतान", "किस्तों में भुगतान", state.breakdown.days_overdue ? "पूरा दावा" : "मूलधन का पूर्वावलोकन"][i],
    );
    const fraction = ["½", "⅔", "100%"][i];
    const timing = t(
      o.schedule,
      [
        "समझौते के 15 दिन में एक भुगतान।",
        o.installment_count + " किस्तें, हर 30 दिन में।",
        state.breakdown.days_overdue
          ? "90 दिन निर्णय के लिए हैं, भुगतान की गारंटी नहीं।"
          : "भुगतान की तिथि अभी बाकी है।",
      ][i],
    );
    card.append(
      node("strong", label),
      node("span", money(o.total_payable), "price"),
      node("span", t("Split score ", "विभाजन स्कोर ") + o.fairness_score + " / 100", "tag"),
      node("span", t("Principal ", "मूलधन ") + money(o.principal_payable)),
      node("span", fraction + t(" interest included · ", " ब्याज शामिल · ") + money(o.interest_payable)),
      node("span", t("Forgone · ", "छोड़ा गया · ") + money(o.interest_forgone)),
      node("small", timing),
    );
    if (i === 1)
      card.append(
        node("small", o.installments_paise.map((p, j) => `#${j + 1} ${money(p / 100)}`).join(" · ")),
      );
    card.append(node("b", ""));
    card.onclick = () => {
      if (state.selected !== o.id) discardNotice();
      state.selected = o.id;
      selection();
    };
    $("options").append(card);
  }
  selection();
}
function selection() {
  for (const el of all(".option-card")) {
    const chosen = el.dataset.optionId === state.selected;
    el.setAttribute("aria-pressed", String(chosen));
    el.classList.toggle("selected", chosen);
    el.lastChild.textContent = chosen ? t("✓ Selected", "✓ चयनित") : t("Select option →", "विकल्प चुनें →");
  }
  $("notice-btn").disabled = !state.selected;
  summary();
}
for (const key of ["recipient-role", "notice-format"]) $(key).onchange = discardNotice;
$("notice-btn").onclick = () =>
  run(async () => {
    const request = {
      ...currentCase(),
      analysis: state.analysis,
      selected_option_id: state.selected,
      recipient_role: $("recipient-role").value,
    };
    const format = $("notice-format").value;
    const notice = await api("/generate-notice", { ...request, format });
    const markdown =
      format === "markdown" ? notice : await api("/generate-notice", { ...request, format: "markdown" });
    state.notice = notice;
    state.markdown = markdown.body;
    state.raw = false;
    renderNotice();
    step(3);
  });
function renderNotice() {
  const n = state.notice;
  if (!n) return;
  $("notice-meta").textContent =
    `${n.case_id} · ${n.recipient_role} · ${n.format} · ${n.selected_option_id} · ${t("Discussion draft only. No legal advice or Council award.", "केवल चर्चा का मसौदा। कानूनी सलाह या परिषद का निर्णय नहीं।")}`;
  $("preview").setAttribute("aria-pressed", String(!state.raw));
  $("raw").setAttribute("aria-pressed", String(state.raw));
  const body = $("notice-body");
  body.replaceChildren();
  if (state.raw || n.format !== "markdown") {
    body.append(node("pre", state.raw ? state.markdown : n.body));
    return;
  }
  for (const line of n.body.split("\n")) {
    if (!line.trim()) continue;
    const tag = line.startsWith("# ")
      ? "h1"
      : line.startsWith("## ")
        ? "h2"
        : line.startsWith("### ")
          ? "h3"
          : line.startsWith("- ")
            ? "li"
            : "p";
    const el = node(tag, line.replace(/^(?:#{1,3}|-) /, ""));
    if (/^[\u0900-\u097F]/.test(line)) el.lang = "hi";
    if (tag === "li") {
      if (body.lastElementChild?.tagName !== "UL") body.append(document.createElement("ul"));
      body.lastElementChild.append(el);
    } else body.append(el);
  }
}
$("preview").onclick = () => {
  state.raw = false;
  renderNotice();
};
$("raw").onclick = () => {
  state.raw = true;
  renderNotice();
};
$("copy").onclick = async () => {
  try {
    await navigator.clipboard.writeText(state.markdown);
    show("status", t("Markdown copied.", "मार्कडाउन कॉपी हुआ।"));
  } catch {
    $("raw").click();
    error(t("Clipboard unavailable. Select the raw Markdown and copy it.", "मूल मार्कडाउन चुनकर कॉपी करें।"));
  }
};
function download(name, type, content) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
$("download").onclick = () =>
  download("conciliation-draft.md", "text/markdown;charset=utf-8", state.markdown);
$("json").onclick = () => {
  const { raw_text_preview, ...invoice } = state.invoice;
  const n = state.notice;
  download(
    "case-summary.json",
    "application/json",
    JSON.stringify(
      {
        extracted_data: invoice,
        interest_breakdown: state.breakdown,
        analysis: state.analysis,
        selected_option_id: state.selected,
        recipient_role: n.recipient_role,
        language: n.language,
        registry_verified: false,
        disclaimer: n.disclaimer,
        documents_marked: all("aside input:checked").map(
          (el) => el.parentElement.querySelector("strong").dataset.en,
        ),
      },
      null,
      2,
    ),
  );
};
$("print").onclick = () => window.print();
function language(lang) {
  document.documentElement.lang = lang;
  for (const key of ["en", "hi"]) $(key).setAttribute("aria-pressed", String(lang === key));
  localize();
  step(state.step, false);
  fileLabel();
  healthLabel();
  readiness();
  if (state.invoice) {
    badges();
    summary();
    audit();
    matrix();
    renderNotice();
  }
}
$("en").onclick = () => language("en");
$("hi").onclick = () => language("hi");
for (const id of ["sample", "upload-btn", "choose"]) $(id).disabled = false;
language("en");
health();
