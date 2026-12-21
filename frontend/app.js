const API_BASE_URL = window.location.origin;

const state = {
  upload: null,
  analysis: null,
  selectedOptionId: null,
  notice: null,
  pendingUpload: false,
  pendingReview: false,
};

function money(amount, currency) {
  const formatted = Number(amount).toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${formatted} ${currency || "INR"}`;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[char]));
}

function showError(id, message) {
  const node = document.getElementById(id);
  node.textContent = message;
  node.classList.remove("d-none");
}

function clearError(id) {
  const node = document.getElementById(id);
  node.textContent = "";
  node.classList.add("d-none");
}

function setBusy(buttonId, spinId, labelId, busy, busyText, idleText) {
  // Freeze all inputs together so responses cannot overwrite a different case.
  document.querySelector("main").inert = busy;
  const button = document.getElementById(buttonId);
  document.getElementById(spinId).classList.toggle("d-none", !busy);
  document.getElementById(labelId).textContent = busy ? busyText : idleText;
  button.disabled = busy || button.dataset.blocked === "true";
  button.setAttribute("aria-busy", busy ? "true" : "false");
}

async function errorMessage(response) {
  let detail = response.statusText || "Request failed";
  try {
    const payload = await response.json();
    if (typeof payload.detail === "string") {
      detail = payload.detail;
    } else if (Array.isArray(payload.detail)) {
      detail = payload.detail
        .map((item) => {
          const where = Array.isArray(item.loc) ? item.loc.filter((part) => part !== "body").join(".") : "";
          return where ? `${where}: ${item.msg}` : item.msg;
        })
        .join(" ");
    }
  } catch (_error) {
    detail = response.statusText || "Request failed";
  }
  const retry = response.status >= 500 ? " Your entries are preserved. Retry this step in a moment." : "";
  return `The API returned ${response.status}. ${detail}${retry}`;
}

async function post(path, body) {
  let response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: "POST",
      signal: AbortSignal.timeout(90000),
      headers: body instanceof FormData ? {} : { "Content-Type": "application/json" },
      body: body instanceof FormData ? body : JSON.stringify(body),
    });
  } catch (_error) {
    throw new Error("Network error or timeout. Check your connection and try again.");
  }
  if (!response.ok) {
    throw new Error(await errorMessage(response));
  }
  try {
    return await response.json();
  } catch {
    throw new Error("The server returned an unreadable response. Retry this step.");
  }
}

function fillFacts(targetId, rows) {
  const list = document.getElementById(targetId);
  list.replaceChildren();
  rows.forEach(([label, value]) => {
    const term = document.createElement("dt");
    term.textContent = label;
    const detail = document.createElement("dd");
    detail.textContent = value;
    list.append(term, detail);
  });
}

function renderUpload(payload) {
  const invoice = payload.extracted_data;
  const interest = payload.interest_breakdown;
  fillFacts("invoice-facts", [
    ["Supplier", invoice.seller || "Confirm below"],
    ["Buyer", invoice.buyer || "Confirm below"],
    ["Udyam hint", invoice.udyam_number || "Not found"],
    ["Supplier GSTIN hint", invoice.seller_gstin || "Not found"],
    ["Buyer GSTIN hint", invoice.buyer_gstin || "Not found"],
    ["Other GSTIN hints", invoice.gstin_hints.filter(id => ![invoice.seller_gstin, invoice.buyer_gstin].includes(id)).join(", ") || "None"],
    ["Invoice number", invoice.invoice_number || "Not supplied"],
    ["Invoice date", invoice.invoice_date || "Not supplied"],
    ["Acceptance date", invoice.acceptance_date || "Not supplied"],
    ["Amount source", invoice.amount_source],
    ["Due date", invoice.due_date || "Not supplied"],
    ["Amount", money(invoice.amount, invoice.currency)],
    ["Written agreement", invoice.has_written_agreement ? "Yes" : "No"],
  ]);
  fillFacts("interest-facts", interest ? [
    ["Estimate as of", interest.as_of],
    ["Payment deadline", interest.payment_deadline],
    ["Days overdue", String(interest.days_overdue)],
    ["Principal", money(interest.principal, invoice.currency)],
    ["Accrued interest", money(interest.accrued_interest, invoice.currency)],
    ["Total claim", money(interest.total_payable, invoice.currency)],
    ["Annual rate", `${interest.annual_interest_rate_percent}%`],
  ] : []);
  document.getElementById("rule-applied").textContent = interest
    ? interest.rule_applied
    : "Interest is pending. Check the dates below and apply corrections.";
  document.getElementById("extraction-notes").textContent = invoice.extraction_notes.join(" ");
  document.getElementById("upload-result").classList.remove("d-none");
}

function renderAnalysis(analysis) {
  document.getElementById("score-label").textContent = "Best interest split";
  document.getElementById("fairness-score").textContent = String(analysis.fairness_score);
  const badge = document.getElementById("risk-badge");
  const tone = { low: "text-bg-success", medium: "text-bg-warning", high: "text-bg-danger" };
  badge.className = `badge rounded-pill ${tone[analysis.risk_level] || "text-bg-secondary"}`;
  badge.textContent = `${analysis.risk_level} delay`;
  document.getElementById("analysis-summary").textContent = analysis.summary;

  const board = document.getElementById("option-cards");
  board.replaceChildren();
  const currency = state.upload.extracted_data.currency;
  analysis.settlement_options.forEach((option) => {
    const column = document.createElement("div");
    column.className = "col-12 col-lg-4";
    const card = document.createElement("article");
    card.className = "option-card";
    card.tabIndex = 0;
    card.setAttribute("role", "button");
    card.setAttribute("aria-pressed", "false");
    card.dataset.optionId = option.id;
    if (option.id === state.selectedOptionId) {
      card.classList.add("selected");
    }
    card.innerHTML = `
      <h3>${escapeHtml(option.title)}</h3>
      <p class="option-total mb-2">${escapeHtml(money(option.total_payable, currency))}</p>
      <p class="mb-1">Principal ${escapeHtml(money(option.principal_payable, currency))}</p>
      <p class="mb-1">Interest ${escapeHtml(money(option.interest_payable, currency))}</p>
      <p class="mb-1">Interest balance score ${option.fairness_score}/100</p>
      <p class="mb-1">${escapeHtml(option.schedule)}</p>
      <p class="mb-0">${escapeHtml(option.rationale)}</p>
    `;
    card.addEventListener("click", () => selectOption(option.id));
    card.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectOption(option.id);
      }
    });
    column.append(card);
    board.append(column);
  });
  document.getElementById("analysis-result").classList.remove("d-none");
  syncNoticeButton();
}

function selectOption(optionId) {
  clearNotice();
  state.selectedOptionId = optionId;
  document.getElementById("score-label").textContent = "Selected interest split";
  document.getElementById("fairness-score").textContent =
    state.analysis.settlement_options.find(option => option.id === optionId).fairness_score;
  document.querySelectorAll(".option-card").forEach((card) => {
    card.setAttribute("aria-pressed", String(card.dataset.optionId === optionId));
    card.classList.toggle("selected", card.dataset.optionId === optionId);
  });
  syncNoticeButton();
}

function syncNoticeButton() {
  const button = document.getElementById("notice-btn");
  const blocked = state.pendingReview || state.pendingUpload || !state.analysis || !state.selectedOptionId;
  button.dataset.blocked = blocked ? "true" : "false";
  if (button.getAttribute("aria-busy") !== "true") {
    button.disabled = blocked;
  }
}

function markdownToSafeHtml(source) {
  const lines = escapeHtml(source).split("\n");
  const html = [];
  let inList = false;
  const closeList = () => {
    if (inList) {
      html.push("</ul>");
      inList = false;
    }
  };
  const inline = (text) => text.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  lines.forEach((line) => {
    if (line.startsWith("### ")) {
      closeList();
      html.push(`<h3>${inline(line.slice(4))}</h3>`);
    } else if (line.startsWith("## ")) {
      closeList();
      html.push(`<h2>${inline(line.slice(3))}</h2>`);
    } else if (line.startsWith("# ")) {
      closeList();
      html.push(`<h1>${inline(line.slice(2))}</h1>`);
    } else if (line.startsWith("- ")) {
      if (!inList) {
        html.push("<ul>");
        inList = true;
      }
      html.push(`<li>${inline(line.slice(2))}</li>`);
    } else if (line.trim() === "") {
      closeList();
    } else {
      closeList();
      html.push(`<p>${inline(line)}</p>`);
    }
  });
  closeList();
  return html.join("");
}

function renderNotice(notice) {
  const formatLabel = { markdown: "Markdown", text: "Plain text", json: "JSON" };
  document.getElementById("notice-meta").textContent =
    `${notice.case_id} · ${notice.recipient_role} · ${formatLabel[notice.format] || notice.format} · ${notice.selected_option_id}`;
  document.getElementById("notice-subject").textContent = notice.subject;
  const body = document.getElementById("notice-body");
  if (notice.format === "markdown") {
    body.classList.remove("as-text");
    body.innerHTML = markdownToSafeHtml(notice.body);
  } else {
    body.classList.add("as-text");
    body.textContent = notice.body;
  }
  document.getElementById("notice-disclaimer").textContent = notice.disclaimer;
  const rules = document.getElementById("cited-rules");
  rules.replaceChildren();
  if (!notice.cited_rules.length) {
    const empty = document.createElement("p");
    empty.textContent = "No rule snippet was returned.";
    rules.append(empty);
  }
  notice.cited_rules.forEach((rule) => {
    const block = document.createElement("article");
    block.className = "rule-block";
    const title = document.createElement("h4");
    title.className = "h6";
    title.textContent = `${rule.title} (score ${Number(rule.score).toFixed(3)})`;
    const content = document.createElement("p");
    content.textContent = rule.content;
    block.append(title, content);
    rules.append(block);
  });
  document.getElementById("notice-sheet").classList.remove("d-none");
  document.getElementById("copy-status").textContent = "";
}

function downloadName(notice) {
  const extension = { markdown: "md", text: "txt", json: "json" }[notice.format] || "txt";
  const stem = String(notice.case_id || "notice").replace(/[^\w.-]+/g, "_");
  return `${stem}.${extension}`;
}

async function onUpload(event) {
  event.preventDefault();
  clearError("upload-error");
  const fileInput = document.getElementById("invoice-file");
  const file = fileInput.files && fileInput.files[0];
  if (!file) {
    showError("upload-error", "Choose a PDF invoice.");
    return;
  }
  const body = new FormData();
  body.append("file", file, file.name);
  const agreement = document.getElementById("written-agreement").checked;
  const query = new URLSearchParams();
  if (agreement) query.set("has_written_agreement", "true");
  const acceptance = document.getElementById("acceptance-date").value;
  if (acceptance) query.set("acceptance_date", acceptance);
  setBusy("upload-btn", "upload-spin", "upload-label", true, "Reading…", "Read invoice");
  try {
    const suffix = query.size ? "?" + query : "";
    const upload = await post("/upload-case" + suffix, body);
    acceptCase(upload);
  } catch (error) {
    showError("upload-error", error.message);
  } finally {
    setBusy("upload-btn", "upload-spin", "upload-label", false, "Reading…", "Read invoice");
  }
}

async function onAnalyze(event) {
  event.preventDefault();
  clearError("analyze-error");
  if (!state.upload?.interest_breakdown || state.pendingUpload || state.pendingReview) {
    showError("analyze-error", "Read an invoice before comparing options.");
    return;
  }
  const installments = Number(document.getElementById("installments").value);
  if (!Number.isInteger(installments) || installments < 1 || installments > 24) {
    showError("analyze-error", "Instalments must be a whole number from 1 to 24.");
    return;
  }
  const payload = {
    extracted_data: state.upload.extracted_data,
    interest_breakdown: state.upload.interest_breakdown,
    installments,
  };
  setBusy("analyze-btn", "analyze-spin", "analyze-label", true, "Comparing…", "Compare options");
  try {
    state.analysis = await post("/analyze-dispute", payload);
    state.selectedOptionId = null;
    clearNotice();
    renderAnalysis(state.analysis);
  } catch (error) {
    showError("analyze-error", error.message);
  } finally {
    setBusy("analyze-btn", "analyze-spin", "analyze-label", false, "Comparing…", "Compare options");
  }
}

async function onNotice(event) {
  event.preventDefault();
  clearError("notice-error");
  if (state.pendingReview || state.pendingUpload || !state.analysis || !state.selectedOptionId) {
    showError("notice-error", "Choose a settlement option before drafting the notice.");
    return;
  }
  if (!state.upload.extracted_data.seller || !state.upload.extracted_data.buyer) {
    document.getElementById("review-panel").open = true;
    showError("notice-error", "Enter both names in Step 1 and apply the corrections before drafting.");
    return;
  }
  const payload = {
    extracted_data: state.upload.extracted_data,
    interest_breakdown: state.upload.interest_breakdown,
    analysis: state.analysis,
    selected_option_id: state.selectedOptionId,
    format: document.getElementById("notice-format").value,
    recipient_role: document.getElementById("recipient-role").value,
  };
  setBusy("notice-btn", "notice-spin", "notice-label", true, "Drafting…", "Draft notice");
  try {
    state.notice = await post("/generate-notice", payload);
    renderNotice(state.notice);
  } catch (error) {
    showError("notice-error", error.message);
  } finally {
    setBusy("notice-btn", "notice-spin", "notice-label", false, "Drafting…", "Draft notice");
    syncNoticeButton();
  }
}

async function onCopy() {
  if (!state.notice) {
    return;
  }
  const status = document.getElementById("copy-status");
  try {
    await navigator.clipboard.writeText(state.notice.body);
    status.textContent = "Copied.";
  } catch (_error) {
    status.textContent = "Clipboard is blocked in this browser. Use Download notice.";
  }
}

function onDownload() {
  if (!state.notice) {
    return;
  }
  const blob = new Blob([state.notice.body], { type: "text/plain;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = downloadName(state.notice);
  link.click();
  URL.revokeObjectURL(link.href);
}

function clearNotice() {
  state.notice = null;
  document.getElementById("notice-sheet").classList.add("d-none");
  document.getElementById("notice-body").replaceChildren();
  clearError("notice-error");
}

function clearAnalysis() {
  state.analysis = null;
  state.selectedOptionId = null;
  document.getElementById("analysis-result").classList.add("d-none");
  clearError("analyze-error");
  clearNotice();
  syncNoticeButton();
}

const reviewFields = ["seller", "buyer", "invoice_number", "invoice_date", "acceptance_date", "due_date", "amount"];

function acceptCase(upload) {
  const invoice = upload.extracted_data;
  // The raw preview can contain contact details and is unnecessary after extraction.
  delete invoice.raw_text_preview;
  renderUpload(upload);
  state.upload = upload;
  state.pendingReview = false;
  state.pendingUpload = false;
  clearAnalysis();
  clearError("review-error");
  document.getElementById("case-status").textContent = "Reviewing " + upload.filename;
  for (const field of reviewFields) {
    document.getElementById("review-" + field).value = invoice[field] ?? "";
  }
  document.getElementById("review-agreement").checked = invoice.has_written_agreement;
  document.getElementById("review-panel").open = !upload.interest_breakdown || invoice.extraction_notes.length > 0;
  document.getElementById("review-form").inert = false;
  document.getElementById("review-btn").disabled = false;
  const button = document.getElementById("analyze-btn");
  button.disabled = !upload.interest_breakdown;
  button.dataset.blocked = String(button.disabled);
}

async function onReview(event) {
  event.preventDefault();
  if (!state.upload || state.pendingUpload) return;
  clearError("review-error");
  const invoice = { ...state.upload.extracted_data, extraction_notes: [] };
  for (const field of reviewFields) {
    invoice[field] = document.getElementById("review-" + field).value.trim() || null;
  }
  invoice.amount = Number(invoice.amount);
  if (invoice.amount !== state.upload.extracted_data.amount) invoice.amount_source = "entered amount";
  invoice.has_written_agreement = document.getElementById("review-agreement").checked;
  const button = document.getElementById("review-btn");
  button.textContent = "Recalculating…";
  document.querySelector("main").inert = true;
  try {
    const breakdown = await post("/review-case", invoice);
    acceptCase({ ...state.upload, extracted_data: invoice, interest_breakdown: breakdown });
  } catch (error) {
    showError("review-error", error.message);
  } finally {
    document.querySelector("main").inert = false;
    button.textContent = "Apply and recalculate";
  }
}

function invoiceChanged(event) {
  if (!state.upload) return;
  const upload = event.currentTarget.id === "upload-form";
  state.pendingUpload = upload;
  state.pendingReview = !upload;
  // Keep the last successful extraction visible until its replacement succeeds.
  document.getElementById("case-status").textContent =
    "Showing the previous values for " + state.upload.filename +
    (upload ? ". Read the new invoice to continue." : ". Apply your corrections to update the estimate.");
  document.getElementById("review-form").inert = upload;
  document.getElementById("review-btn").disabled = upload;
  document.getElementById("analyze-btn").disabled = true;
  clearAnalysis();
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("upload-form").addEventListener("input", invoiceChanged);
  document.getElementById("review-form").addEventListener("input", invoiceChanged);
  document.getElementById("review-form").addEventListener("submit", onReview);
  document.getElementById("installments").addEventListener("input", clearAnalysis);
  document.getElementById("notice-form").addEventListener("change", clearNotice);
  document.getElementById("api-base-label").textContent = API_BASE_URL;
  document.getElementById("analyze-btn").dataset.blocked = "true";
  document.getElementById("notice-btn").dataset.blocked = "true";
  document.getElementById("upload-form").addEventListener("submit", onUpload);
  document.getElementById("analyze-form").addEventListener("submit", onAnalyze);
  document.getElementById("notice-form").addEventListener("submit", onNotice);
  document.getElementById("copy-btn").addEventListener("click", onCopy);
  document.getElementById("download-btn").addEventListener("click", onDownload);
  document.getElementById("print-btn").addEventListener("click", () => window.print());
  document.getElementById("startup-warning").hidden = true;
  document.getElementById("upload-btn").disabled = false;
});
