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
  view: "preview",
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
      if (path === "/upload-case") state.pendingReport = data?.document_review;
      const detail = data?.detail;
      const msg = Array.isArray(detail)
        ? detail.map((x) => x.loc?.slice(1).join(" ") + " " + x.msg).join(". ")
        : detail;
      let reason = t(
        "The service is unavailable. Please retry in a moment. Your edits are safe.",
        "सेवा अभी उपलब्ध नहीं है। थोड़ा रुककर फिर कोशिश करें। आपके बदलाव सुरक्षित हैं।",
      );
      if (res.status === 503)
        reason = t(
          "The service is busy or starting up. Wait a moment and retry.",
          "सेवा व्यस्त है या शुरू हो रही है। थोड़ी देर बाद फिर कोशिश करें।",
        );
      if (res.status < 500 && typeof msg === "string") {
        reason = msg;
        if (res.status === 422 && /OCR|searchable PDF/i.test(msg)) {
          reason = t(
            msg,
            "कुल राशि और तारीखें पढ़ी नहीं जा सकीं। मूल PDF भेजें या साफ़, सीधे 300 dpi स्कैन पर OCR चलाएँ। पहले जाँचें कि राशि और तारीखें कॉपी हो सकती हैं।",
          );
        }
      }
      throw new Error(`HTTP ${res.status} · ${reason}`);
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
function stepHint() {
  const compare = t(
    "Step 2 opens after you enter an invoice, confirm both parties and compare options.",
    "चालान भरें, दोनों पक्षों की पुष्टि करें और विकल्प देखें। इसके बाद चरण 2 खुलेगा।",
  );
  const draft = t(
    "Step 3 opens after you select an option and draft a notice.",
    "एक विकल्प चुनकर नोटिस का मसौदा बनाएँ। इसके बाद चरण 3 खुलेगा।",
  );
  show("step-hint", !state.analysis ? compare + " " + draft : !state.notice ? draft : "");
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
  stepHint();
  document.body.dataset.step = n;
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
      "Estimate interest on an unpaid invoice, compare offers and draft a notice for conciliation.",
      "बकाया चालान पर ब्याज का अनुमान लगाएँ, विकल्पों की तुलना करें और सुलह नोटिस का मसौदा बनाएँ।",
    ),
    t(
      "Choose a proposal to discuss. Fixed rules calculate each offer.",
      "बातचीत के लिए एक प्रस्ताव चुनें। हर विकल्प की राशि तय नियमों से निकाली गई है।",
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
  const progress = document.querySelector("aside progress");
  progress.value = count;
  progress.setAttribute("aria-label", t("Documents ready", "उपलब्ध दस्तावेज़"));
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
    ? t("Check before filing — ", "आवेदन से पहले जाँचें — ") + missing.join(", ")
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
  for (const [label, value, extra, empty] of [
    [
      b.amount_basis === "balance"
        ? t("Reported balance", "दर्ज बकाया")
        : t("Gross principal", "कुल मूलधन"),
      money(b.invoice_amount),
    ],
    [
      t("Balance", "शेष"),
      money(b.remaining_balance),
      t("Disputed ", "विवादित ") + money(b.disputed_amount),
    ],
    [t("Days overdue", "विलंब के दिन"), b.days_overdue],
    [t("Est. interest", "अनुमानित ब्याज"), money(b.accrued_interest)],
    [
      t("Selected total", "चुनी गई राशि"),
      chosen ? money(chosen.total_payable) : t("No offer selected", "अभी चयन बाकी है"),
      null,
      !chosen,
    ],
  ]) {
    const box = node("div", "");
    box.append(
      node("small", label),
      node("strong", value, typeof value === "number" && value ? "tag warn" : empty ? "empty" : ""),
    );
    if (extra) box.append(node("small", extra));
    strip.append(box);
  }
}
function deadlineBasis() {
  const accepted = field("acceptance_date").value,
    proxy = field("invoice_date").value;
  if (!accepted && !proxy)
    return t(
      "Enter the acceptance date or invoice date to calculate a deadline.",
      "भुगतान की समय सीमा के लिए स्वीकृति या चालान की तिथि भरें।",
    );
  const anchor = accepted
    ? t("Acceptance", "स्वीकृति") + " · " + accepted
    : t(
        "Acceptance date missing. Using invoice date ",
        "स्वीकृति की तिथि नहीं मिली। गणना के लिए चालान की तिथि ली गई है — ",
      ) + proxy;
  let terms = t(
    "No written terms confirmed. Allow 15 days, regardless of the printed due date.",
    "लिखित शर्तों की पुष्टि नहीं हुई है। चालान पर छपी देय तिथि के बावजूद 15 दिन गिने जाते हैं।",
  );
  if (field("agreement").checked) {
    const due = field("due_date").value;
    terms = due
      ? t(
          `Written terms apply. Use the earlier of ${due} and 45 days after acceptance.`,
          `लिखित शर्तों के अनुसार ${due} और स्वीकृति के 45 दिन बाद की तिथि में से जो पहले आए, वही लागू होगी।`,
        )
      : t(
          "Agreed date missing. The estimate assumes the full 45 days.",
          "भुगतान की तय तिथि नहीं मिली। अनुमान के लिए पूरे 45 दिन माने गए हैं।",
        );
  }
  return anchor + " · " + terms;
}
function rateBasis() {
  const initial = field("bank_rate_percent").value;
  const first = state.breakdown?.ledger[0];
  let source =
    first?.source === "dated override"
      ? t(
          `The first accrual on ${first.start} uses the dated bank rate of ${first.bank_rate_percent}%.`,
          `${first.start} से ब्याज की गणना ${first.bank_rate_percent}% बैंक दर पर शुरू हुई।`,
        )
      : initial
        ? t(`Your initial bank rate is ${initial}%.`, `आपकी शुरुआती बैंक दर ${initial}% है।`)
        : state.configuredRate
          ? t(
              `The configured bank rate of ${state.configuredRate}% is illustrative.`,
              `पहले से तय ${state.configuredRate}% बैंक दर केवल उदाहरण है।`,
            )
          : t("The initial bank rate is illustrative.", "शुरुआती बैंक दर केवल उदाहरण है।");
  if ($("rate_periods").childElementCount)
    source += t(
      " Dated changes take priority from their effective dates.",
      " नई दरें अपनी प्रभावी तिथि से लागू होती हैं।",
    );
  return (
    source +
    t(
      " Check historical RBI notifications. Rates are not fetched live.",
      " पुरानी दरें आरबीआई की अधिसूचनाओं से जाँचें। दरें अपने आप अपडेट नहीं होतीं।",
    )
  );
}
function assumptions() {
  const balance = !state.manualAmount && state.balanceSource;
  $("amount-label").textContent = balance
    ? t("Reported balance (₹) · Enter gross to adjust", "दर्ज बकाया (₹) · कटौती के लिए पूरी राशि भरें")
    : t("Gross invoice amount (₹)", "चालान की कुल राशि (₹)");
  const box = $("assumptions");
  box.replaceChildren(node("p", deadlineBasis()), node("p", rateBasis()));
  if (field("disputed_amount").valueAsNumber > 0)
    box.append(
      node(
        "p",
        t("Disputed principal is excluded throughout.", "विवादित राशि पूरी अवधि की गणना से बाहर है।"),
      ),
    );
}
function ledger(rows) {
  const scroll = node("div", "", "scroll");
  scroll.tabIndex = 0;
  const table = document.createElement("table");
  table.createCaption().textContent = t(
    "A monthly rest adds accrued interest to the next month’s base. Other rows only split the calculation. Charges are shown to six decimals.",
    "हर मासिक चक्र के अंत में ब्याज अगले महीने के आधार में जुड़ता है। अन्य पंक्तियाँ केवल अवधि बाँटती हैं। ब्याज छह दशमलव तक दिखाया गया है।",
  );
  const head = table.createTHead().insertRow();
  for (const label of t(
    [
      "Period (inclusive)",
      "Days",
      "Principal",
      "Rested interest",
      "Bank rate",
      "Source",
      "Interest",
      "Period end",
    ],
    ["अवधि (दोनों दिन सहित)", "दिन", "मूलधन", "पहले जुड़ा ब्याज", "बैंक दर", "स्रोत", "ब्याज", "अवधि का अंत"],
  )) {
    const th = node("th", label);
    th.scope = "col";
    head.append(th);
  }
  const sources = {
    configured: t("Configured", "निर्धारित"),
    "user override": t("User rate", "आपकी दर"),
    "dated override": t("Dated rate", "तिथि अनुसार"),
  };
  const body = table.createTBody();
  const charge = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 6,
    maximumFractionDigits: 6,
  });
  rows.forEach((row, i) => {
    const tr = body.insertRow();
    const last = i === rows.length - 1;
    tr.className = row.monthly_rest ? "rest" : last ? "partial" : "split";
    const event = row.monthly_rest
      ? t("Monthly rest", "मासिक चक्र पूरा")
      : last
        ? t("Partial month", "अधूरा माह")
        : t("Mid-month split", "बीच का बदलाव");
    for (const value of [
      row.start + " – " + row.end,
      row.days + " / " + row.month_days,
      money(row.principal),
      money(row.rested_interest),
      row.bank_rate_percent + "%",
      sources[row.source] || row.source,
      charge.format(row.interest),
    ])
      tr.insertCell().textContent = value;
    tr.insertCell().append(node("span", event, "tag"));
  });
  scroll.append(table);
  return scroll;
}
function audit() {
  const b = state.breakdown;
  if (!b) return;
  const math = $("math");
  math.replaceChildren(
    node(
      "h3",
      t("Section 15 · Payment deadline", "धारा 15 · भुगतान की अंतिम तिथि") + " · " + b.payment_deadline,
    ),
    node("p", deadlineBasis()),
    node("h3", t("Section 16 · Interest through ", "धारा 16 · ब्याज की गणना — ") + b.as_of),
    node(
      "p",
      (b.amount_basis === "balance" ? t("Reported balance ", "दर्ज बकाया ") : t("Gross ", "कुल ")) +
        money(b.invoice_amount) +
        t(" − payments ", " − भुगतान ") +
        money(b.payments_total) +
        t(" − credits ", " − क्रेडिट ") +
        money(b.credits_total) +
        t(" − disputed ", " − विवादित ") +
        money(b.disputed_amount) +
        t(" = undisputed principal ", " = अविवादित मूलधन ") +
        money(b.principal),
    ),
    node("p", rateBasis()),
    node(
      "p",
      t(
        "Each segment earns (principal + previously rested interest) × 3 × bank rate (%) ÷ 1,200 × days ÷ days in the monthly period. Payments and credits apply at the start of the day. Disputed principal is excluded throughout. Interest stops when principal clears. The final sum is rounded once to paise.",
        "हर अवधि का ब्याज = (बकाया मूलधन + पिछले चक्र का जुड़ा ब्याज) × 3 × बैंक दर (%) ÷ 1,200 × बीते दिन ÷ मासिक चक्र के कुल दिन। भुगतान और क्रेडिट दिन की शुरुआत में घटते हैं। विवादित मूलधन पूरी अवधि में बाहर रहता है। मूलधन चुकते ही ब्याज रुक जाता है। कुल ब्याज अंत में निकटतम पैसे तक पूर्णांकित होता है।",
      ),
    ),
  );
  for (const p of b.payments)
    math.append(
      node(
        "p",
        p.date +
          " · " +
          (p.kind === "payment" ? t("Payment", "भुगतान") : t("Credit note", "क्रेडिट नोट")) +
          " − " +
          money(p.amount),
      ),
    );
  for (const r of b.rate_periods)
    math.append(
      node("p", r.effective_from + " · " + t("Bank rate ", "बैंक दर ") + r.bank_rate_percent + "%"),
    );
  if (b.ledger.length) math.append(ledger(b.ledger));
  else if (b.preview_only || !b.principal)
    math.append(
      node(
        "p",
        b.preview_only
          ? t("Check the future invoice or acceptance date.", "चालान या स्वीकृति की भविष्य की तिथि जाँचें।")
          : t("No overdue days with unpaid, undisputed principal.", "अविवादित मूलधन पर कोई विलंब नहीं है।"),
      ),
    );
  else
    math.append(
      node(
        "p",
        t(
          "The deadline has not passed. No overdue interest has accrued.",
          "भुगतान की अंतिम तिथि अभी नहीं बीती है। विलंब का ब्याज शून्य है।",
        ),
      ),
    );
  math.append(
    node(
      "p",
      t("Estimated interest ", "अनुमानित ब्याज ") +
        money(b.accrued_interest) +
        t(" · Before concessions ", " · किसी छूट से पहले कुल ") +
        money(b.total_payable),
      "audit-total",
    ),
    node("h3", t("Section 18 · Conciliation", "धारा 18 · सुलह")),
    node(
      "p",
      t(
        "An eligible dispute may be referred to the MSEFC for conciliation. If conciliation fails, arbitration may follow. This draft does not file a reference or constitute an award.",
        "पात्र विवाद को सुलह के लिए सूक्ष्म और लघु उद्यम सुविधा परिषद के पास भेजा जा सकता है। सुलह विफल होने पर पंचाट की कार्यवाही हो सकती है। इस मसौदे से कोई आवेदन दायर नहीं होता और यह परिषद का निर्णय नहीं है।",
      ),
    ),
    node(
      "p",
      t(
        "Fixed rules calculate interest and offers. Local bilingual search uses BM25 and LSA with TF-IDF fallback. No LLM determines eligibility or gives legal advice.",
        "ब्याज और प्रस्ताव की राशि तय नियमों से निकलती है। स्थानीय खोज में BM25 और LSA या TF-IDF का उपयोग होता है। कोई भाषा मॉडल आपके मामले पर कानूनी राय नहीं देता।",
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
// Original document evidence stays separate from editable case values.
function reviewKeys() {
  const needed = new Set(state.documentReview?.review_fields || []);
  for (const key of ["invoice_number", "seller_gstin", "buyer_gstin"]) {
    const current = field(key).value.trim();
    const original = state.original[key] || "";
    if (current !== original && (original || key !== "invoice_number")) needed.add(key);
  }
  return [...needed];
}
function fieldLabel(key) {
  return field(key)?.parentElement.querySelector("span")?.textContent || key.replaceAll("_", " ");
}
function extractionReport() {
  const report = state.documentReview;
  const container = $("field-badges");
  container.replaceChildren();
  $("field-report").hidden =
    !report ||
    !(Object.keys(report.fields).length || report.warnings.length || report.review_fields.length);
  if ($("field-report").hidden) return;
  const count = report.review_fields.length;
  $("field-head").textContent =
    t("Extraction evidence", "चालान से मिली जानकारी") +
    " · " +
    (count ? t(count + " to check", count + " की जाँच करें") : t("View fields", "विवरण देखें"));
  for (const w of report.warnings) container.append(node("p", w, "sample-note"));
  for (const [key, f] of Object.entries(report.fields)) {
    const row = node("div", "");
    const needs = report.review_fields.includes(key);
    row.append(
      node("strong", fieldLabel(key)),
      node(
        "span",
        Math.round(100 * f.confidence) + "% · " + f.source,
        "tag " + (needs ? "warn" : "good"),
      ),
    );
    if (f.page)
      row.append(
        node(
          "span",
          t("Page ", "पृष्ठ ") + f.page + " · " + f.bbox.map((x) => Math.round(100 * x) + "%").join(" / "),
        ),
      );
    if (f.reason || f.suggestion)
      row.append(node("p", [f.reason, f.suggestion].filter(Boolean).join(" · ")));
    container.append(row);
  }
}
function citations(root, items) {
  root.replaceChildren();
  for (const c of items) {
    const row = node("div", "");
    const link = node("a", c.source + " · " + c.section);
    if (c.url.startsWith("https://")) {
      link.href = c.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    }
    row.append(
      node("strong", c.title),
      node("span", c.chunk_id + " · " + c.score.toFixed(2), "tag"),
      node("p", t(c.content, c.hindi || c.content)),
      link,
    );
    root.append(row);
  }
}
function researchResult(root, r) {
  if (!r) return;
  if (r.abstention_flag) {
    root.append(
      node("p", t(r.reason, "स्थानीय स्रोतों में पर्याप्त जानकारी नहीं मिली। मूल दस्तावेज़ देखें।"), "sample-note"),
    );
    return;
  }
  const list = node("div", "", "sources");
  citations(list, r.citations);
  root.append(node("small", r.method), list);
}
function advice() {
  $("results").replaceChildren();
  $("triage").replaceChildren();
  researchResult($("results"), state.search);
  const a = state.triage;
  if (!a) return;
  const labels = {
    quality_dispute: t("Quality objection", "गुणवत्ता पर आपत्ति"),
    short_supply: t("Short delivery", "मात्रा कम मिली"),
    rate_mismatch: t("Price mismatch", "दर में अंतर"),
    procedural_objection: t("Procedural objection", "प्रक्रिया पर आपत्ति"),
    delay_tactic: t("More time requested · intent unknown", "अधिक समय का अनुरोध · मंशा अज्ञात"),
    other: t("Unclassified · review manually", "खुद जाँचें"),
  };
  const list = node("ul", "");
  const hi = {
    inspection_report: "जाँच रिपोर्ट",
    written_objection: "लिखित आपत्ति",
    delivery_proof: "डिलीवरी का प्रमाण",
    purchase_order: "खरीद आदेश",
    signed_challan: "हस्ताक्षरित चालान",
    goods_receipt: "माल की रसीद",
    quotation: "कोटेशन",
    invoice: "चालान",
    payment_ledger: "भुगतान रिकॉर्ड",
    correspondence: "पत्राचार",
    registration: "पंजीकरण",
  };
  for (const key of a.missing_evidence) list.append(node("li", t(key.replaceAll("_", " "), hi[key])));
  $("triage").append(
    node("strong", labels[a.label], "tag warn"),
    node("small", a.method + (a.score ? " · " + a.score : "")),
  );
  if (a.flags.includes("low_support"))
    $("triage").append(
      node(
        "p",
        t("Low model support. Check the original wording.", "मॉडल का अनुमान कमज़ोर है। मूल पाठ जाँचें।"),
      ),
    );
  if (a.flags.includes("quantity_difference"))
    $("triage").append(node("p", t("Received fewer units than ordered.", "ऑर्डर से कम मात्रा मिली।")));
  $("triage").append(
    node(
      "p",
      a.missing_evidence.length
        ? t("Records to check", "ये दस्तावेज़ जाँचें")
        : t("Suggested records already marked", "सुझाए गए दस्तावेज़ पहले से चुने हैं"),
    ),
    list,
  );
  if (a.label !== "other") researchResult($("triage"), a.research);
}
function resetAdvice() {
  state.triage = state.search = null;
  $("excerpt").value = $("query").value = "";
  $("kind").selectedIndex = 0;
  $("evidence").open = $("sources").open = false;
  advice();
}
$("query").oninput = () => {
  state.search = null;
  advice();
};
$("research-btn").onclick = () =>
  run(async () => {
    state.search = await api("/research", { query: $("query").value.trim() });
    advice();
  });
$("kind").onchange = $("excerpt").oninput = () => {
  state.triage = null;
  advice();
};
for (const el of all("aside input")) el.addEventListener("change", $("excerpt").oninput);
$("triage-btn").onclick = () =>
  run(async () => {
    const docs = ["invoice", "registration", "purchase_order", "delivery_proof", "payment_ledger"];
    const available = docs.filter((key, i) => all("aside input")[i].checked);
    state.triage = await api("/triage", {
      text: $("excerpt").value.trim(),
      kind: $("kind").value,
      available,
    });
    advice();
  });
api("/capabilities")
  .then((c) => {
    for (const k of ["vision", "copilot"]) $(k + "-opt").parentElement.hidden = !c[k];
  })
  .catch(() => {}); // Optional controls stay hidden on older servers.

function roleGate() {
  const needed = reviewKeys();
  $("review-consent").hidden = !needed.length;
  $("review-label").textContent =
    t("I checked these fields against the original", "मैंने मूल दस्तावेज़ से इनका मिलान कर लिया है") +
    " · " +
    needed.map(fieldLabel).join(", ");
  const blocked = needed.length > 0 && !$("fields-confirm").checked;
  $("review-btn").disabled = blocked;
  const name = (key) => field(key).value.trim().toLowerCase().replace(/\s+/g, " ");
  const seller = name("seller"),
    buyer = name("buyer");
  let reason = "",
    target;
  if (!seller || !buyer) {
    reason = t("Enter both the supplier and buyer names.", "आपूर्तिकर्ता और खरीदार, दोनों के नाम भरें।");
    target = field(seller ? "buyer" : "seller");
  } else if (seller === buyer) {
    reason = t("The supplier and buyer must be different.", "आपूर्तिकर्ता और खरीदार अलग-अलग होने चाहिए।");
    target = field("buyer");
  } else if (!$("confirm").checked) {
    reason = t(
      "Confirm both roles above to compare offers.",
      "विकल्प देखने के लिए ऊपर दोनों पक्षों की पुष्टि करें।",
    );
    target = $("confirm");
  } else if (blocked) {
    reason = t(
      "Confirm the highlighted fields before calculation.",
      "गणना से पहले चिह्नित जानकारी की पुष्टि करें।",
    );
    target = $("fields-confirm");
  } else if (!field("invoice_date").value && !field("acceptance_date").value) {
    reason = t("Enter an acceptance date or invoice date.", "स्वीकृति की तिथि या चालान की तिथि भरें।");
    target = field("acceptance_date");
  } else if (state.breakdown?.preview_only) {
    reason = t(
      "Correct the future invoice or acceptance date.",
      "चालान या स्वीकृति की भविष्य की तिथि ठीक करें।",
    );
    target = field(
      field("invoice_date").value > state.breakdown.as_of ? "invoice_date" : "acceptance_date",
    );
  } else if (
    state.breakdown?.principal === 0 &&
    (state.breakdown.remaining_balance || !state.breakdown.accrued_interest)
  ) {
    reason = state.breakdown.remaining_balance
      ? t(
          "The whole balance is disputed. Review the disputed amount.",
          "पूरा बकाया विवादित है। विवादित राशि जाँचें।",
        )
      : t("This invoice is settled. No unpaid amount remains.", "इस चालान का पूरा भुगतान हो चुका है।");
    target = field("disputed_amount");
  }
  $("analyze-btn").disabled = !!reason;
  const hint = $("compare-hint");
  hint.hidden = !reason;
  hint.textContent = reason;
  if (target) {
    const link = node("button", t("Review ↑", "जाँचें ↑"), "link");
    link.type = "button";
    link.onclick = () => {
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "center" });
    };
    hint.append(" ", link);
  }
}
// Supporting records never write to Step 1, the offer matrix or the notice text.
const recordLabels = {
  po: ["Purchase order", "खरीद आदेश"],
  challan: ["Delivery challan", "डिलीवरी चालान"],
  entry: ["Ledger entry", "भुगतान रिकॉर्ड"],
  reference: ["Record reference", "रिकॉर्ड संख्या"],
  invoice_number: ["Linked invoice number", "चालान संख्या"],
  po_reference: ["Linked PO", "खरीद आदेश संख्या"],
  date: ["Record date", "रिकॉर्ड की तारीख"],
  amount: ["Amount (₹)", "राशि (₹)"],
  quantity: ["Quantity", "मात्रा"],
  seller_gstin: ["Supplier GSTIN", "आपूर्तिकर्ता GSTIN"],
  buyer_gstin: ["Buyer GSTIN", "खरीदार GSTIN"],
  uncertain: ["Uncertain transcription", "विवरण की दोबारा जाँच करें"],
  kind: ["Entry type", "प्रविष्टि"],
  payment: ["Payment", "भुगतान"],
  credit: ["Credit", "क्रेडिट"],
};
function recordText(key) {
  const [en, hi] = recordLabels[key];
  const text = node("span", t(en, hi));
  text.dataset.hi = hi;
  text.dataset.en = en;
  return text;
}
function syncRecordButtons() {
  $("add-po").disabled = !!document.querySelector('#record-list [data-record="po"]');
  $("add-challan").disabled = all('#record-list [data-record="challan"]').length >= 48;
  $("add-entry").disabled = all('#record-list [data-record="entry"]').length >= 48;
  $("empty-ledger").disabled = !!document.querySelector('#record-list [data-record="entry"]');
  if ($("empty-ledger").disabled) $("empty-ledger").checked = false;
}
function addRecord(type, values = {}) {
  const card = node("fieldset", "");
  card.dataset.record = type;
  const title = node("legend", "");
  title.append(recordText(type));
  card.append(title);
  const grid = node("div", "", "fields");
  const names = ["reference", "date", "amount"];
  if (type !== "po") names.push("invoice_number");
  if (type === "challan") names.push("po_reference");
  if (type === "entry") names.push("kind");
  else names.push("quantity", "seller_gstin", "buyer_gstin");
  for (const name of [...names, "uncertain"]) {
    const label = node("label", "");
    const input = node(name === "kind" ? "select" : "input", "");
    input.name = name;
    if (name === "kind") {
      for (const kind of ["payment", "credit"]) {
        const [en, hi] = recordLabels[kind];
        const option = new Option(t(en, hi), kind);
        option.dataset.en = en;
        option.dataset.hi = hi;
        input.add(option);
      }
      input.value = values.type || "payment";
    } else {
      input.type =
        { date: "date", quantity: "number", amount: "number", uncertain: "checkbox" }[name] || "text";
      if (input.type === "number") input.min = input.step = name === "quantity" ? "0.001" : "0.01";
      if (input.type === "text") input.maxLength = name.endsWith("_gstin") ? 40 : 200;
      if (name !== "uncertain") input.value = values[name] ?? "";
    }
    if (name === "uncertain") {
      label.className = "consent";
      label.append(input, recordText(name));
    } else label.append(recordText(name), input);
    grid.append(label);
  }
  const remove = node("button", t("Remove record", "रिकॉर्ड हटाएँ"), "link");
  remove.dataset.en = "Remove record";
  remove.dataset.hi = "रिकॉर्ड हटाएँ";
  remove.type = "button";
  remove.onclick = () => {
    card.remove();
    recordsEdited();
  };
  card.append(grid, remove);
  $("record-list").append(card);
  return card;
}
function recordsEdited() {
  state.recordCheck = null;
  state.recordsEdited = true;
  syncRecordButtons();
  discardNotice();
  showRecords();
}
function resetRecords() {
  $("records-form").reset();
  $("record-list").replaceChildren();
  state.recordCheck = null;
  state.recordsEdited = false;
  $("reconcile").open = false;
  syncRecordButtons();
  showRecords();
}
function supportingDocuments() {
  const docs = {
    invoice_number: state.invoice.invoice_number || null,
    invoice_quantity: $("invoice-qty").value || null,
    invoice_po_reference: $("invoice-po").value.trim() || null,
    challans: [],
    payment_ledger: $("empty-ledger").checked ? [] : null,
  };
  for (const card of all("#record-list fieldset")) {
    const data = {};
    for (const el of card.elements) {
      if (!el.name) continue;
      data[el.name] = el.type === "checkbox" ? el.checked : el.value.trim() || null;
    }
    if (card.dataset.record === "po") docs.purchase_order = data;
    else if (card.dataset.record === "challan") docs.challans.push(data);
    else (docs.payment_ledger ??= []).push(data);
  }
  return docs;
}
function matchLabel(r) {
  const status =
    r.status === "consistent"
      ? t("Records agree", "रिकॉर्ड मेल खाते हैं")
      : r.status === "review"
        ? t("Review discrepancies", "अंतर की जाँच करें")
        : t("Incomplete records", "अधूरे रिकॉर्ड");
  return (
    status +
    " · " +
    r.findings.length +
    t(" flags", " संकेत") +
    " · " +
    r.missing_evidence.length +
    t(" missing", " अधूरे विवरण")
  );
}
function evidencePath(path) {
  const names = {
    ...recordLabels,
    invoice: ["Invoice", "चालान"],
    purchase_order: recordLabels.po,
    invoice_date: ["Invoice date", "चालान की तारीख"],
    challans: ["All challans", "सभी डिलीवरी चालान"],
    delivery_challan: recordLabels.challan,
    payment_ledger: ["Payment ledger", "भुगतान बही"],
    payment_total: ["Payments", "भुगतान"],
    credit_total: ["Credits", "क्रेडिट"],
    original_gross_amount: ["Original gross amount", "कर सहित मूल राशि"],
    remaining_amounts: ["Remaining amounts", "बाकी राशियाँ"],
    confirm_complete_set: ["Confirm all entries", "सभी प्रविष्टियाँ जाँचें"],
  };
  return path
    .split(".")
    .map((part) => {
      const key = part.split("[")[0];
      return names[key] ? t(...names[key]) + part.slice(key.length) : part;
    })
    .join(" · ");
}
function findingPrompt(item) {
  const hi = {
    uncertain_input: "इस रिकॉर्ड का मूल दस्तावेज़ से मिलान करें।",
    duplicate_reference: "यही संख्या दूसरे रिकॉर्ड में भी है। दोहरी प्रविष्टि या अलग क्रमांक की जाँच करें।",
    future_date: "गणना की तारीख के बाद की प्रविष्टि जाँचें।",
    invoice_reference: "क्या यह रिकॉर्ड इसी चालान का है?",
    gstin_mismatch: "आपूर्तिकर्ता और खरीदार के GSTIN अलग-अलग जाँचें।",
    invalid_gstin: "मुद्रित GSTIN जाँचें। ऑनलाइन सत्यापन नहीं हुआ है।",
    same_gstin: "दोनों पक्षों के GSTIN एक जैसे हैं। भूमिकाएँ जाँचें।",
    po_reference: "खरीद आदेश की संख्या जाँचें।",
    po_after_invoice: "खरीद आदेश और चालान की तारीखें जाँचें।",
    delivery_before_order: "डिलीवरी की तारीख खरीद आदेश से पहले की है।",
    delivery_after_acceptance: "डिलीवरी और स्वीकृति की तारीखें जाँचें।",
    quantity_mismatch: "इकाई, मात्रा और आंशिक डिलीवरी का मिलान करें।",
    amount_mismatch: item.field.startsWith("payment_ledger")
      ? "भुगतान और क्रेडिट का चरण 1 से मिलान करें।"
      : "कर सहित कुल राशि का मिलान करें।",
    posting_mismatch: "राशि, तारीख और भुगतान या क्रेडिट का प्रकार जाँचें।",
    possible_advance: "जाँचें कि क्या यह अग्रिम भुगतान था।",
  };
  return t(item.prompt, hi[item.code] || item.prompt);
}

function showRecords() {
  const report = state.recordCheck?.report;
  const root = $("match-results");
  root.replaceChildren();
  $("record-case").textContent = t("Invoice ", "चालान ") + (state.invoice?.invoice_number || "—");
  if (!report) {
    if (state.recordsEdited)
      root.append(
        node(
          "p",
          t(
            "Compare again before exporting these checks.",
            "इन रिकॉर्ड को निर्यात करने से पहले फिर मिलान करें।",
          ),
        ),
      );
    return;
  }
  root.append(
    node("strong", matchLabel(report), "tag " + (report.status === "consistent" ? "good" : "warn")),
    node(
      "small",
      t("Consistency confidence", "मिलान का भरोसा") +
        " · " +
        t(report.confidence, { high: "अधिक", medium: "मध्यम", low: "कम" }[report.confidence]) +
        t(
          " · Review only. Both JSON exports include the results.",
          " · केवल जाँच के लिए। दोनों JSON फ़ाइलों में परिणाम शामिल हैं।",
        ),
    ),
  );
  for (const item of report.findings) {
    const row = node("div", "", "finding");
    row.append(
      node("strong", evidencePath(item.field)),
      node("p", findingPrompt(item)),
      node(
        "small",
        t("Expected ", "अपेक्षित ") + item.expected + t(" · Found ", " · मिला ") + item.observed,
      ),
    );
    root.append(row);
  }
  if (report.missing_evidence.length) {
    root.append(node("h3", t("Records to supply or confirm", "ये दस्तावेज़ दें या जाँचें")));
    const list = node("ul", "");
    for (const key of report.missing_evidence)
      list.append(node("li", t(report.missing_prompts?.[key] || evidencePath(key), evidencePath(key))));
    root.append(list);
  }
}
async function checkRecords() {
  const docs = supportingDocuments();
  const report = await api("/reconcile", { ...currentCase(), supporting_documents: docs });
  if (report.invoice_number !== docs.invoice_number)
    throw new Error(t("Invoice changed. Recheck the records.", "चालान बदल गया है। फिर मिलान करें।"));
  if (JSON.stringify(state.recordCheck?.report) !== JSON.stringify(report)) discardNotice();
  state.recordCheck = { docs, report };
  state.recordsEdited = false;
  showRecords();
}
for (const kind of ["po", "challan", "entry"])
  $("add-" + kind).onclick = () => {
    const card = addRecord(kind);
    recordsEdited();
    card.querySelector("input").focus();
  };
$("records-form").oninput = (e) => {
  if (e.target.type !== "file") recordsEdited();
};
$("records-form").onsubmit = (e) => {
  e.preventDefault();
  run(async () => {
    await checkRecords();
    $("match-results").scrollIntoView({ block: "center" });
  });
};
$("clear-records").onclick = () => {
  if (window.confirm(t("Clear supporting records for this invoice?", "इस चालान के सहायक रिकॉर्ड हटाएँ?"))) {
    resetRecords();
    discardNotice();
  }
};
$("csv-template").onclick = () => {
  const header =
    "type,reference,date,amount,quantity,invoice_number,po_reference,seller_gstin,buyer_gstin\r\n";
  const link = node("a", "");
  link.href = URL.createObjectURL(new Blob([header], { type: "text/csv" }));
  link.download = "supporting-records.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
};
$("records-csv").onchange = () =>
  run(async () => {
    const input = $("records-csv"),
      file = input.files[0];
    input.value = "";
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".csv") || !file.size || file.size > 64000)
      throw new Error(t("Choose a non-empty CSV up to 64 KB.", "64 KB तक की CSV चुनें।"));
    let text;
    try {
      text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
    } catch {
      throw new Error(t("Save the CSV as UTF-8 and try again.", "CSV को UTF-8 में सेव करके फिर कोशिश करें।"));
    }
    const records = await api("/reconcile/import", { text });
    const type = (r) => (["payment", "credit"].includes(r.type) ? "entry" : r.type);
    for (const key of ["po", "challan", "entry"]) {
      const count =
        records.filter((r) => type(r) === key).length +
        all('#record-list [data-record="' + key + '"]').length;
      if (count > (key === "po" ? 1 : 48))
        throw new Error(
          t("Remove duplicate or excess records before importing.", "अतिरिक्त रिकॉर्ड पहले हटाएँ।"),
        );
    }
    for (const r of records) addRecord(type(r), r);
    recordsEdited();
  });

