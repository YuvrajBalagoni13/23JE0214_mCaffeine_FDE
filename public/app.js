// Minimal client state; server remains the authority for all roles and checks.
let currentUser = null;
let authToken = null; // In-memory fallback for http://127.0.0.1 where Secure cookies are skipped.
let activeTab = "my-pos";
let editingPoId = null;
let formPdfKey = null;
let formExtractionMethod = "manual";
let formLines = [];
let detailPoId = null;
let detailBackView = "my-pos";

const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatDate(isoStr) {
  if (!isoStr) return "—";
  const parts = String(isoStr).slice(0, 10).split("-");
  if (parts.length !== 3) return isoStr;
  return `${parts[2]}-${parts[1]}-${parts[0]}`;
}

function formatDateTime(isoStr) {
  if (!isoStr) return "—";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return isoStr;
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const yyyy = d.getFullYear();
  const hh = String(d.getHours()).padStart(2, "0");
  const min = String(d.getMinutes()).padStart(2, "0");
  return `${dd}-${mm}-${yyyy} ${hh}:${min}`;
}

function formatMoney(val) {
  if (val === null || val === undefined || val === "") return "—";
  const num = Number(val);
  if (Number.isNaN(num)) return String(val);
  return `₹${num.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function showBanner(msg, kind = "info") {
  const el = $("global-banner");
  if (!msg) {
    el.hidden = true;
    return;
  }
  el.className = `banner ${kind}`;
  el.textContent = msg;
  el.hidden = false;
}

async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (authToken && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${authToken}`);
  }
  const resp = await fetch(path, {
    credentials: "same-origin",
    ...options,
    headers,
  });
  let data = null;
  const ct = resp.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    data = await resp.json();
  }
  if (!resp.ok) {
    const err = new Error((data && data.error) || `Request failed (${resp.status})`);
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}

function hideAllViews() {
  ["view-login", "view-my-pos", "view-queue", "view-po-form", "view-po-detail"].forEach(
    (id) => {
      $(id).hidden = true;
    }
  );
}

function renderTopbar() {
  if (!currentUser) {
    $("topbar").hidden = true;
    return;
  }
  $("topbar").hidden = false;
  const roles = [];
  if (currentUser.is_creator) roles.push("Creator");
  if (currentUser.is_approver) roles.push("Approver");
  $("user-label").textContent = `${currentUser.full_name} (${roles.join(" + ")})`;

  const tabs = [];
  if (currentUser.is_creator) {
    tabs.push({ id: "my-pos", label: "My POs" });
    tabs.push({ id: "new-po", label: "New PO" });
  }
  if (currentUser.is_approver) {
    tabs.push({ id: "queue", label: "Approver Queue" });
  }

  $("nav-tabs").innerHTML = tabs
    .map(
      (t) =>
        `<button type="button" class="nav-tab ${activeTab === t.id ? "active" : ""}" data-tab="${t.id}">${t.label}</button>`
    )
    .join("");

  $("nav-tabs")
    .querySelectorAll("button")
    .forEach((btn) => {
      btn.addEventListener("click", () => {
        showBanner("");
        const tab = btn.dataset.tab;
        if (tab === "my-pos") openMyPos();
        else if (tab === "new-po") openPoForm(null);
        else if (tab === "queue") openQueue();
      });
    });
}

function showLogin() {
  currentUser = null;
  authToken = null;
  hideAllViews();
  renderTopbar();
  $("login-error").hidden = true;
  $("view-login").hidden = false;
  $("login-password").type = "password";
  $("toggle-password").textContent = "Show";
}

function statusBadgeHtml(status) {
  const safe = esc(status);
  const extra =
    status === "REJECTED" ? '<span class="update-needed">Update Needed</span>' : "";
  return `<span class="badge badge-${safe}">${safe}</span>${extra}`;
}

