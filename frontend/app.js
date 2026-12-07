/* ==========================================================================
   Daily BO Summary v2.0 — Frontend Application Controller
   ========================================================================== */

const RECEIPT_HEADS = [
  "Cash from AO",
  "EMO Receipt",
  "SB Deposit",
  "RD Deposit",
  "RD Default Fee",
  "SSA Deposit",
  "RPLI / PLI",
  "VPP / COD",
  "IPPB / AEPS Deposit",
  "DLC (Digital Life Cert)",
  "Speed Post / Regd",
  "Stamp Sale / Misc"
];

const PAYMENT_HEADS = [
  "SB Withdrawal",
  "IPPB / AEPS Withdrawal",
  "EMO Paid",
  "Cash Remittance to AO",
  "Other Payments"
];

const REVENUE_DENOMS = [1, 2, 5, 10, 20, 50, 100];
const POSTAGE_DENOMS = [1, 2, 5, 10, 15, 20, 25, 50];
const CASH_DENOMS = [500, 200, 100, 50, 20, 10, 5, 2, 1];

let authRole = "USER";
let currentUserProfile = null;
let todayDateStr = "";
let selectedAdminTargetUser = null;

/* ==========================================================================
   1. AUTO-CLEAR '0' ON TOUCH/FOCUS & RESTORE ON EMPTY BLUR
   ========================================================================== */
document.addEventListener("focusin", (e) => {
  const el = e.target;
  if (el && el.tagName === "INPUT" && el.type === "number" && !el.readOnly && !el.disabled) {
    const val = el.value.trim();
    if (val === "0" || val === "0.0" || val === "0.00") {
      el.dataset.prevZero = val;
      el.value = "";
    }
  }
});

document.addEventListener("focusout", (e) => {
  const el = e.target;
  if (el && el.tagName === "INPUT" && el.type === "number" && !el.readOnly && !el.disabled) {
    if (el.value.trim() === "" && el.dataset.prevZero !== undefined) {
      el.value = el.dataset.prevZero;
      delete el.dataset.prevZero;
    }
  }
});

// Prevent mouse wheel scroll from accidentally altering number fields
document.addEventListener("wheel", () => {
  if (document.activeElement && document.activeElement.type === "number") {
    document.activeElement.blur();
  }
}, { passive: true });

/* ==========================================================================
   2. TOAST NOTIFICATIONS & API HELPER
   ========================================================================== */
function showToast(message, type = "info") {
  const container = document.getElementById("toastContainer");
  if (!container) return;
  const toast = document.createElement("div");
  toast.className = `toast toast-${type}`;
  const icon = type === "success" ? "✓" : type === "error" ? "⚠" : "ℹ";
  toast.innerHTML = `<span>${icon}</span><span>${message}</span>`;
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = "0";
    toast.style.transform = "translateY(8px)";
    toast.style.transition = "all 0.2s ease";
    setTimeout(() => toast.remove(), 220);
  }, 3600);
}

function getToken() {
  return localStorage.getItem("bo_token");
}

async function apiFetch(url, options = {}) {
  const token = getToken();
  const headers = { ...(options.headers || {}) };
  if (token) headers["Authorization"] = `Bearer ${token}`;
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(url, { ...options, headers });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Request failed" }));
    throw new Error(err.detail || "API Error");
  }
  return res;
}

function getInitials(name) {
  return (name || "BP")
    .split(" ")
    .filter(Boolean)
    .slice(0, 2)
    .map(part => part[0].toUpperCase())
    .join("");
}

/* ==========================================================================
   3. AUTHENTICATION
   ========================================================================== */
function setAuthRole(role) {
  authRole = role;
  document.getElementById("authTitle").textContent =
    role === "USER" ? "BPM Portal Login" : "Admin Oversight Login";
  document.getElementById("authSubtitle").textContent =
    role === "USER"
      ? "Sign in to record daily receipts, payments, cash tally, and stamp stock."
      : "Sign in to monitor Branch Office submissions and monthly registers.";
  document.getElementById("roleUserBtn").classList.toggle("active", role === "USER");
  document.getElementById("roleAdminBtn").classList.toggle("active", role === "ADMIN");
  document.getElementById("adminInviteGroup").classList.toggle("hidden", role !== "ADMIN");
}

