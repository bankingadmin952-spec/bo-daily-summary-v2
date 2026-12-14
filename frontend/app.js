/* ==========================================================================
   Daily BO Summary v2.0 — Frontend Application Controller (Web + Android APK)
   ========================================================================== */

// Set your live Vercel deployment URL here so the Android APK connects to your cloud backend
const PRODUCTION_BACKEND_URL = "https://bo-daily-summary-v2.vercel.app";

const isNativeApp =
  window.location.protocol === "capacitor:" ||
  window.location.protocol === "file:" ||
  (window.location.hostname === "localhost" && window.location.port === "");

const API_BASE_URL = isNativeApp ? PRODUCTION_BACKEND_URL.replace(/\/$/, "") : "";

const RECEIPT_HEADS = [
  "Cash from AO",
  "Stamp Sale / Misc",
  "SB Deposit",
  "SSA Deposit",
  "SSA DF",
  "RD Deposit",
  "RD Default Fee",
  "RPLI",
  "PLI",
  "PLI DF",
  "TD",
  "IPPB / AEPS Deposit",
  "VPP / COD",
  "Speed Post / Regd",
  "EMO Receipt",
  "DLC (Digital Life Cert)"
];

const PAYMENT_HEADS = [
  "Cash Remittance to AO",
  "SB Withdrawal",
  "EMO Paid",
  "COD DIGI",
  "SPEED DIGI",
  "IPPB / AEPS Withdrawal",
  "Other Payments"
];

const DEFAULT_REVENUE_ITEMS = [
  { name: "Revenue Ticket (₹1)", denom: 1, open: 0, recv: 0, issued: 0, close: 0, cost: 0 }
];

const DEFAULT_POSTAGE_ITEMS = [
  { name: "Postage Stamp ₹1", denom: 1, open: 0, recv: 0, issued: 0, close: 0, cost: 0 },
  { name: "Postage Stamp ₹2", denom: 2, open: 0, recv: 0, issued: 0, close: 0, cost: 0 },
  { name: "Postage Stamp ₹5", denom: 5, open: 0, recv: 0, issued: 0, close: 0, cost: 0 },
  { name: "Postage Stamp ₹10", denom: 10, open: 0, recv: 0, issued: 0, close: 0, cost: 0 },
  { name: "Postage Stamp ₹20", denom: 20, open: 0, recv: 0, issued: 0, close: 0, cost: 0 },
  { name: "Postcard", denom: 0.5, open: 0, recv: 0, issued: 0, close: 0, cost: 0 },
  { name: "ILC (Inland Letter Card)", denom: 2.5, open: 0, recv: 0, issued: 0, close: 0, cost: 0 },
  { name: "Stationary", denom: 1, open: 0, recv: 0, issued: 0, close: 0, cost: 0 },
  { name: "Envelop", denom: 5, open: 0, recv: 0, issued: 0, close: 0, cost: 0 },
  { name: "Others", denom: 1, open: 0, recv: 0, issued: 0, close: 0, cost: 0 }
];

const CASH_DENOMS = [500, 200, 100, 50, 20, 10, 5, 2, 1];

let authRole = "USER";
let currentUserProfile = null;
let selectedDateStr = "";
let selectedAdminTargetUser = null;
let revenueRows = JSON.parse(JSON.stringify(DEFAULT_REVENUE_ITEMS));
let postageRows = JSON.parse(JSON.stringify(DEFAULT_POSTAGE_ITEMS));

/* ==========================================================================
1. AUTO-CLEAR '0' ON TOUCH/FOCUS & PREVENT WHEEL SCROLL ACCIDENTS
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

document.addEventListener("wheel", () => {
  if (document.activeElement && document.activeElement.type === "number") {
    document.activeElement.blur();
  }
}, { passive: true });

/* ==========================================================================
2. TOAST NOTIFICATIONS & API HELPER (WEB + APK COMPATIBLE)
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
  const fullUrl = url.startsWith("http") ? url : `${API_BASE_URL}${url}`;
  const res = await fetch(fullUrl, { ...options, headers });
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
3. AUTHENTICATION, FORGOT PASSWORD OTP & 1ST-OF-MONTH REGISTRATION BASELINE
   ========================================================================== */