function discardNotice() {
  state.notice = null;
  state.markdown = "";
  nav[2].disabled = true;
  $("notice-body").replaceChildren();
  stepHint();
}
function dirty(e) {
  if (!e || e.target.id.startsWith("review-")) $("fields-confirm").checked = false;
  if (["review-seller", "review-buyer", "swap"].includes(e?.target?.id)) $("confirm").checked = false;
  if (e?.target === field("amount"))
    state.manualAmount = field("amount").valueAsNumber !== state.invoice.amount;
  // Confirmation and private notes do not change the estimated amount.
  if (e?.target?.tagName === "TEXTAREA") return;
  if (state.recordCheck) {
    state.recordCheck = null;
    state.recordsEdited = true;
    showRecords();
  }
  if (e?.target !== $("confirm") && e?.target !== $("installments")) state.breakdown = null;
  state.analysis = state.selected = null;
  nav[1].disabled = true;
  $("notice-btn").disabled = true;
  discardNotice();
  summary();
  roleGate();
  assumptions();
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
  data.review_fields = reviewKeys();
  data.fields_confirmed = $("fields-confirm").checked;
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
    state.invoice.extraction_method === "manual"
      ? t("Entered manually · Check against the invoice.", "विवरण खुद भरा गया है। चालान से मिलान करें।")
      : `${originalFile} · ${state.invoice.extraction_method.toUpperCase()} · ${state.invoice.amount_source}`;
}
async function read(file, sample = false) {
  state.pendingReport = null;
  $("upload").classList.add("failed");
  if (!file || !file.name.toLowerCase().endsWith(".pdf") || file.size > 5242880 || !file.size)
    throw new Error(t("Choose a non-empty PDF up to 5 MiB.", "5 MiB तक की PDF चुनें।"));
  const form = new FormData();
  form.append("file", file);
  form.append("review_document", "true");
  form.append("use_vision", String($("vision-opt").checked && !sample));
  $("vision-opt").checked = false;
  const result = await api("/upload-case", form);
  startCase(result, file.name, sample);
}
function startCase(result, filename, sample = false) {
  if (
    state.invoice &&
    !window.confirm(
      t(
        "Replace your reviewed case? Your current entries will be cleared.",
        "मौजूदा केस बदलें? अभी भरा हुआ विवरण हट जाएगा।",
      ),
    )
  )
    return;
  if (state.invoice) all("aside input").forEach((el) => (el.checked = false));
  if (sample || !filename) $("invoice-file").value = "";
  originalFile = filename;
  show("error");
  $("upload").classList.remove("failed");
  $("sample-note").hidden = !sample;
  $("upload").classList.add("loaded");
  $("review-form").reset();
  $("notice-format").value = "markdown";
  $("recipient-role").value = "buyer";
  $("review-form").hidden = false;
  all("#review-form details").forEach((el) => (el.open = false));
  $("payments").replaceChildren();
  $("rate_periods").replaceChildren();
  state.invoice = result.extracted_data;
  state.invoice.raw_text_preview = "";
  state.original = { ...state.invoice };
  state.documentReview = result.document_review || null;
  state.pendingReport = null;
  $("copilot-opt").checked = false;
  resetAdvice();
  resetRecords();
  extractionReport();
  $("field-report").open = !!state.documentReview?.review_fields.length;
  state.manualAmount = false;
  state.balanceSource = result.amount_basis === "balance";
  state.checks = result.identifier_checks;
  for (const key of keys) field(key).value = state.invoice[key] ?? "";
  field("agreement").checked = state.invoice.has_written_agreement;
  $("notes").replaceChildren(...state.invoice.extraction_notes.map((note) => node("p", note)));
  dirty();
  state.breakdown = result.interest_breakdown;
  state.configuredRate = state.breakdown?.configured_bank_rate_percent;
  assumptions();
  roleGate();
  fileLabel();
  extractedSource();
  summary();
  audit();
  $("audit").open = false;
  $("step1").scrollIntoView({ block: "start" });
}
$("manual").onclick = () => {
  startCase(
    {
      extracted_data: {
        extraction_method: "manual",
        amount_source: "entered amount",
        extraction_notes: [],
        disputed_amount: 0,
        has_written_agreement: false,
      },
      document_review: state.pendingReport,
      identifier_checks: Object.fromEntries(hints.map((key) => [key, "missing"])),
      interest_breakdown: null,
    },
    null,
  );
  if (state.invoice?.extraction_method === "manual") field("seller").focus();
};
$("choose").onclick = () => $("invoice-file").click();
$("invoice-file").onchange = () => {
  state.pendingReport = null;
  $("vision-opt").checked = false;
  fileLabel();
};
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
    $("invoice-file").onchange();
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
    await read(sample, true);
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
  const changedNumber = (state.invoice.invoice_number || null) !== invoice.invoice_number;
  state.invoice = invoice;
  if (changedNumber) resetRecords();
  if (state.recordCheck && JSON.stringify(state.breakdown) !== JSON.stringify(b)) {
    recordsEdited();
  }
  state.breakdown = b;
  state.balanceSource = b.amount_basis === "balance";
  state.manualAmount = false;
  state.configuredRate = b.configured_bank_rate_percent;
  assumptions();
  state.checks = b.identifier_checks;
  roleGate();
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
    if ($("analyze-btn").disabled) {
      $("compare-hint").scrollIntoView({ block: "center" });
      return;
    }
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
    showRecords();
    matrix();
    step(2);
  });
};
function offerTiming(o) {
  if (o.id === "fast-track-waiver")
    return t("One payment within 15 days of agreement.", "समझौते के 15 दिन के भीतर एकमुश्त भुगतान।");
  if (o.id === "structured-installments") {
    if (o.installment_count === 1)
      return t("One payment 30 days after agreement.", "समझौते के 30 दिन बाद एकमुश्त भुगतान।");
    return t(
      `${o.installment_count} instalments, every 30 days from day 30.`,
      `हर 30 दिन पर कुल ${o.installment_count} किस्तें। पहली किस्त 30वें दिन।`,
    );
  }
  return state.breakdown.days_overdue
    ? t(
        "No agreed payment date. The 90-day period concerns the Council’s decision.",
        "भुगतान की तिथि तय नहीं है। 90 दिन की अवधि परिषद के निर्णय के लिए है।",
      )
    : t("The payment deadline has not passed.", "भुगतान की अंतिम तिथि अभी नहीं बीती है।");
}
function matrix() {
  const a = state.analysis;
  if (!a) return;
  show(
    "interest-only",
    !state.breakdown.principal
      ? t(
          "Interest only. Principal cleared. Confirm the interest is still unpaid.",
          "मूलधन चुका दिया गया है। पुष्टि करें कि ब्याज का भुगतान अभी बाकी है।",
        )
      : "",
  );
  citations($("basis"), a.cited_rules);
  const risk = a.risk_level;
  $("risk").className = "tag " + { low: "good", medium: "warn", high: "danger" }[risk];
  $("risk").textContent = {
    low: t("Within payment period", "भुगतान की अवधि बाकी है"),
    medium: t("Overdue · 1–45 days", "विलंब · 1–45 दिन"),
    high: t("Overdue · More than 45 days", "विलंब · 45 दिन से अधिक"),
  }[risk];
  for (const el of all(".roles")) {
    el.replaceChildren(
      node("b", t("✓ Roles confirmed", "✓ पक्षों की पुष्टि हुई"), "tag good"),
      node("span", t("Supplier · ", "आपूर्तिकर्ता · ") + a.seller),
      node("span", t("Buyer · ", "खरीदार · ") + a.buyer),
    );
  }
  $("options").replaceChildren();
  for (const o of a.settlement_options) {
    const card = node("button", "", "option-card step-card");
    card.dataset.optionId = o.id;
    const title = t(
      o.title,
      {
        "fast-track-waiver": "शीघ्र भुगतान",
        "structured-installments": "किस्तों में भुगतान",
        "msefc-samadhaan": state.breakdown.days_overdue ? "पूरा दावा" : "मूलधन का पूर्वावलोकन",
      }[o.id],
    );
    const heading = node("strong", title);
    const radio = node("span", "", "choice");
    radio.setAttribute("aria-hidden", "true");
    heading.append(radio);
    card.append(heading, node("span", money(o.total_payable), "price"));
    const details = node("span", "", "amounts");
    const share = state.breakdown.accrued_interest
      ? {
          "fast-track-waiver": "½",
          "structured-installments": "⅔",
          "msefc-samadhaan": "100%",
        }[o.id]
      : "";
    for (const [label, amount] of [
      [t("Principal", "मूलधन"), o.principal_payable],
      [t("Interest included", "शामिल ब्याज") + (share ? " · " + share : ""), o.interest_payable],
      [t("Interest forgone", "ब्याज में छूट"), o.interest_forgone],
    ]) {
      details.append(node("span", label), node("b", money(amount)));
    }
    const score = node("span", "", "split-score");
    score.append(
      node("span", t("Interest split score", "ब्याज विभाजन स्कोर")),
      node("b", o.fairness_score + " / 100"),
    );
    const meter = document.createElement("progress");
    meter.max = 100;
    meter.value = o.fairness_score;
    meter.setAttribute("aria-hidden", "true");
    score.append(meter);
    card.append(details, score, node("small", offerTiming(o)));
    if (o.id === "structured-installments" && o.installment_count > 1) {
      // Compact runs of equal payments, keeping the server's exact paise allocations.
      const amounts = new Map();
      for (const paise of o.installments_paise) amounts.set(paise, (amounts.get(paise) || 0) + 1);
      card.append(
        node(
          "small",
          Array.from(amounts, ([paise, count]) => count + " × " + money(paise / 100)).join(" + "),
          "schedule",
        ),
      );
    }
    card.append(node("b", "", "select-label"));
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
    el.querySelector(".select-label").textContent = chosen
      ? t("✓ Selected", "✓ चयनित")
      : t("Select option →", "विकल्प चुनें →");
  }
  $("notice-btn").disabled = !state.selected;
  $("draft-hint").hidden = !!state.selected;
  summary();
}
for (const key of ["recipient-role", "notice-format", "copilot-opt"]) $(key).onchange = discardNotice;
function noticeRequest(format) {
  return {
    ...currentCase(),
    use_copilot: $("copilot-opt").checked,
    supporting_documents: state.recordCheck?.docs,
    analysis: state.analysis,
    selected_option_id: state.selected,
    recipient_role: $("recipient-role").value,
    format,
  };
}
async function fetchMarkdown() {
  const original = state.notice;
  state.exportFailed = false;
  exportControls();
  try {
    const result = await api("/generate-notice", noticeRequest("markdown"));
    if (original !== state.notice) return;
    if (result.case_id !== original.case_id || !result.body) throw new Error("Draft mismatch");
    state.markdown = result.body;
  } catch {
    if (original !== state.notice) return;
    state.exportFailed = true;
  }
  exportControls();
}
$("retry-markdown").onclick = fetchMarkdown;
function exportControls() {
  for (const id of ["raw", "preview", "copy", "download"]) $(id).disabled = !state.markdown;
  $("retry-markdown").hidden = !state.exportFailed;
  show(
    "export-status",
    state.markdown
      ? ""
      : state.exportFailed
        ? t(
            "Markdown preview unavailable. You can still download the original notice and case.",
            "मार्कडाउन नहीं खुला। आप मूल नोटिस और केस अब भी डाउनलोड कर सकते हैं।",
          )
        : t("Preparing Markdown preview…", "मार्कडाउन तैयार हो रहा है…"),
  );
}
$("notice-btn").onclick = () =>
  run(async () => {
    if (state.recordsEdited) {
      if (!$("records-form").checkValidity()) {
        $("reconcile").open = true;
        throw new Error(
          t("Check the supporting record fields or clear them.", "सहायक रिकॉर्ड जाँचें या हटाएँ।"),
        );
      }
      await checkRecords();
    }
    const format = $("notice-format").value;
    const notice = await api("/generate-notice", noticeRequest(format));
    state.notice = notice;
    state.exportFailed = false;
    state.markdown = format === "markdown" ? notice.body : notice.markdown_body || "";
    state.view = format === "markdown" ? "preview" : "original";
    renderNotice();
    step(3);
    if (!state.markdown) void fetchMarkdown();
  });