function toggleAuthMode(mode) {
  document.getElementById("loginForm").classList.toggle("hidden", mode !== "login");
  document.getElementById("registerForm").classList.toggle("hidden", mode !== "register");
  if (mode === "register") {
    document.getElementById("authTitle").textContent =
      authRole === "USER" ? "Register Branch Office" : "Register Admin Account";
  } else {
    setAuthRole(authRole);
  }
}

function togglePasswordVisibility(inputId, btn) {
  const input = document.getElementById(inputId);
  if (!input) return;
  const isHidden = input.type === "password";
  input.type = isHidden ? "text" : "password";
  btn.textContent = isHidden ? "🙈" : "👁";
}

async function handleLogin(e) {
  e.preventDefault();
  try {
    const res = await apiFetch("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({
        email: document.getElementById("loginEmail").value.trim(),
        password: document.getElementById("loginPassword").value,
        role: authRole
      })
    });
    const data = await res.json();
    localStorage.setItem("bo_token", data.token);
    localStorage.setItem("bo_role", data.role);
    showToast("Signed in successfully", "success");
    await bootApp();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function handleRegister(e) {
  e.preventDefault();
  try {
    const res = await apiFetch("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({
        full_name: document.getElementById("regName").value.trim(),
        bo_name: document.getElementById("regBoName").value.trim(),
        bo_code: document.getElementById("regBoCode").value.trim(),
        email: document.getElementById("regEmail").value.trim(),
        phone: document.getElementById("regPhone").value.trim(),
        initial_ob: parseFloat(document.getElementById("regInitialOb").value) || 0,
        password: document.getElementById("regPassword").value,
        role: authRole,
        invite_code: document.getElementById("regInviteCode").value.trim()
      })
    });
    const data = await res.json();
    localStorage.setItem("bo_token", data.token);
    localStorage.setItem("bo_role", data.role);
    showToast("BO Account created successfully!", "success");
    await bootApp();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function logout() {
  localStorage.removeItem("bo_token");
  localStorage.removeItem("bo_role");
  location.reload();
}

/* ==========================================================================
   4. WORKSPACE INITIALIZATION
   ========================================================================== */
async function bootApp() {
  const token = getToken();
  if (!token) return;

  try {
    const profRes = await apiFetch("/api/profile");
    currentUserProfile = await profRes.json();

    document.getElementById("authSection").classList.add("hidden");
    document.getElementById("navUserControls").classList.remove("hidden");

    const initials = getInitials(currentUserProfile.full_name);
    document.getElementById("navAvatarInitials").textContent = initials;
    document.getElementById("navProfileLabel").textContent = currentUserProfile.full_name;
    document.getElementById("navProfileSub").textContent =
      `${currentUserProfile.bo_name} (${currentUserProfile.bo_code})`;

    const currentMonthISO = new Date().toISOString().slice(0, 7);
    const picker = document.getElementById("monthlyExcelPicker");
    if (picker && !picker.value) picker.value = currentMonthISO;

    if (currentUserProfile.role === "ADMIN") {
      document.getElementById("adminWorkspace").classList.remove("hidden");
      await loadAdminUsers();
    } else {
      document.getElementById("userWorkspace").classList.remove("hidden");
      buildAccountingRows();
      buildStampTables();
      buildCashDenomTable();
      await initTodayWorkspace();
    }
  } catch (err) {
    logout();
  }
}

function buildAccountingRows() {
  document.getElementById("receiptsTbody").innerHTML = RECEIPT_HEADS.map((head, idx) => `
    <tr>
      <td>${head}</td>
      <td>
        <input type="number" step="0.01" min="0" data-rec-head="${head}" id="rec_${idx}"
          class="amount-input rec-input clear-zero" value="0" oninput="recalculateBO()" />
      </td>
    </tr>
  `).join("");

  document.getElementById("paymentsTbody").innerHTML = PAYMENT_HEADS.map((head, idx) => `
    <tr>
      <td>${head}</td>
      <td>
        <input type="number" step="0.01" min="0" data-pay-head="${head}" id="pay_${idx}"
          class="amount-input pay-input clear-zero" value="0" oninput="recalculateBO()" />
      </td>
    </tr>
  `).join("");
}