function buildRegistrationStampGrid() {
  const grid = document.getElementById("regStampInputsGrid");
  if (!grid) return;
  const items = [
    { label: "Revenue Ticket (₹1)", denom: 1, group: "revenue" },
    { label: "Postage Stamp ₹1", denom: 1, group: "postage" },
    { label: "Postage Stamp ₹2", denom: 2, group: "postage" },
    { label: "Postage Stamp ₹5", denom: 5, group: "postage" },
    { label: "Postage Stamp ₹10", denom: 10, group: "postage" },
    { label: "Postage Stamp ₹20", denom: 20, group: "postage" },
    { label: "Postcard", denom: 0.5, group: "postage" },
    { label: "ILC (Inland Letter Card)", denom: 2.5, group: "postage" },
    { label: "Stationary", denom: 1, group: "postage" },
    { label: "Envelop", denom: 5, group: "postage" },
    { label: "Others", denom: 1, group: "postage" }
  ];
  grid.innerHTML = items.map(item => `
    <div class="reg-stamp-item">
      <label>${item.label}</label>
      <input type="number" min="0" value="0" class="amount-input clear-zero"
        data-reg-stamp-label="${item.label}"
        data-reg-stamp-denom="${item.denom}"
        data-reg-stamp-group="${item.group}" />
    </div>
  `).join("");
}

function setAuthRole(role) {
  authRole = role;
  const fpBox = document.getElementById("forgotPasswordBox");
  const isForgotOpen = fpBox && !fpBox.classList.contains("hidden");

  if (isForgotOpen) {
    document.getElementById("authTitle").textContent = "Reset Portal Password";
    document.getElementById("authSubtitle").textContent =
      "Verify your email address with a 6-digit OTP to set a new password.";
    const fpRoleSelect = document.getElementById("fpRole");
    if (fpRoleSelect) fpRoleSelect.value = role;
  } else {
    document.getElementById("authTitle").textContent =
      role === "USER" ? "BPM Portal Login" : "Admin Oversight Login";
    document.getElementById("authSubtitle").textContent =
      role === "USER"
        ? "Sign in to record daily receipts, payments, cash tally, and stamp stock."
        : "Sign in to monitor Branch Office submissions and monthly registers.";
  }

  document.getElementById("roleUserBtn").classList.toggle("active", role === "USER");
  document.getElementById("roleAdminBtn").classList.toggle("active", role === "ADMIN");
  document.getElementById("adminInviteGroup").classList.toggle("hidden", role !== "ADMIN");
  document.getElementById("regFirstMonthBlock").classList.toggle("hidden", role === "ADMIN");
}

function toggleAuthMode(mode) {
  const fpBox = document.getElementById("forgotPasswordBox");
  if (fpBox) fpBox.classList.add("hidden");
  const showForgotBtn = document.getElementById("showForgotPwdBtn");
  if (showForgotBtn) showForgotBtn.classList.remove("hidden");

  document.getElementById("loginForm").classList.toggle("hidden", mode !== "login");
  document.getElementById("registerForm").classList.toggle("hidden", mode !== "register");
  if (mode === "register") {
    document.getElementById("authTitle").textContent =
      authRole === "USER" ? "Register Branch Office" : "Register Admin Account";
  } else {
    setAuthRole(authRole);
  }
}