function renderNotice(printing = false) {
  const n = state.notice;
  if (!n) return;
  show(
    "match-summary",
    n.reconciliation
      ? matchLabel(n.reconciliation) +
          t(" · Review in Step 2. No figures changed.", " · चरण 2 में जाँचें। रकम नहीं बदली है।")
      : "",
  );
  const v = n.verification;
  $("verification").className = "tag " + (v?.warnings.length ? "warn" : "good");
  show(
    "verification",
    !v?.verified
      ? t("Draft check unavailable", "मसौदे की जाँच उपलब्ध नहीं")
      : v.warnings.length
        ? t(
            "Editor output blocked. Using verified template.",
            "संपादक का सुझाव रोका गया। जाँचा हुआ मसौदा दिखाया गया है।",
          ) +
          " · " +
          v.warnings.join(", ")
        : (v.mode === "constrained_model"
            ? t("Model wording checked", "मॉडल की भाषा जाँची गई")
            : t("Template", "तय प्रारूप")) +
          t(" · Ledger figures and references locked", " · रकम और संदर्भ सुरक्षित हैं"),
  );
  const recipient = $("recipient-role").selectedOptions[0].textContent;
  $("notice-meta").replaceChildren(
    node("strong", "Discussion draft · सुलह का मसौदा"),
    node(
      "span",
      n.case_id + " · " + t("For ", "प्राप्तकर्ता · ") + recipient + " · " + state.breakdown.as_of,
    ),
  );
  $("original").hidden = n.format === "markdown";
  $("original").textContent =
    n.format === "json" ? t("Notice JSON", "नोटिस JSON") : t("Plain text", "सादा पाठ");
  $("notice-download").hidden = n.format === "markdown";
  $("notice-download").textContent =
    n.format === "json" ? t("↓ Notice JSON", "↓ नोटिस JSON") : t("↓ Notice .txt", "↓ नोटिस .txt");
  exportControls();
  for (const id of ["preview", "raw", "original"])
    $(id).setAttribute("aria-pressed", String(state.view === id));
  show("copy-feedback");
  const body = $("notice-body");
  body.replaceChildren();
  if (!state.markdown || (!printing && state.view !== "preview")) {
    body.append(node("pre", state.view === "raw" ? state.markdown : n.body));
    return;
  }
  // Render only the heading and list syntax emitted by our notice template.
  // All party and invoice values stay text, including ampersands and punctuation.
  for (const line of state.markdown.split("\n")) {
    if (!line.trim()) continue;
    const tag = line.startsWith("# ")
      ? "h1"
      : line.startsWith("## ")
        ? "h2"
        : line.startsWith("- ")
          ? "li"
          : "p";
    const content = line
      .replace(/^(?:#{1,2}|-) /, "")
      .replace(
        /^Undisputed principal \(INR\): (\d+\.\d{2})$/,
        (_, amount) => "Undisputed principal: " + money(Number(amount)),
      );
    const el = node(tag, content);
    if (/^[\u0900-\u097F]/.test(content)) el.lang = "hi";
    if (tag === "li") {
      if (body.lastElementChild?.tagName !== "UL") body.append(document.createElement("ul"));
      body.lastElementChild.append(el);
    } else body.append(el);
  }
}
for (const id of ["preview", "raw", "original"])
  $(id).onclick = () => {
    state.view = id;
    renderNotice();
  };
let feedbackTimer;
$("copy").onclick = async () => {
  clearTimeout(feedbackTimer);
  try {
    await navigator.clipboard.writeText(state.markdown);
    show("copy-feedback", t("Markdown copied.", "मार्कडाउन कॉपी हो गया।"));
    feedbackTimer = setTimeout(() => show("copy-feedback"), 3000);
  } catch {
    state.view = "raw";
    renderNotice();
    window.getSelection().selectAllChildren($("notice-body").firstChild);
    show(
      "copy-feedback",
      t(
        "Clipboard blocked. The Markdown is selected. Use your device’s Copy command.",
        "क्लिपबोर्ड की अनुमति नहीं मिली। चुने हुए मार्कडाउन को अपने डिवाइस से कॉपी करें।",
      ),
    );
  }
};
function download(name, type, content) {
  const number = state.invoice.invoice_number || null;
  if (
    number !== state.notice.invoice_number ||
    number !== state.analysis.invoice_number ||
    number !== state.breakdown.invoice_number ||
    number !== (field("invoice_number").value.trim() || null)
  ) {
    error(t("Invoice number changed. Compare options again.", "चालान संख्या बदल गई है। विकल्प फिर से देखें।"));
    return;
  }
  const id = state.notice.case_id.replace(/[^\p{L}\p{M}\p{N}._-]+/gu, "-").slice(0, 100);
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = id + "-" + name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
$("download").onclick = () =>
  download("conciliation-draft.md", "text/markdown;charset=utf-8", state.markdown);
$("notice-download").onclick = () => {
  const json = state.notice.format === "json";
  download(
    json ? "notice.json" : "notice.txt",
    json ? "application/json" : "text/plain;charset=utf-8",
    state.notice.body,
  );
};
$("json").onclick = () => {
  const { raw_text_preview, ...invoice } = state.invoice;
  const n = state.notice;
  download(
    "case-summary.json",
    "application/json",
    JSON.stringify(
      {
        case_id: n.case_id,
        extracted_data: invoice,
        interest_breakdown: state.breakdown,
        analysis: state.analysis,
        selected_option_id: state.selected,
        recipient_role: n.recipient_role,
        language: n.language,
        verification: n.verification,
        reconciliation: n.reconciliation,
        brief: n.brief,
        review_fields: invoice.review_fields,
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
window.addEventListener("beforeprint", () => {
  if (state.step === 3) renderNotice(true);
});
window.addEventListener("afterprint", () => {
  if (state.step === 3) renderNotice();
});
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
    extractionReport();
    advice();
    showRecords();
    extractedSource();
    roleGate();
    assumptions();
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