async function initTodayWorkspace() {
  const res = await apiFetch("/api/records/init-today");
  const data = await res.json();
  todayDateStr = data.today;
  document.getElementById("statementDateBadge").textContent = `Statement Date: ${todayDateStr}`;
  document.getElementById("inputOb").value = Number(data.opening_balance || 0).toFixed(2);

  if (data.temp_draft) {
    const d = data.temp_draft;
    document.querySelectorAll(".rec-input").forEach(inp => {
      const val = d.receipts_json?.[inp.dataset.recHead];
      if (val !== undefined && val !== null) inp.value = val;
    });
    document.querySelectorAll(".pay-input").forEach(inp => {
      const val = d.payments_json?.[inp.dataset.payHead];
      if (val !== undefined && val !== null) inp.value = val;
    });
    document.getElementById("inputActualCash").value = d.actual_cash ?? 0;
    document.getElementById("inputBodaBalance").value = d.boda_balance ?? 0;
    document.getElementById("inputRemarks").value = d.remarks || "";
  }

  if (data.last_stamp?.revenue) {
    populateStampRows("rev", data.last_stamp.revenue, Boolean(data.temp_draft));
  }
  if (data.last_stamp?.postage) {
    populateStampRows("pos", data.last_stamp.postage, Boolean(data.temp_draft));
  }

  recalculateBO();
  recalculateStamps();
}

function recalculateBO() {
  const ob = parseFloat(document.getElementById("inputOb").value) || 0;
  let totalRec = 0;
  document.querySelectorAll(".rec-input").forEach(inp => {
    totalRec += parseFloat(inp.value) || 0;
  });

  let totalPay = 0;
  document.querySelectorAll(".pay-input").forEach(inp => {
    totalPay += parseFloat(inp.value) || 0;
  });

  const cb = ob + totalRec - totalPay;
  const actualCash = parseFloat(document.getElementById("inputActualCash").value) || 0;
  const diff = actualCash - cb;

  document.getElementById("kpiOb").textContent = `₹${ob.toFixed(2)}`;
  document.getElementById("kpiReceipts").textContent = `₹${totalRec.toFixed(2)}`;
  document.getElementById("kpiPayments").textContent = `₹${totalPay.toFixed(2)}`;
  document.getElementById("kpiCb").textContent = `₹${cb.toFixed(2)}`;
  document.getElementById("totalReceiptsCell").textContent = `₹${totalRec.toFixed(2)}`;
  document.getElementById("totalPaymentsCell").textContent = `₹${totalPay.toFixed(2)}`;

  let status = "Tallied";
  let color = "var(--success)";
  let bg = "var(--success-bg)";
  if (Math.abs(diff) > 0.009) {
    status = diff > 0 ? "Excess Cash" : "Shortage";
    color = "var(--danger)";
    bg = "var(--danger-bg)";
  }
  const box = document.getElementById("tallyStatusBox");
  box.style.color = color;
  box.style.background = bg;
  box.textContent = `₹${diff.toFixed(2)} (${status})`;

  return { ob, totalRec, totalPay, cb, actualCash, diff, status };
}