function toggleForgotPassword(show) {
  const loginForm = document.getElementById("loginForm");
  const registerForm = document.getElementById("registerForm");
  const fpBox = document.getElementById("forgotPasswordBox");
  const showBtn = document.getElementById("showForgotPwdBtn");
  if (!fpBox) return;

  if (show) {
    if (loginForm) loginForm.classList.add("hidden");
    if (registerForm) registerForm.classList.add("hidden");
    if (showBtn) showBtn.classList.add("hidden");
    fpBox.classList.remove("hidden");

    document.getElementById("authTitle").textContent = "Reset Portal Password";
    document.getElementById("authSubtitle").textContent =
      "Verify your email address with a 6-digit OTP to set a new password.";

    const fpRoleSelect = document.getElementById("fpRole");
    if (fpRoleSelect) fpRoleSelect.value = authRole;

    const loginEmail = document.getElementById("loginEmail")?.value?.trim();
    if (loginEmail && document.getElementById("fpEmail")) {
      document.getElementById("fpEmail").value = loginEmail;
    }
  } else {
    fpBox.classList.add("hidden");
    if (loginForm) loginForm.classList.remove("hidden");
    if (showBtn) showBtn.classList.remove("hidden");
    setAuthRole(authRole);
  }
}

async function handleSendResetOtp() {
  const email = document.getElementById("fpEmail")?.value.trim();
  const role = document.getElementById("fpRole")?.value || authRole;
  if (!email) {
    showToast("Please enter your registered email address.", "error");
    return;
  }

  const btn = document.getElementById("sendOtpBtn");
  btn.disabled = true;
  btn.textContent = "Sending...";

  try {
    const res = await apiFetch("/api/auth/forgot-password", {
      method: "POST",
      body: JSON.stringify({ email, role })
    });
    const data = await res.json();
    showToast(data.message || "6-digit OTP sent to your email!", "success");
    document.getElementById("fpOtpStep")?.classList.remove("hidden");
    btn.textContent = "Resend OTP";
  } catch (err) {
    showToast(err.message, "error");
    btn.textContent = "Send OTP";
  } finally {
    btn.disabled = false;
  }
}

async function handleConfirmPasswordReset() {
  const email = document.getElementById("fpEmail")?.value.trim();
  const role = document.getElementById("fpRole")?.value || authRole;
  const otp = document.getElementById("fpOtp")?.value.trim();
  const newPassword = document.getElementById("fpNewPassword")?.value || "";

  if (!email) {
    showToast("Please enter your registered email address.", "error");
    return;
  }
  if (!otp || otp.length !== 6) {
    showToast("Please enter the 6-digit OTP sent to your email.", "error");
    return;
  }
  if (newPassword.length < 6) {
    showToast("New password must be at least 6 characters.", "error");
    return;
  }

  const btn = document.getElementById("confirmResetBtn");
  btn.disabled = true;
  btn.textContent = "Verifying...";

  try {
    const res = await apiFetch("/api/auth/reset-password", {
      method: "POST",
      body: JSON.stringify({
        email,
        role,
        otp,
        new_password: newPassword
      })
    });
    const data = await res.json();
    showToast(data.message || "Password reset successful!", "success");

    document.getElementById("fpOtp").value = "";
    document.getElementById("fpNewPassword").value = "";
    document.getElementById("fpOtpStep")?.classList.add("hidden");
    const sendBtn = document.getElementById("sendOtpBtn");
    if (sendBtn) sendBtn.textContent = "Send OTP";

    setAuthRole(role);
    toggleForgotPassword(false);

    if (document.getElementById("loginEmail")) {
      document.getElementById("loginEmail").value = email;
    }
    if (document.getElementById("loginPassword")) {
      document.getElementById("loginPassword").value = "";
      document.getElementById("loginPassword").focus();
    }
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Verify OTP & Reset Password →";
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
  const revList = [];
  const posList = [];
  document.querySelectorAll("[data-reg-stamp-label]").forEach(inp => {
    const qty = parseInt(inp.value, 10) || 0;
    const denom = parseFloat(inp.dataset.regStampDenom);
    const name = inp.dataset.regStampLabel;
    const entry = {
      name,
      denom,
      open: qty,
      recv: 0,
      issued: 0,
      close: qty,
      cost: +(qty * denom).toFixed(2)
    };
    if (inp.dataset.regStampGroup === "revenue") revList.push(entry);
    else posList.push(entry);
  });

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
        initial_stamps_json: { revenue: revList, postage: posList },
        password: document.getElementById("regPassword").value,
        role: authRole,
        invite_code: document.getElementById("regInviteCode").value.trim()
      })
    });
    const data = await res.json();
    localStorage.setItem("bo_token", data.token);
    localStorage.setItem("bo_role", data.role);
    showToast("BO Account created with 1st-of-month baseline!", "success");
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
4. WORKSPACE INITIALIZATION & CALENDAR DATE PULL (PERMANENT -> TEMP)
   ========================================================================== */