async function openMyPos() {
  activeTab = "my-pos";
  hideAllViews();
  renderTopbar();
  $("view-my-pos").hidden = false;
  $("btn-new-po").hidden = !currentUser.is_creator;

  try {
    const data = await apiFetch("/api/pos");
    const pos = data.pos || [];
    $("my-pos-empty").hidden = pos.length > 0;
    $("my-pos-table").hidden = pos.length === 0;
    $("my-pos-body").innerHTML = pos
      .map((po) => {
        const canEdit = po.status === "DRAFT" || po.status === "REJECTED";
        const note =
          po.status === "REJECTED" && po.rejection_reason
            ? `<span class="error-text">Reason: ${esc(po.rejection_reason)}</span>`
            : "—";
        return `
          <tr>
            <td><strong>${esc(po.po_number)}</strong></td>
            <td>${esc(formatDate(po.po_date))}</td>
            <td>${esc(po.vendor_name || "—")}</td>
            <td class="num">${esc(formatMoney(po.total_amount))}</td>
            <td>${statusBadgeHtml(po.status)}</td>
            <td>${note}</td>
            <td>
              <button type="button" class="btn btn-secondary btn-sm" data-open="${po.id}">Open</button>
              ${canEdit ? `<button type="button" class="btn btn-secondary btn-sm" data-edit="${po.id}">Edit</button>` : ""}
            </td>
          </tr>
        `;
      })
      .join("");

    $("my-pos-body")
      .querySelectorAll("[data-open]")
      .forEach((b) => b.addEventListener("click", () => openDetail(Number(b.dataset.open), "my-pos")));
    $("my-pos-body")
      .querySelectorAll("[data-edit]")
      .forEach((b) => b.addEventListener("click", () => loadAndEditPo(Number(b.dataset.edit))));
  } catch (err) {
    showBanner(err.message, "error");
  }
}

async function openQueue() {
  activeTab = "queue";
  hideAllViews();
  renderTopbar();
  $("view-queue").hidden = false;

  try {
    const data = await apiFetch("/api/pos/queue");
    const pos = data.pos || [];
    $("queue-empty").hidden = pos.length > 0;
    $("queue-table").hidden = pos.length === 0;
    $("queue-body").innerHTML = pos
      .map(
        (po) => `
        <tr>
          <td><strong>${esc(po.po_number)}</strong></td>
          <td>${esc(po.creator_name || po.creator_username)}</td>
          <td>${esc(formatDate(po.po_date))}</td>
          <td>${esc(po.vendor_name || "—")}</td>
          <td class="num">${esc(formatMoney(po.total_amount))}</td>
          <td>
            <button type="button" class="btn btn-primary btn-sm" data-review="${po.id}">Review &amp; Decide</button>
          </td>
        </tr>
      `
      )
      .join("");

    $("queue-body")
      .querySelectorAll("[data-review]")
      .forEach((b) => b.addEventListener("click", () => openDetail(Number(b.dataset.review), "queue")));
  } catch (err) {
    showBanner(err.message, "error");
  }
}

function clearFormErrors() {
  ["po_number", "po_date", "vendor_name", "total_amount", "line_items"].forEach((key) => {
    const errEl = $(`err-${key}`);
    if (errEl) errEl.textContent = "";
  });
  ["f-po-number", "f-po-date", "f-vendor-name", "f-total-amount"].forEach((id) => {
    $(id).classList.remove("input-error");
  });
  $("form-error").hidden = true;
  $("f-math-summary").textContent = "";
}

function applyCheckErrors(checks, lineErrorsOverride = null) {
  clearFormErrors();
  if (!checks && !lineErrorsOverride) return;
  const fieldErrors = (checks && checks.field_errors) || {};
  const lineErrors = lineErrorsOverride || (checks && checks.line_errors) || [];

  const fieldInputMap = {
    po_number: "f-po-number",
    po_date: "f-po-date",
    vendor_name: "f-vendor-name",
    total_amount: "f-total-amount",
  };
  Object.entries(fieldErrors).forEach(([field, msg]) => {
    const errEl = $(`err-${field}`);
    if (errEl) errEl.textContent = msg;
    const inputId = fieldInputMap[field];
    if (inputId) $(inputId).classList.add("input-error");
  });

  if (checks && checks.calculated_total !== null && checks.calculated_total !== undefined) {
    $("f-math-summary").textContent = `Line items sum: ${formatMoney(checks.calculated_total)}`;
  } else if (checks && checks.po_math_message) {
    $("f-math-summary").textContent = checks.po_math_message;
  }

  renderFormLines(lineErrors);
}