async function saveDailyToTemp() {
  const calc = recalculateBO();
  const receipts_json = {};
  document.querySelectorAll(".rec-input").forEach(inp => {
    receipts_json[inp.dataset.recHead] = parseFloat(inp.value) || 0;
  });
  const payments_json = {};
  document.querySelectorAll(".pay-input").forEach(inp => {
    payments_json[inp.dataset.payHead] = parseFloat(inp.value) || 0;
  });

  try {
    const res = await apiFetch("/api/records", {
      method: "POST",
      body: JSON.stringify({
        statement_date: todayDateStr,
        opening_balance: calc.ob,
        receipts_json,
        payments_json,
        total_receipts: calc.totalRec,
        total_payments: calc.totalPay,
        calculated_cb: calc.cb,
        actual_cash: calc.actualCash,
        boda_balance: parseFloat(document.getElementById("inputBodaBalance").value) || 0,
        excess_shortage: calc.diff,
        tally_status: calc.status,
        remarks: document.getElementById("inputRemarks").value.trim()
      })
    });
    const data = await res.json();
    showToast(data.message, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==========================================================================
   5. STAMP STOCK REGISTER
   ========================================================================== */
function buildStampTables() {
  document.getElementById("revenueStampTbody").innerHTML = REVENUE_DENOMS.map(d => `
    <tr data-stamp-type="rev" data-denom="${d}">
      <td><b>₹${d}</b></td>
      <td><input type="number" min="0" class="amount-input st-open clear-zero" value="0" oninput="recalculateStamps()" /></td>
      <td><input type="number" min="0" class="amount-input st-recv clear-zero" value="0" oninput="recalculateStamps()" /></td>
      <td><input type="number" min="0" class="amount-input st-iss clear-zero" value="0" oninput="recalculateStamps()" /></td>
      <td class="text-right st-close">0</td>
      <td class="text-right st-cost">₹0.00</td>
    </tr>
  `).join("");

  document.getElementById("postageStampTbody").innerHTML = POSTAGE_DENOMS.map(d => `
    <tr data-stamp-type="pos" data-denom="${d}">
      <td><b>₹${d}</b></td>
      <td><input type="number" min="0" class="amount-input st-open clear-zero" value="0" oninput="recalculateStamps()" /></td>
      <td><input type="number" min="0" class="amount-input st-recv clear-zero" value="0" oninput="recalculateStamps()" /></td>
      <td><input type="number" min="0" class="amount-input st-iss clear-zero" value="0" oninput="recalculateStamps()" /></td>
      <td class="text-right st-close">0</td>
      <td class="text-right st-cost">₹0.00</td>
    </tr>
  `).join("");
}

function populateStampRows(prefix, items, isSameDayDraft) {
  items.forEach(item => {
    const row = document.querySelector(`tr[data-stamp-type="${prefix}"][data-denom="${item.denom}"]`);
    if (!row) return;
    if (isSameDayDraft) {
      row.querySelector(".st-open").value = item.open || 0;
      row.querySelector(".st-recv").value = item.recv || 0;
      row.querySelector(".st-iss").value = item.issued || 0;
    } else {
      row.querySelector(".st-open").value = item.close || 0;
    }
  });
}

function recalculateStamps() {
  let revTotal = 0;
  let posTotal = 0;
  const revItems = [];
  const posItems = [];

  document.querySelectorAll("tr[data-stamp-type]").forEach(row => {
    const type = row.dataset.stampType;
    const denom = parseFloat(row.dataset.denom);
    const open = parseInt(row.querySelector(".st-open").value) || 0;
    const recv = parseInt(row.querySelector(".st-recv").value) || 0;
    const issued = parseInt(row.querySelector(".st-iss").value) || 0;
    const close = Math.max(0, open + recv - issued);
    const cost = close * denom;

    row.querySelector(".st-close").textContent = close;
    row.querySelector(".st-cost").textContent = `₹${cost.toFixed(2)}`;

    const entry = { denom, open, recv, issued, close, cost };
    if (type === "rev") {
      revTotal += cost;
      revItems.push(entry);
    } else {
      posTotal += cost;
      posItems.push(entry);
    }
  });

  const grand = revTotal + posTotal;
  document.getElementById("revSubtotalBadge").textContent = `Subtotal: ₹${revTotal.toFixed(2)}`;
  document.getElementById("posSubtotalBadge").textContent = `Subtotal: ₹${posTotal.toFixed(2)}`;
  document.getElementById("grandStampCostDisplay").textContent = `₹${grand.toFixed(2)}`;

  return { revItems, posItems, revTotal, posTotal, grand };
}

async function saveStampsToTemp() {
  const st = recalculateStamps();
  try {
    const res = await apiFetch("/api/stamps", {
      method: "POST",
      body: JSON.stringify({
        stock_date: todayDateStr,
        revenue_items_json: st.revItems,
        postage_items_json: st.posItems,
        revenue_total_cost: st.revTotal,
        postage_total_cost: st.posTotal,
        grand_stamp_cost: st.grand
      })
    });
    const data = await res.json();
    showToast(data.message, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==========================================================================
   6. TABS, HISTORY & MONTHLY REGISTER
   ========================================================================== */
function switchUserTab(tab) {
  document.getElementById("tabDaily").classList.toggle("hidden", tab !== "daily");
  document.getElementById("tabStamp").classList.toggle("hidden", tab !== "stamp");
  document.getElementById("tabHistory").classList.toggle("hidden", tab !== "history");

  document.getElementById("tabBtnDaily").classList.toggle("active", tab === "daily");
  document.getElementById("tabBtnStamp").classList.toggle("active", tab === "stamp");
  document.getElementById("tabBtnHistory").classList.toggle("active", tab === "history");

  if (tab === "history") {
    loadMyDailyHistory();
  }
}

function switchHistorySubTab(sub) {
  document.getElementById("dailyHistoryContainer").classList.toggle("hidden", sub !== "daily");
  document.getElementById("monthlyReportContainer").classList.toggle("hidden", sub !== "monthly");

  document.getElementById("btnSubDaily").className = sub === "daily" ? "btn btn-primary btn-sm" : "btn btn-outline btn-sm";
  document.getElementById("btnSubMonthly").className = sub === "monthly" ? "btn btn-primary btn-sm" : "btn btn-outline btn-sm";

  if (sub === "daily") loadMyDailyHistory();
  if (sub === "monthly") loadMyMonthlyReports();
}

async function loadMyDailyHistory() {
  const res = await apiFetch("/api/records/my-history");
  const rows = await res.json();
  const tbody = document.getElementById("dailyHistoryTbody");
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="9" style="text-align:center; color:var(--muted);">No permanent records yet. Entries promote daily at 6:00 PM IST.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows.map(r => `
    <tr>
      <td><b>${r.date}</b></td>
      <td class="text-right">₹${r.opening_balance.toFixed(2)}</td>
      <td class="text-right text-green">₹${r.total_receipts.toFixed(2)}</td>
      <td class="text-right text-red">₹${r.total_payments.toFixed(2)}</td>
      <td class="text-right"><b>₹${r.calculated_cb.toFixed(2)}</b></td>
      <td class="text-right">₹${r.actual_cash.toFixed(2)}</td>
      <td class="text-right">₹${r.stamp_total_cost.toFixed(2)}</td>
      <td><span class="badge ${r.tally_status === 'Tallied' ? 'badge-green' : 'badge-red'}">${r.tally_status}</span></td>
      <td class="action-cell">
        <button type="button" class="btn btn-outline btn-sm" onclick="previewExcel(${r.id}, '${r.date}')">👁 Preview</button>
        <button type="button" class="btn btn-primary btn-sm" onclick="downloadExcel(${r.id}, '${r.date}')">⬇ .xlsx</button>
      </td>
    </tr>
  `).join("");
}

async function loadMyMonthlyReports() {
  const res = await apiFetch("/api/records/monthly-reports");
  const reports = await res.json();
  const tbody = document.getElementById("monthlyReportTbody");
  if (!reports.length) {
    tbody.innerHTML = `<tr><td colspan="9" style="text-align:center; color:var(--muted);">No monthly reports available yet (tallies permanent records from the 1st of the month up to yesterday).</td></tr>`;
    return;
  }
  tbody.innerHTML = reports.map(r => {
    const recBreakdown = Object.entries(r.head_wise_receipts || {})
      .filter(([_, v]) => v > 0)
      .map(([k, v]) => `${k}: ₹${Number(v).toFixed(2)}`)
      .join(" | ");
    const payBreakdown = Object.entries(r.head_wise_payments || {})
      .filter(([_, v]) => v > 0)
      .map(([k, v]) => `${k}: ₹${Number(v).toFixed(2)}`)
      .join(" | ");
    return `
      <tr>
        <td><b>${r.report_month}</b></td>
        <td>${r.period_start} to ${r.period_end}</td>
        <td>${r.days_submitted}</td>
        <td class="text-right">₹${r.month_opening_balance.toFixed(2)}</td>
        <td class="text-right text-green"><b>₹${r.total_receipts.toFixed(2)}</b></td>
        <td class="text-right text-red"><b>₹${r.total_payments.toFixed(2)}</b></td>
        <td class="text-right"><b>₹${r.month_closing_balance.toFixed(2)}</b></td>
        <td class="text-right">₹${r.total_stamp_closing_value.toFixed(2)}</td>
        <td style="font-size:12px;">
          <div><b>Receipts:</b> ${recBreakdown || "None"}</div>
          <div><b>Payments:</b> ${payBreakdown || "None"}</div>
        </td>
      </tr>
    `;
  }).join("");
}

async function downloadMonthlyRegister() {
  const val = document.getElementById("monthlyExcelPicker").value;
  if (!val) return showToast("Select a month first", "error");
  const [year, month] = val.split("-").map(Number);
  try {
    const res = await apiFetch(`/api/records/monthly/excel?year=${year}&month=${month}`);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `Monthly_BO_Register_${val}.xlsx`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function previewMonthlyRegister() {
  const val = document.getElementById("monthlyExcelPicker").value;
  if (!val) return showToast("Select a month first", "error");
  const [year, month] = val.split("-").map(Number);
  try {
    const res = await apiFetch(`/api/records/monthly/excel?year=${year}&month=${month}`);
    const arrayBuf = await res.arrayBuffer();
    const wb = XLSX.read(arrayBuf, { type: "array" });
    let html = "";
    wb.SheetNames.forEach(sheetName => {
      html += `<h4 style="margin:10px 0 6px; color:var(--primary);">${sheetName}</h4>`;
      html += XLSX.utils.sheet_to_html(wb.Sheets[sheetName]);
    });
    document.getElementById("excelPreviewTitle").textContent = `Monthly Register Preview — ${val}`;
    document.getElementById("excelPreviewContent").innerHTML = html;
    document.getElementById("excelPreviewModal").classList.add("open");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==========================================================================
   7. EXCEL DOWNLOAD & IN-BROWSER PREVIEW
   ========================================================================== */
async function downloadExcel(recordId, dateStr) {
  const res = await apiFetch(`/api/records/${recordId}/excel`);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `BO_Summary_${dateStr}.xlsx`;
  a.click();
  URL.revokeObjectURL(url);
}

async function previewExcel(recordId, dateStr) {
  const res = await apiFetch(`/api/records/${recordId}/excel`);
  const arrayBuf = await res.arrayBuffer();
  const wb = XLSX.read(arrayBuf, { type: "array" });

  let html = "";
  wb.SheetNames.forEach(sheetName => {
    html += `<h4 style="margin:12px 0 6px; color:var(--primary);">${sheetName}</h4>`;
    html += XLSX.utils.sheet_to_html(wb.Sheets[sheetName]);
  });

  document.getElementById("excelPreviewTitle").textContent = `Excel Preview — ${dateStr}`;
  document.getElementById("excelPreviewContent").innerHTML = html;
  document.getElementById("excelPreviewModal").classList.add("open");
}

/* ==========================================================================
   8. CASH COUNTER & ENHANCED PROFILE MODAL
   ========================================================================== */
function buildCashDenomTable() {
  document.getElementById("cashDenomTbody").innerHTML = CASH_DENOMS.map(d => `
    <tr>
      <td><b>₹${d}</b></td>
      <td><input type="number" min="0" data-cash-denom="${d}" class="amount-input cash-cnt clear-zero" value="0" oninput="recalcCashModal()" /></td>
      <td class="text-right cash-sub">₹0.00</td>
    </tr>
  `).join("");
}

function openCashModal() {
  document.getElementById("cashModal").classList.add("open");
}

function recalcCashModal() {
  let total = 0;
  document.querySelectorAll("#cashDenomTbody tr").forEach(tr => {
    const inp = tr.querySelector(".cash-cnt");
    const denom = parseFloat(inp.dataset.cashDenom);
    const cnt = parseInt(inp.value) || 0;
    const sub = denom * cnt;
    tr.querySelector(".cash-sub").textContent = `₹${sub.toFixed(2)}`;
    total += sub;
  });
  document.getElementById("cashModalTotal").textContent = `₹${total.toFixed(2)}`;
  return total;
}

function applyCashCount() {
  const total = recalcCashModal();
  document.getElementById("inputActualCash").value = total.toFixed(2);
  recalculateBO();
  closeModal("cashModal");
  showToast(`Applied ₹${total.toFixed(2)} physical cash count`, "success");
}

function openProfileModal() {
  if (!currentUserProfile) return;
  document.getElementById("profAvatarLg").textContent = getInitials(currentUserProfile.full_name);
  document.getElementById("profRoleChip").textContent =
    currentUserProfile.role === "ADMIN" ? "ADMIN OVERSIGHT" : "BRANCH POSTMASTER";
  document.getElementById("profHeaderName").textContent = currentUserProfile.full_name;
  document.getElementById("profHeaderEmail").textContent = currentUserProfile.email;

  document.getElementById("profName").value = currentUserProfile.full_name;
  document.getElementById("profBoName").value = currentUserProfile.bo_name;
  document.getElementById("profBoCode").value = currentUserProfile.bo_code;
  document.getElementById("profPhone").value = currentUserProfile.phone;
  document.getElementById("profEmailReadonly").value = currentUserProfile.email;
  document.getElementById("profInitialOb").value = currentUserProfile.initial_ob;
  document.getElementById("profileModal").classList.add("open");
}

async function saveProfile(e) {
  e.preventDefault();
  try {
    await apiFetch("/api/profile", {
      method: "PUT",
      body: JSON.stringify({
        full_name: document.getElementById("profName").value.trim(),
        bo_name: document.getElementById("profBoName").value.trim(),
        bo_code: document.getElementById("profBoCode").value.trim(),
        phone: document.getElementById("profPhone").value.trim(),
        initial_ob: parseFloat(document.getElementById("profInitialOb").value) || 0
      })
    });
    closeModal("profileModal");
    showToast("Profile updated successfully!", "success");
    await bootApp();
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==========================================================================
   9. ADMIN OVERSIGHT
   ========================================================================== */
async function loadAdminUsers() {
  const res = await apiFetch("/api/admin/users");
  const users = await res.json();
  document.getElementById("adminUsersTbody").innerHTML = users.map(u => {
    let statusBadge = `<span class="badge badge-red">Pending Today</span>`;
    if (u.submitted_today) statusBadge = `<span class="badge badge-green">Finalized (Permanent)</span>`;
    else if (u.in_temp_staging) statusBadge = `<span class="badge badge-amber">In Temp Staging (6 PM Queue)</span>`;

    return `
      <tr>
        <td><b>${u.full_name}</b></td>
        <td>${u.bo_name}</td>
        <td>${u.bo_code}</td>
        <td>${u.email}<br/><small style="color:var(--muted);">${u.phone}</small></td>
        <td>${statusBadge}</td>
        <td><button type="button" class="btn btn-primary btn-sm" onclick="viewAdminUserHistory(${u.id})">View History</button></td>
      </tr>
    `;
  }).join("");
}

async function viewAdminUserHistory(userId) {
  selectedAdminTargetUser = userId;
  const picker = document.getElementById("adminMonthlyPicker");
  if (picker && !picker.value) picker.value = new Date().toISOString().slice(0, 7);

  const res = await apiFetch(`/api/admin/users/${userId}/history`);
  const data = await res.json();
  document.getElementById("adminDrilldownTitle").textContent =
    `Records — ${data.user.full_name} (${data.user.bo_name} / ${data.user.bo_code})`;
  document.getElementById("adminDrilldownTbody").innerHTML = data.records.map(r => `
    <tr>
      <td><b>${r.date}</b></td>
      <td class="text-right">₹${r.opening_balance.toFixed(2)}</td>
      <td class="text-right text-green">₹${r.total_receipts.toFixed(2)}</td>
      <td class="text-right text-red">₹${r.total_payments.toFixed(2)}</td>
      <td class="text-right"><b>₹${r.calculated_cb.toFixed(2)}</b></td>
      <td class="text-right">₹${r.stamp_total_cost.toFixed(2)}</td>
      <td><span class="badge ${r.tally_status === 'Tallied' ? 'badge-green' : 'badge-red'}">${r.tally_status}</span></td>
      <td class="action-cell">
        <button type="button" class="btn btn-outline btn-sm" onclick="previewExcel(${r.id}, '${r.date}')">👁 Preview</button>
        <button type="button" class="btn btn-primary btn-sm" onclick="downloadExcel(${r.id}, '${r.date}')">⬇ .xlsx</button>
      </td>
    </tr>
  `).join("");
  document.getElementById("adminDrilldownCard").classList.remove("hidden");
}

async function downloadAdminUserMonthlyExcel() {
  if (!selectedAdminTargetUser) return;
  const val = document.getElementById("adminMonthlyPicker").value;
  if (!val) return showToast("Select a month first", "error");
  const [year, month] = val.split("-").map(Number);
  try {
    const res = await apiFetch(`/api/records/monthly/excel?year=${year}&month=${month}&target_user_id=${selectedAdminTargetUser}`);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `BO_Monthly_Register_${val}.xlsx`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    showToast(err.message, "error");
  }
}

function closeModal(id) {
  document.getElementById(id).classList.remove("open");
}

function backdropClose(e, id) {
  if (e.target.id === id) closeModal(id);
}

window.addEventListener("DOMContentLoaded", bootApp);