async function bootApp() {
  buildRegistrationStampGrid();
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
      buildCashDenomTable();
      const initRes = await apiFetch("/api/records/init-today");
      const initData = await initRes.json();
      applyLoadedDatePayload(initData);
    }
  } catch (err) {
    logout();
  }
}

function buildAccountingRows() {
  const obRowHtml = `
    <tr class="ob-row">
      <td>Opening Balance (OB — Editable)</td>
      <td>
        <input type="number" step="0.01" id="inputOb"
          class="amount-input clear-zero" value="0" oninput="recalculateBO()" />
      </td>
    </tr>
  `;

  const receiptRowsHtml = RECEIPT_HEADS.map((head, idx) => `
    <tr>
      <td>${head}</td>
      <td>
        <input type="number" step="0.01" min="0" data-rec-head="${head}" id="rec_${idx}"
          class="amount-input rec-input clear-zero" value="0" oninput="recalculateBO()" />
      </td>
    </tr>
  `).join("");

  document.getElementById("receiptsTbody").innerHTML = obRowHtml + receiptRowsHtml;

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

async function loadForSelectedDate(dateStr) {
  if (!dateStr) return;
  try {
    const res = await apiFetch(`/api/records/by-date?target_date=${dateStr}`);
    const data = await res.json();
    applyLoadedDatePayload(data);
    if (data.source_type === "permanent") {
      showToast(`Retrieved pre-stored record for ${dateStr} into Temp Table`, "info");
    }
  } catch (err) {
    showToast(err.message, "error");
  }
}

function applyLoadedDatePayload(data) {
  selectedDateStr = data.date;
  const datePicker = document.getElementById("statementDatePicker");
  if (datePicker) datePicker.value = selectedDateStr;

  const badge = document.getElementById("dateSourceBadge");
  if (badge) {
    if (data.source_type === "permanent") {
      badge.textContent = "Loaded from Permanent Table into Temp";
      badge.className = "badge badge-green";
    } else if (data.source_type === "temp") {
      badge.textContent = "Temp Table Draft (6:00 PM Auto-Commit)";
      badge.className = "badge badge-amber";
    } else {
      badge.textContent = "New Date Entry (Temp Table)";
      badge.className = "badge badge-blue";
    }
  }

  document.getElementById("inputOb").value = Number(data.opening_balance || 0).toFixed(2);

  document.querySelectorAll(".rec-input").forEach(inp => (inp.value = 0));
  document.querySelectorAll(".pay-input").forEach(inp => (inp.value = 0));
  document.getElementById("inputActualCash").value = 0;
  document.getElementById("inputBodaBalance").value = 0;
  document.getElementById("inputRemarks").value = "";

  if (data.draft) {
    const d = data.draft;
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

  const carryForward = data.stamp?.mode === "carry_forward" || data.stamp?.mode === "empty";
  revenueRows = mergeStampItems(DEFAULT_REVENUE_ITEMS, data.stamp?.revenue, carryForward);
  postageRows = mergeStampItems(DEFAULT_POSTAGE_ITEMS, data.stamp?.postage, carryForward);
  renderStampTables();
  recalculateBO();
}

function recalculateBO() {
  const ob = parseFloat(document.getElementById("inputOb").value) || 0;
  let pureReceipts = 0;
  document.querySelectorAll(".rec-input").forEach(inp => {
    pureReceipts += parseFloat(inp.value) || 0;
  });

  const totalRecInclOb = +(ob + pureReceipts).toFixed(2);

  let totalPay = 0;
  document.querySelectorAll(".pay-input").forEach(inp => {
    totalPay += parseFloat(inp.value) || 0;
  });
  totalPay = +totalPay.toFixed(2);

  const cb = +(totalRecInclOb - totalPay).toFixed(2);
  const actualCash = parseFloat(document.getElementById("inputActualCash").value) || 0;
  const diff = +(actualCash - cb).toFixed(2);

  document.getElementById("kpiOb").textContent = `₹${ob.toFixed(2)}`;
  document.getElementById("kpiReceipts").textContent = `₹${totalRecInclOb.toFixed(2)}`;
  document.getElementById("kpiPayments").textContent = `₹${totalPay.toFixed(2)}`;
  document.getElementById("kpiCb").textContent = `₹${cb.toFixed(2)}`;
  document.getElementById("totalReceiptsCell").textContent = `₹${totalRecInclOb.toFixed(2)}`;
  document.getElementById("totalPaymentsCell").textContent = `₹${totalPay.toFixed(2)}`;
  document.getElementById("receiptBoxCb").textContent = `₹${cb.toFixed(2)}`;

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

  return { ob, totalRecInclOb, totalPay, cb, actualCash, diff, status };
}

async function saveDailyRecord(commitToPermanent = true) {
  const calc = recalculateBO();
  const st = recalculateStamps();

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
        statement_date: selectedDateStr,
        opening_balance: calc.ob,
        receipts_json,
        payments_json,
        total_receipts: calc.totalRecInclOb,
        total_payments: calc.totalPay,
        calculated_cb: calc.cb,
        actual_cash: calc.actualCash,
        boda_balance: parseFloat(document.getElementById("inputBodaBalance").value) || 0,
        excess_shortage: calc.diff,
        tally_status: calc.status,
        stamp_stock_json: { revenue: st.revItems, postage: st.posItems },
        stamp_total_count: st.grandQty,
        stamp_total_cost: st.grandCost,
        remarks: document.getElementById("inputRemarks").value.trim(),
        commit_to_permanent: commitToPermanent
      })
    });
    const data = await res.json();
    showToast(data.message, "success");
    if (commitToPermanent) {
      await loadForSelectedDate(selectedDateStr);
    }
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function sendEmailNow() {
  try {
    const res = await apiFetch(`/api/records/send-email-now?target_date=${selectedDateStr}`, {
      method: "POST"
    });
    const data = await res.json();
    showToast(data.message, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==========================================================================
5. STAMP STOCK & STATIONERY REGISTER
   ========================================================================== */
function mergeStampItems(defaults, savedList, carryForwardMode) {
  if (!savedList || !savedList.length) return JSON.parse(JSON.stringify(defaults));
  const byName = {};
  savedList.forEach(item => {
    const key = (item.name || `₹${item.denom}`).toLowerCase();
    byName[key] = item;
  });

  return defaults.map(def => {
    const match =
      byName[def.name.toLowerCase()] ||
      savedList.find(s => !s.name && Number(s.denom) === Number(def.denom));
    if (!match) return { ...def };

    if (carryForwardMode) {
      const openQty = parseInt(match.close, 10) || 0;
      const rate = Number(match.denom || def.denom);
      return {
        name: def.name,
        denom: rate,
        open: openQty,
        recv: 0,
        issued: 0,
        close: openQty,
        cost: +(openQty * rate).toFixed(2)
      };
    }

    const rate = Number(match.denom || def.denom);
    const openQty = parseInt(match.open, 10) || 0;
    const recvQty = parseInt(match.recv, 10) || 0;
    const issQty = parseInt(match.issued, 10) || 0;
    const closeQty = Math.max(0, openQty + recvQty - issQty);
    return {
      name: def.name,
      denom: rate,
      open: openQty,
      recv: recvQty,
      issued: issQty,
      close: closeQty,
      cost: +(closeQty * rate).toFixed(2)
    };
  });
}

function renderStampTables() {
  const buildRows = (rows, group) =>
    rows
      .map(
        (item, idx) => `
      <tr>
        <td><b>${item.name}</b></td>
        <td>
          <input type="number" step="0.01" min="0" class="amount-input"
            value="${item.denom}" onchange="updateStampField('${group}', ${idx}, 'denom', this.value)" />
        </td>
        <td>
          <input type="number" min="0" class="amount-input clear-zero"
            value="${item.open}" oninput="updateStampField('${group}', ${idx}, 'open', this.value)" />
        </td>
        <td>
          <input type="number" min="0" class="amount-input clear-zero" style="background:#f0fdf4;"
            value="${item.recv}" oninput="updateStampField('${group}', ${idx}, 'recv', this.value)" />
        </td>
        <td>
          <input type="number" min="0" class="amount-input clear-zero" style="background:#fef2f2;"
            value="${item.issued}" oninput="updateStampField('${group}', ${idx}, 'issued', this.value)" />
        </td>
        <td class="text-right"><strong id="${group}_close_${idx}">${item.close}</strong></td>
        <td class="text-right"><strong id="${group}_cost_${idx}">₹${Number(item.cost).toFixed(2)}</strong></td>
      </tr>
    `
      )
      .join("");

  document.getElementById("revenueStampTbody").innerHTML = buildRows(revenueRows, "rev");
  document.getElementById("postageStampTbody").innerHTML = buildRows(postageRows, "pos");
  recalculateStamps();
}

function updateStampField(group, idx, field, rawVal) {
  const list = group === "rev" ? revenueRows : postageRows;
  const item = list[idx];
  if (field === "denom") item.denom = parseFloat(rawVal) || 0;
  else item[field] = parseInt(rawVal, 10) || 0;

  item.close = Math.max(0, (item.open || 0) + (item.recv || 0) - (item.issued || 0));
  item.cost = +(item.close * (item.denom || 0)).toFixed(2);

  document.getElementById(`${group}_close_${idx}`).textContent = item.close;
  document.getElementById(`${group}_cost_${idx}`).textContent = `₹${item.cost.toFixed(2)}`;
  recalculateStamps();
}

function recalculateStamps() {
  const revQty = revenueRows.reduce((s, r) => s + (r.close || 0), 0);
  const revCost = +revenueRows.reduce((s, r) => s + (r.cost || 0), 0).toFixed(2);
  const posQty = postageRows.reduce((s, r) => s + (r.close || 0), 0);
  const posCost = +postageRows.reduce((s, r) => s + (r.cost || 0), 0).toFixed(2);

  const grandQty = revQty + posQty;
  const grandCost = +(revCost + posCost).toFixed(2);

  document.getElementById("revCountBadge").textContent = `Count: ${revQty} pcs`;
  document.getElementById("revSubtotalBadge").textContent = `Value: ₹${revCost.toFixed(2)}`;
  document.getElementById("posCountBadge").textContent = `Count: ${posQty} pcs`;
  document.getElementById("posSubtotalBadge").textContent = `Value: ₹${posCost.toFixed(2)}`;
  document.getElementById("grandStampCountDisplay").textContent = `${grandQty} pcs`;
  document.getElementById("grandStampCostDisplay").textContent = `₹${grandCost.toFixed(2)}`;

  document.getElementById("kpiStampSummary").textContent = `Stamps: ${grandQty} pcs (₹${grandCost.toFixed(2)})`;
  document.getElementById("receiptBoxRevStamp").textContent = `${revQty} pcs (₹${revCost.toFixed(2)})`;
  document.getElementById("receiptBoxPosStamp").textContent = `${posQty} pcs (₹${posCost.toFixed(2)})`;
  document.getElementById("receiptBoxGrandStamp").textContent = `${grandQty} pcs — ₹${grandCost.toFixed(2)}`;

  return {
    revItems: revenueRows,
    posItems: postageRows,
    revQty,
    posQty,
    grandQty,
    revTotal: revCost,
    posTotal: posCost,
    grandCost
  };
}

async function saveStampsToTemp() {
  const st = recalculateStamps();
  try {
    const res = await apiFetch("/api/stamps", {
      method: "POST",
      body: JSON.stringify({
        stock_date: selectedDateStr,
        revenue_items_json: st.revItems,
        postage_items_json: st.posItems,
        revenue_total_cost: st.revTotal,
        postage_total_cost: st.posTotal,
        grand_stamp_cost: st.grandCost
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
    tbody.innerHTML = `<tr><td colspan="8" style="text-align:center; color:var(--muted);">No permanent records yet. Press "Update / Submit to Permanent" or wait for 6:00 PM auto-promotion.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows
    .map(
      r => `
    <tr>
      <td><b>${r.date}</b></td>
      <td class="text-right">₹${Number(r.opening_balance).toFixed(2)}</td>
      <td class="text-right text-green">₹${Number(r.total_receipts).toFixed(2)}</td>
      <td class="text-right text-red">₹${Number(r.total_payments).toFixed(2)}</td>
      <td class="text-right"><b>₹${Number(r.calculated_cb).toFixed(2)}</b></td>
      <td class="text-right">${r.stamp_total_count ?? 0} pcs (₹${Number(r.stamp_total_cost || 0).toFixed(2)})</td>
      <td><span class="badge ${r.tally_status === "Tallied" ? "badge-green" : "badge-red"}">${r.tally_status}</span></td>
      <td class="action-cell">
        <button type="button" class="btn btn-outline btn-sm" onclick="switchUserTab('daily'); loadForSelectedDate('${r.date}')">✎ Edit</button>
        <button type="button" class="btn btn-outline btn-sm" onclick="previewExcel(${r.id}, '${r.date}')">👁 Preview</button>
        <button type="button" class="btn btn-primary btn-sm" onclick="downloadExcel(${r.id}, '${r.date}')">⬇ .xlsx</button>
      </td>
    </tr>
  `
    )
    .join("");
}

async function loadMyMonthlyReports() {
  const res = await apiFetch("/api/records/monthly-reports");
  const reports = await res.json();
  const tbody = document.getElementById("monthlyReportTbody");
  if (!reports.length) {
    tbody.innerHTML = `<tr><td colspan="9" style="text-align:center; color:var(--muted);">No monthly reports available yet (tallies permanent records from the 1st of the month up to yesterday).</td></tr>`;
    return;
  }
  tbody.innerHTML = reports
    .map(r => {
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
        <td class="text-right">₹${Number(r.month_opening_balance).toFixed(2)}</td>
        <td class="text-right text-green"><b>₹${Number(r.total_receipts).toFixed(2)}</b></td>
        <td class="text-right text-red"><b>₹${Number(r.total_payments).toFixed(2)}</b></td>
        <td class="text-right"><b>₹${Number(r.month_closing_balance).toFixed(2)}</b></td>
        <td class="text-right">₹${Number(r.total_stamp_closing_value).toFixed(2)}</td>
        <td style="font-size:12px;">
          <div><b>Receipts:</b> ${recBreakdown || "None"}</div>
          <div><b>Payments:</b> ${payBreakdown || "None"}</div>
        </td>
      </tr>
    `;
    })
    .join("");
}

function triggerBlobDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function downloadMonthlyRegister() {
  const val = document.getElementById("monthlyExcelPicker").value;
  if (!val) return showToast("Select a month first", "error");
  const [year, month] = val.split("-").map(Number);
  try {
    const res = await apiFetch(`/api/records/monthly/excel?year=${year}&month=${month}`);
    const blob = await res.blob();
    triggerBlobDownload(blob, `Monthly_BO_Register_${val}.xlsx`);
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
  try {
    const res = await apiFetch(`/api/records/${recordId}/excel`);
    const blob = await res.blob();
    triggerBlobDownload(blob, `BO_Summary_${dateStr}.xlsx`);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function previewExcel(recordId, dateStr) {
  try {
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
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* ==========================================================================
8. CASH COUNTER & ENHANCED PROFILE MODAL
   ========================================================================== */
function buildCashDenomTable() {
  document.getElementById("cashDenomTbody").innerHTML = CASH_DENOMS.map(
    d => `
    <tr>
      <td><b>₹${d}</b></td>
      <td><input type="number" min="0" data-cash-denom="${d}" class="amount-input cash-cnt clear-zero" value="0" oninput="recalcCashModal()" /></td>
      <td class="text-right cash-sub">₹0.00</td>
    </tr>
  `
  ).join("");
}

function openCashModal() {
  document.getElementById("cashModal").classList.add("open");
}

function recalcCashModal() {
  let total = 0;
  document.querySelectorAll("#cashDenomTbody tr").forEach(tr => {
    const inp = tr.querySelector(".cash-cnt");
    const denom = parseFloat(inp.dataset.cashDenom);
    const cnt = parseInt(inp.value, 10) || 0;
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
  document.getElementById("adminUsersTbody").innerHTML = users
    .map(u => {
      let statusBadge = `<span class="badge badge-red">Pending Today</span>`;
      if (u.submitted_today) statusBadge = `<span class="badge badge-green">Finalized (Permanent)</span>`;
      else if (u.in_temp_staging) statusBadge = `<span class="badge badge-amber">In Temp Table (6 PM Queue)</span>`;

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
    })
    .join("");
}

async function viewAdminUserHistory(userId) {
  selectedAdminTargetUser = userId;
  const picker = document.getElementById("adminMonthlyPicker");
  if (picker && !picker.value) picker.value = new Date().toISOString().slice(0, 7);

  const res = await apiFetch(`/api/admin/users/${userId}/history`);
  const data = await res.json();
  document.getElementById("adminDrilldownTitle").textContent =
    `Records — ${data.user.full_name} (${data.user.bo_name} / ${data.user.bo_code})`;
  document.getElementById("adminDrilldownTbody").innerHTML = data.records
    .map(
      r => `
    <tr>
      <td><b>${r.date}</b></td>
      <td class="text-right">₹${Number(r.opening_balance).toFixed(2)}</td>
      <td class="text-right text-green">₹${Number(r.total_receipts).toFixed(2)}</td>
      <td class="text-right text-red">₹${Number(r.total_payments).toFixed(2)}</td>
      <td class="text-right"><b>₹${Number(r.calculated_cb).toFixed(2)}</b></td>
      <td class="text-right">${r.stamp_total_count ?? 0} pcs (₹${Number(r.stamp_total_cost || 0).toFixed(2)})</td>
      <td><span class="badge ${r.tally_status === "Tallied" ? "badge-green" : "badge-red"}">${r.tally_status}</span></td>
      <td class="action-cell">
        <button type="button" class="btn btn-outline btn-sm" onclick="previewExcel(${r.id}, '${r.date}')">👁 Preview</button>
        <button type="button" class="btn btn-primary btn-sm" onclick="downloadExcel(${r.id}, '${r.date}')">⬇ .xlsx</button>
      </td>
    </tr>
  `
    )
    .join("");
  document.getElementById("adminDrilldownCard").classList.remove("hidden");
}

async function downloadAdminUserMonthlyExcel() {
  if (!selectedAdminTargetUser) return;
  const val = document.getElementById("adminMonthlyPicker").value;
  if (!val) return showToast("Select a month first", "error");
  const [year, month] = val.split("-").map(Number);
  try {
    const res = await apiFetch(
      `/api/records/monthly/excel?year=${year}&month=${month}&target_user_id=${selectedAdminTargetUser}`
    );
    const blob = await res.blob();
    triggerBlobDownload(blob, `BO_Monthly_Register_${val}.xlsx`);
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
if ("serviceWorker" in navigator && !isNativeApp) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/frontend/sw.js", { scope: "/" }).catch(() => {});
  });
}