function renderFormLines(lineErrors = []) {
  $("form-lines-body").innerHTML = formLines
    .map((item, idx) => {
      const rowErr = lineErrors[idx] || {};
      return `
        <tr>
          <td><input type="text" data-idx="${idx}" data-field="sku" value="${esc(item.sku || "")}" /></td>
          <td><input type="text" data-idx="${idx}" data-field="description" value="${esc(item.description || "")}" /></td>
          <td>
            <input type="text" data-idx="${idx}" data-field="quantity" class="${rowErr.quantity ? "input-error" : ""}" value="${esc(item.quantity ?? "")}" />
            ${rowErr.quantity ? `<div class="field-error">${esc(rowErr.quantity)}</div>` : ""}
          </td>
          <td>
            <input type="text" data-idx="${idx}" data-field="unit_price" class="${rowErr.unit_price ? "input-error" : ""}" value="${esc(item.unit_price ?? "")}" />
            ${rowErr.unit_price ? `<div class="field-error">${esc(rowErr.unit_price)}</div>` : ""}
          </td>
          <td>
            <input type="text" data-idx="${idx}" data-field="line_total" class="${rowErr.line_total ? "input-error" : ""}" value="${esc(item.line_total ?? "")}" />
            ${rowErr.line_total ? `<div class="field-error">${esc(rowErr.line_total)}</div>` : ""}
          </td>
          <td><button type="button" class="btn btn-secondary btn-sm" data-remove-line="${idx}">Remove</button></td>
        </tr>
      `;
    })
    .join("");

  $("form-lines-body")
    .querySelectorAll("input")
    .forEach((inp) => {
      inp.addEventListener("input", () => {
        const idx = Number(inp.dataset.idx);
        formLines[idx][inp.dataset.field] = inp.value;
      });
    });

  $("form-lines-body")
    .querySelectorAll("[data-remove-line]")
    .forEach((btn) => {
      btn.addEventListener("click", () => {
        formLines.splice(Number(btn.dataset.removeLine), 1);
        renderFormLines();
      });
    });
}

function setExtractBanner(msg, kind = "info") {
  const el = $("extract-banner");
  if (!msg) {
    el.hidden = true;
    return;
  }
  el.className = `banner ${kind}`;
  el.textContent = msg;
  el.hidden = false;
}

function openPoForm(poData) {
  activeTab = "new-po";
  hideAllViews();
  renderTopbar();
  $("view-po-form").hidden = false;
  clearFormErrors();
  setExtractBanner("");
  $("pdf-file-input").value = "";

  if (!poData) {
    editingPoId = null;
    formPdfKey = null;
    formExtractionMethod = "manual";
    formLines = [{ sku: "", description: "", quantity: "", unit_price: "", line_total: "" }];
    $("form-title").textContent = "New Purchase Order";
    $("f-po-number").value = "";
    $("f-po-date").value = "";
    $("f-vendor-name").value = "";
    $("f-total-amount").value = "";
    $("f-extraction-method").textContent = "manual";
    $("f-pdf-status").textContent = "";
    renderFormLines();
    return;
  }

  const po = poData.po;
  editingPoId = po.id;
  formPdfKey = null;
  formExtractionMethod = po.extraction_method || "manual";
  formLines = (poData.line_items || []).map((li) => ({ ...li }));
  $("form-title").textContent = `Edit PO: ${po.po_number}`;
  $("f-po-number").value = po.po_number || "";
  $("f-po-date").value = po.po_date ? String(po.po_date).slice(0, 10) : "";
  $("f-vendor-name").value = po.vendor_name || "";
  $("f-total-amount").value = po.total_amount ?? "";
  $("f-extraction-method").textContent = formExtractionMethod;
  $("f-pdf-status").textContent = po.pdf_path ? "Original PDF attached" : "No PDF attached";
  if (po.status === "REJECTED" && po.rejection_reason) {
    setExtractBanner(`Update Needed — Rejection reason: ${po.rejection_reason}`, "warn");
  } else if (formExtractionMethod === "ocr") {
    setExtractBanner("Read with OCR : review & verify every field", "warn");
  }
  applyCheckErrors(poData.checks);
}

async function loadAndEditPo(poId) {
  try {
    const data = await apiFetch(`/api/pos/${poId}`);
    openPoForm(data);
  } catch (err) {
    showBanner(err.message, "error");
  }
}

function collectPoPayload() {
  const payload = {
    po_number: $("f-po-number").value,
    po_date: $("f-po-date").value || null,
    vendor_name: $("f-vendor-name").value,
    total_amount: $("f-total-amount").value || null,
    extraction_method: formExtractionMethod,
    line_items: formLines.filter(
      (li) =>
        (li.sku && li.sku.trim()) ||
        (li.description && li.description.trim()) ||
        (li.quantity !== "" && li.quantity !== null) ||
        (li.unit_price !== "" && li.unit_price !== null) ||
        (li.line_total !== "" && li.line_total !== null)
    ),
  };
  if (formPdfKey) {
    payload.pdf_key = formPdfKey;
  }
  return payload;
}

async function saveCurrentForm() {
  clearFormErrors();
  const payload = collectPoPayload();
  if (editingPoId) {
    const data = await apiFetch(`/api/pos/${editingPoId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    formPdfKey = null;
    return data;
  }
  const data = await apiFetch("/api/pos", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  editingPoId = data.po.id;
  formPdfKey = null;
  return data;
}

async function handleSaveDraft() {
  try {
    const data = await saveCurrentForm();
    showBanner(`Saved draft ${data.po.po_number}`, "success");
    openDetail(data.po.id, "my-pos");
  } catch (err) {
    $("form-error").textContent = err.message;
    $("form-error").hidden = false;
    if (err.data && (err.data.field_errors || err.data.checks)) {
      applyCheckErrors(err.data.checks || { field_errors: err.data.field_errors });
    }
  }
}

async function handleSaveAndSubmit() {
  try {
    const saved = await saveCurrentForm();
    await apiFetch(`/api/pos/${saved.po.id}/submit`, { method: "POST" });
    showBanner(`Submitted ${saved.po.po_number} for approval`, "success");
    openDetail(saved.po.id, "my-pos");
  } catch (err) {
    $("form-error").textContent = err.message;
    $("form-error").hidden = false;
    if (err.data && (err.data.checks || err.data.field_errors)) {
      applyCheckErrors(
        err.data.checks || { field_errors: err.data.field_errors },
        err.data.line_errors
      );
    }
  }
}

async function handleExtractPdf() {
  const file = $("pdf-file-input").files[0];
  if (!file) {
    setExtractBanner("Select a PDF file first.", "warn");
    return;
  }
  clearFormErrors();
  setExtractBanner("Reading PDF...", "info");
  const fd = new FormData();
  fd.append("file", file);

  try {
    const res = await apiFetch("/api/pos/extract", { method: "POST", body: fd });
    formPdfKey = res.pdf_key;
    formExtractionMethod = res.extraction_method;
    $("f-extraction-method").textContent = res.extraction_method;
    $("f-pdf-status").textContent = "PDF staged (saved on Save Draft / Submit)";

    if (!res.readable) {
      $("f-po-number").value = "";
      $("f-po-date").value = "";
      $("f-vendor-name").value = "";
      $("f-total-amount").value = "";
      formLines = [{ sku: "", description: "", quantity: "", unit_price: "", line_total: "" }];
      renderFormLines();
      setExtractBanner(res.message, "warn");
      return;
    }

    $("f-po-number").value = res.fields.po_number || "";
    $("f-po-date").value = res.fields.po_date || "";
    $("f-vendor-name").value = res.fields.vendor_name || "";
    $("f-total-amount").value = res.fields.total_amount || "";
    formLines = (res.line_items || []).map((li) => ({ ...li }));
    if (formLines.length === 0) {
      formLines = [{ sku: "", description: "", quantity: "", unit_price: "", line_total: "" }];
    }
    applyCheckErrors(res.checks);
    if (res.extraction_method === "ocr") {
      const msg = res.checks.passed
        ? "Read with OCR : review & verify every field"
        : "Read with OCR : review & verify every field — some checks failed, fix highlighted fields before submitting.";
      setExtractBanner(msg, "warn");
    } else {
      setExtractBanner(
        res.checks.passed
          ? "PDF read and all checks passed. Review and submit."
          : "PDF read, but some checks failed. Fix highlighted fields before submitting.",
        res.checks.passed ? "success" : "warn"
      );
    }
  } catch (err) {
    setExtractBanner(err.message, "error");
  }
}

async function openDetail(poId, backView = "my-pos") {
  detailPoId = poId;
  detailBackView = backView;
  hideAllViews();
  renderTopbar();
  $("view-po-detail").hidden = false;
  $("detail-pdf-msg").hidden = true;
  $("decision-error").hidden = true;
  $("decision-text").value = "";

  try {
    const [poResp, histResp] = await Promise.all([
      apiFetch(`/api/pos/${poId}`),
      apiFetch(`/api/pos/${poId}/history`),
    ]);
    const po = poResp.po;
    const lines = poResp.line_items || [];
    const history = histResp.history || [];

    $("detail-title").textContent = po.po_number;
    $("detail-status-badge").innerHTML = statusBadgeHtml(po.status);

    const lastDecision = [...history]
      .reverse()
      .find((h) => h.action === "APPROVE" || h.action === "REJECT");

    $("detail-summary").innerHTML = `
      <div class="detail-item"><div class="label">Creator</div><div class="val">${esc(po.creator_name || po.creator_username)}</div></div>
      <div class="detail-item"><div class="label">Vendor</div><div class="val">${esc(po.vendor_name || "—")}</div></div>
      <div class="detail-item"><div class="label">PO Date</div><div class="val">${esc(formatDate(po.po_date))}</div></div>
      <div class="detail-item"><div class="label">PO Total</div><div class="val">${esc(formatMoney(po.total_amount))}</div></div>
      <div class="detail-item"><div class="label">Extraction Method</div><div class="val">${esc(po.extraction_method === "ocr" ? "ocr — Read with OCR : review & verify every field" : po.extraction_method || "manual")}</div></div>
      <div class="detail-item"><div class="label">Updated</div><div class="val">${esc(formatDateTime(po.updated_at))}</div></div>
    `;

    const decBox = $("detail-decision-box");
    if (po.status === "APPROVED" && lastDecision) {
      decBox.className = "decision-box approved";
      decBox.innerHTML = `<strong>Approved</strong> by ${esc(lastDecision.actor_name || lastDecision.actor_username)} on ${esc(formatDateTime(lastDecision.created_at))}${lastDecision.remark ? ` — Remark: ${esc(lastDecision.remark)}` : ""}`;
      decBox.hidden = false;
    } else if (po.status === "REJECTED") {
      const who = lastDecision
        ? ` by ${esc(lastDecision.actor_name || lastDecision.actor_username)} on ${esc(formatDateTime(lastDecision.created_at))}`
        : "";
      const reason = po.rejection_reason || (lastDecision && lastDecision.remark) || "No reason given";
      decBox.className = "decision-box rejected";
      decBox.innerHTML = `<strong>Rejected</strong>${who} — Reason: ${esc(reason)}`;
      decBox.hidden = false;
    } else {
      decBox.hidden = true;
    }

    $("detail-lines-body").innerHTML =
      lines.length > 0
        ? lines
            .map(
              (li) => `
          <tr>
            <td>${esc(li.sku || "—")}</td>
            <td>${esc(li.description || "—")}</td>
            <td class="num">${esc(li.quantity ?? "—")}</td>
            <td class="num">${esc(formatMoney(li.unit_price))}</td>
            <td class="num">${esc(formatMoney(li.line_total))}</td>
          </tr>`
            )
            .join("")
        : `<tr><td colspan="5" class="muted">No line items recorded.</td></tr>`;

    const isOwner = currentUser.id === po.created_by;
    const canEditOrSubmit =
      currentUser.is_creator && isOwner && (po.status === "DRAFT" || po.status === "REJECTED");
    $("detail-creator-actions").hidden = !canEditOrSubmit;

    const canDecide =
      currentUser.is_approver && !isOwner && po.status === "SUBMITTED";
    $("detail-approver-actions").hidden = !canDecide;

    $("detail-history-empty").hidden = history.length > 0;
    $("detail-history-table").hidden = history.length === 0;
    $("detail-history-body").innerHTML = history
      .map(
        (h) => `
        <tr>
          <td>${esc(formatDateTime(h.created_at))}</td>
          <td>${esc(h.actor_name || h.actor_username)}</td>
          <td><strong>${esc(h.action)}</strong></td>
          <td>${esc(h.remark || "—")}</td>
        </tr>`
      )
      .join("");
  } catch (err) {
    showBanner(err.message, "error");
  }
}

async function handleViewPdf() {
  $("detail-pdf-msg").hidden = true;
  try {
    // Request a fresh 60-second signed URL per click; never cache or log the URL.
    const data = await apiFetch(`/api/pos/${detailPoId}/pdf-url`);
    window.open(data.url, "_blank", "noopener,noreferrer");
  } catch (err) {
    $("detail-pdf-msg").textContent =
      err.status === 404 ? "No PDF attached" : err.message;
    $("detail-pdf-msg").hidden = false;
  }
}

async function handleDetailSubmit() {
  try {
    await apiFetch(`/api/pos/${detailPoId}/submit`, { method: "POST" });
    showBanner("PO submitted for approval", "success");
    openDetail(detailPoId, detailBackView);
  } catch (err) {
    showBanner(err.message, "error");
    if (err.status === 422 && err.data && err.data.field_errors) {
      await loadAndEditPo(detailPoId);
      applyCheckErrors(err.data.checks || { field_errors: err.data.field_errors }, err.data.line_errors);
    }
  }
}

async function handleApprove() {
  $("decision-error").hidden = true;
  try {
    await apiFetch(`/api/pos/${detailPoId}/approve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ remark: $("decision-text").value }),
    });
    showBanner("PO approved", "success");
    openDetail(detailPoId, detailBackView);
  } catch (err) {
    $("decision-error").textContent = err.message;
    $("decision-error").hidden = false;
  }
}

async function handleReject() {
  $("decision-error").hidden = true;
  const reason = $("decision-text").value.trim();
  if (!reason) {
    $("decision-error").textContent = "Rejection reason is required";
    $("decision-error").hidden = false;
    return;
  }
  try {
    await apiFetch(`/api/pos/${detailPoId}/reject`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason }),
    });
    showBanner("PO rejected", "warn");
    openDetail(detailPoId, detailBackView);
  } catch (err) {
    $("decision-error").textContent = err.message;
    $("decision-error").hidden = false;
  }
}

function landHomeForUser() {
  if (currentUser.is_creator) openMyPos();
  else if (currentUser.is_approver) openQueue();
}

function bindEvents() {
  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("login-error").hidden = true;
    try {
      const data = await apiFetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: $("login-username").value,
          password: $("login-password").value,
        }),
      });
      currentUser = data.user;
      authToken = data.token;
      $("login-password").value = "";
      landHomeForUser();
    } catch (err) {
      $("login-error").textContent = err.message;
      $("login-error").hidden = false;
    }
  });

  $("logout-btn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/logout", { method: "POST" });
    } catch (_) {
      // Clear client state regardless.
    }
    showBanner("");
    showLogin();
  });

  $("toggle-password").addEventListener("click", () => {
    const input = $("login-password");
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    $("toggle-password").textContent = show ? "Hide" : "Show";
    $("toggle-password").setAttribute("aria-label", show ? "Hide password" : "Show password");
  });

  $("btn-new-po").addEventListener("click", () => openPoForm(null));
  $("btn-refresh-queue").addEventListener("click", openQueue);
  $("btn-cancel-form").addEventListener("click", () => openMyPos());
  $("btn-extract-pdf").addEventListener("click", handleExtractPdf);
 
  $("btn-add-line").addEventListener("click", () => {
    formLines.push({ sku: "", description: "", quantity: "", unit_price: "", line_total: "" });
    renderFormLines();
  });
  $("btn-save-draft").addEventListener("click", handleSaveDraft);
  $("btn-save-submit").addEventListener("click", handleSaveAndSubmit);

  $("btn-view-pdf").addEventListener("click", handleViewPdf);
  $("btn-detail-back").addEventListener("click", () => {
    if (detailBackView === "queue") openQueue();
    else openMyPos();
  });
  $("btn-detail-edit").addEventListener("click", () => loadAndEditPo(detailPoId));
  $("btn-detail-submit").addEventListener("click", handleDetailSubmit);
  $("btn-approve").addEventListener("click", handleApprove);
  $("btn-reject").addEventListener("click", handleReject);
}

async function init() {
  bindEvents();
  try {
    const data = await apiFetch("/api/me");
    currentUser = data.user;
    landHomeForUser();
  } catch (_) {
    showLogin();
  }
}

init();
