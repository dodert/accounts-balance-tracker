// The dialogs: update balances, milestones, account (with its balances and contributions), CSV and JSON import.
import { api, localDate } from "./api.js";
import { $, $$, esc } from "./dom.js";
import { amountText, changeCell, decimalMark, exactMoney, fmtDate, getDate, money, parseAmount, setDate, today } from "./format.js";
import { gainText } from "./charts.js";
import { refresh } from "./main.js";
import { markClean, openDialog } from "./modal.js";
import { ACCOUNT_TYPES, INVESTMENT_TYPES, contributionMissing, state } from "./state.js";

export function setError(el, err) {
  el.textContent = err ? err.message ?? String(err) : "";
  el.hidden = !err;
}

// The account dialog's errors. One from an "Add" row shows under that row (#237): the dialog's own error is at its
// end, out of sight on a phone, so Add looked dead.
function clearErrors() {
  setError($("#account-error"), null);
  for (const el of $$("#account-dlg .add-error")) el.remove();
}

function addError(button, err) {
  const row = button.closest(".row");
  let el = row.nextElementSibling;
  if (!el?.classList.contains("add-error")) {
    el = document.createElement("p");
    el.className = "error add-error";
    el.setAttribute("role", "alert");
    row.after(el);
  }
  setError(el, err);
  el.scrollIntoView({ block: "nearest" });
}

export async function openAccount(id) {
  const account = id === null ? null : state.accounts.find((a) => a.id === id);
  state.editing = account;
  const form = $("#account-form");
  form.reset();
  $("#account-dlg-title").textContent = account ? account.name : t("account.new");
  form.name.value = account?.name ?? "";
  form.institution.value = account?.institution ?? "";
  setDate(form.available_from, account?.available_from ?? "");
  form.available_from.placeholder = ""; // empty means available: no example date that looks like a value
  form.type.value = account?.type ?? "bank";
  form.currency.value = account?.currency ?? state.about?.default_currency ?? "EUR";
  form.notes.value = account?.notes ?? "";
  form.archived.checked = account?.archived ?? false;
  $("#account-delete").hidden = !account;
  $("#balances-section").hidden = !account;
  clearErrors();
  // The amounts show the decimal separator they take (#237): on a phone the keypad may offer the other one
  for (const id of ["#nb-amount", "#nc-amount", "#nm-amount", "#nr-amount"]) $(id).placeholder = amountText(0);
  if (account) {
    setDate($("#nb-date"), today());
    $("#nb-amount").value = "";
    $("#nb-note").value = "";
    setDate($("#nm-date"), today());
    $("#nm-amount").value = "";
    $("#nm-desc").value = "";
    setDate($("#nc-date"), today());
    $("#nc-amount").value = "";
    $("#nc-note").value = "";
    resetRecurringForm();
    renderMilestones();
    renderContributions();
    await loadBalances();
  }
  openDialog($("#account-dlg"));
}

// From an account's chart (#171): its dialog, scrolled to "add a balance", with the amount ready to type
export async function addBalanceFrom(id) {
  await openAccount(id);
  $("#balances-section").scrollIntoView({ block: "start" });
  $("#nb-amount").focus();
}

export async function loadBalances() {
  const account = state.editing;
  const balances = await api(`/api/accounts/${account.id}/balances`);
  // Newest first: the next row is the previous balance, the last row the first one
  const first = balances[balances.length - 1];
  // "Since the start", as on its chart (#179): with contributions, from the first one (with the gain setting, the
  // gain: the balance minus what was put in by then); without, from the first balance
  const mine = state.contributions.filter((c) => c.account_id === account.id); // oldest first
  const putIn = (day) => mine.filter((c) => c.date <= day).reduce((sum, c) => sum + c.amount, 0);
  const since = (b, i) => {
    if (!mine.length) return balances[i + 1] ? changeCell(b.amount, first.amount, account.currency, true) : "";
    const startDay = mine[0].date;
    if (b.date < startDay) return "";
    return state.trendMode === "value" ? changeCell(b.amount, putIn(startDay), account.currency, true) : changeCell(b.amount, putIn(b.date), account.currency, true);
  };
  $("#balances-table thead").hidden = !balances.length;
  $("#balances-table tbody").innerHTML = balances.length ? balances.map((b, i) => `
    <tr>
      <td>${esc(fmtDate(b.date))}</td>
      <td class="num">${esc(exactMoney(b.amount, account.currency))}</td>
      <td class="num">${balances[i + 1] ? changeCell(b.amount, balances[i + 1].amount, account.currency) : ""}</td>
      <td class="num">${since(b, i)}</td>
      <td class="note">${esc(b.note ?? "")}</td>
      <td class="actions"><button type="button" class="icon danger" data-delete="${b.id}" title="${esc(t("common.delete"))}" aria-label="${esc(t("common.delete"))}">✕</button></td>
    </tr>`).join("") : `<tr><td class="hint">${esc(t("account.no_balances"))}</td></tr>`;
}

// The account's milestones, newest first
export function renderMilestones() {
  const account = state.editing;
  const list = state.milestones.filter((m) => m.account_id === account.id).reverse();
  $("#milestones-table thead").hidden = !list.length;
  $("#milestones-table tbody").innerHTML = list.length ? list.map((m) => `
    <tr>
      <td>${esc(fmtDate(m.date))}</td>
      <td class="num">${esc(exactMoney(m.amount, account.currency))}</td>
      <td class="note">${esc(m.description)}</td>
      <td class="actions"><button type="button" class="icon danger" data-delete="${m.id}" title="${esc(t("common.delete"))}" aria-label="${esc(t("common.delete"))}">✕</button></td>
    </tr>`).join("") : `<tr><td class="hint">${esc(t("milestones.none"))}</td></tr>`;
}

// The account's contributions, newest first, each with what was contributed up to it. The section shows for
// investment-like accounts, and for any account that already has contributions.
export function renderContributions() {
  // Its latest balance, as loaded after the last change (state.editing is the account as the dialog opened)
  const account = state.accounts.find((a) => a.id === state.editing.id) ?? state.editing;
  const mine = state.contributions.filter((c) => c.account_id === account.id); // oldest first
  $("#contributions-section").hidden = !(INVESTMENT_TYPES.includes($("#account-type").value) || mine.length);
  let sum = 0;
  const rows = mine.map((c) => ({ ...c, total: (sum += c.amount) })).reverse();
  renderRecurring();
  $("#contributions-summary").innerHTML = mine.length && account.balance !== null
    ? `${esc(t("contributions.summary", { contributed: money(sum, account.currency), value: money(account.balance, account.currency) }))} · ${gainText(account.balance, sum, account.currency)}`
    : "";
  $("#contributions-table thead").hidden = !rows.length;
  $("#contributions-table tbody").innerHTML = rows.length ? rows.map((c) => `
    <tr>
      <td>${c.schedule_id ? `<span class="auto" title="${esc(t("contributions.automatic"))}" aria-label="${esc(t("contributions.automatic"))}">🔁</span> ` : ""}${esc(fmtDate(c.date))}</td>
      <td class="num">${esc(exactMoney(c.amount, account.currency))}</td>
      <td class="num">${esc(money(c.total, account.currency))}</td>
      <td class="note">${esc(c.note ?? "")}</td>
      <td class="actions">${c.schedule_id ? "" : `<button type="button" class="icon danger" data-delete="${c.id}" title="${esc(t("common.delete"))}" aria-label="${esc(t("common.delete"))}">✕</button>`}</td>
    </tr>`).join("") : `<tr><td class="hint">${esc(t("contributions.none"))}</td></tr>`;
  renderUncovered();
}

// --- Recurring contributions (#208): each makes contributions on its own, linked to it ---

// The name of a weekday, 1 = Monday ... 7 = Sunday (1 January 2024 was a Monday)
const weekdayName = (day) => new Intl.DateTimeFormat(fmtLocale(), { weekday: "long", timeZone: "UTC" }).format(new Date(Date.UTC(2024, 0, day)));

// How often and when, e.g. "Every month, day 5 · from 1 Jan 2026 until 31 Dec 2026"
function recurringText(s) {
  const when = s.frequency === "weekly" ? t("recurring.every_week", { day: weekdayName(s.day) }) : t(`recurring.every_${s.frequency}`, { day: s.day });
  const range = s.end ? t("recurring.range_until", { start: fmtDate(s.start), end: fmtDate(s.end) }) : t("recurring.range", { start: fmtDate(s.start) });
  return `${when} · ${range}`;
}

// The day list: weekdays for weekly, 1-31 otherwise (the last day of shorter months), keeping the chosen one if it fits
function fillRecurringDays(day) {
  const weekly = $("#nr-frequency").value === "weekly";
  const select = $("#nr-day");
  const options = weekly ? [1, 2, 3, 4, 5, 6, 7].map((d) => [d, weekdayName(d)]) : Array.from({ length: 31 }, (_, i) => [i + 1, String(i + 1)]);
  select.innerHTML = options.map(([value, label]) => `<option value="${value}">${esc(label)}</option>`).join("");
  select.value = String(day && day <= options.length ? day : options[0][0]);
  select.title = weekly ? "" : t("recurring.day_hint");
}

const isoWeekday = (iso) => ((new Date(`${iso}T00:00:00Z`).getUTCDay() + 6) % 7) + 1;

export function resetRecurringForm() {
  state.editingSchedule = null;
  $("#nr-amount").value = "";
  $("#nr-frequency").value = "monthly";
  fillRecurringDays(Number(today().slice(8)));
  setDate($("#nr-start"), today());
  setDate($("#nr-end"), "");
  $("#nr-end").placeholder = ""; // empty means no end: no example date that looks like a value
  $("#nr-note").value = "";
  $("#nr-save").textContent = t("account.add_balance");
  $("#nr-cancel").hidden = true;
  markClean($("#recurring-form"));
}

function editRecurring(s) {
  state.editingSchedule = s.id;
  $("#nr-amount").value = amountText(s.amount);
  $("#nr-frequency").value = s.frequency;
  fillRecurringDays(s.day);
  setDate($("#nr-start"), s.start);
  setDate($("#nr-end"), s.end ?? "");
  $("#nr-end").placeholder = "";
  $("#nr-note").value = s.note ?? "";
  $("#nr-save").textContent = t("common.save");
  $("#nr-cancel").hidden = false;
  $("#nr-amount").focus();
}

function renderRecurring() {
  const account = state.editing;
  const mine = state.schedules.filter((s) => s.account_id === account.id);
  $("#recurring-section").hidden = !(INVESTMENT_TYPES.includes($("#account-type").value) || mine.length);
  $("#manual-contributions-title").hidden = $("#recurring-section").hidden;
  $("#recurring-list").innerHTML = mine.map((s) => `
    <li><span class="auto" aria-hidden="true">🔁</span> <strong>${esc(exactMoney(s.amount, account.currency))}</strong> <span>${esc(recurringText(s))}</span>${s.note ? ` <span class="note">· ${esc(s.note)}</span>` : ""}
      <span class="actions"><button type="button" class="icon" data-edit="${s.id}" title="${esc(t("recurring.edit"))}" aria-label="${esc(t("recurring.edit"))}">✎</button><button type="button" class="icon danger" data-delete="${s.id}" title="${esc(t("common.delete"))}" aria-label="${esc(t("common.delete"))}">✕</button></span></li>`).join("");
}

// A contribution missing (#153): the account's warning, and the one under a new balance dated before any contribution
export function renderUncovered() {
  const account = state.accounts.find((a) => a.id === state.editing?.id);
  const from = account?.uncovered_from ?? null;
  $("#uncovered-warning").hidden = !from;
  $("#uncovered-text").textContent = from ? t("account.uncovered", { date: fmtDate(from) }) : "";
  checkNewBalance();
}

const safeDate = (input) => { try { return getDate(input); } catch { return null; } };

export function checkNewBalance() {
  if (!state.editing) return;
  const form = $("#account-form");
  $("#nb-warning").hidden = !contributionMissing(state.editing.id, form.type.value, safeDate($("#nb-date")), form.available_from.value.trim());
}

// In "Update balances": a warning on the investment-like accounts with no contribution by the date chosen
export function checkUpdateRows() {
  const day = safeDate($("#update-form").date);
  $$("#update-rows .u-warn").forEach((el) => {
    const account = state.accounts.find((a) => a.id === Number(el.dataset.id));
    el.hidden = !contributionMissing(account.id, account.type, day, account.available_from);
  });
}

// In "Update balances": whether the amount typed in a row can be read; if not, the row says why (#237)
function checkUpdateAmount(input) {
  const note = input.closest(".update-row").querySelector(".u-error");
  let error = null;
  try {
    parseAmount(input.value);
  } catch (err) {
    error = err.message;
  }
  if (error) input.setAttribute("aria-invalid", "true");
  else input.removeAttribute("aria-invalid");
  note.textContent = error ?? "";
  note.hidden = !error;
  if (!$$("#update-rows input[aria-invalid]").length) setError($("#update-error"), null);
  return !error;
}

// What an import did not add because it was already there (the answer lists the first ones)
export function duplicateLines(r) {
  if (!r.duplicates_count) return [];
  const more = r.duplicates_count - r.duplicates.length;
  return [t("import.duplicates", { n: r.duplicates_count }), ...r.duplicates.map((d) => `  ${d}`),
    ...(more > 0 ? [t("import.more", { n: more })] : [])];
}

export function initDialogs() {
  // Update balances
  $("#update-btn").addEventListener("click", () => {
    const active = state.accounts.filter((a) => !a.archived);
    if (!active.length) { openAccount(null); return; }
    const form = $("#update-form");
    setDate(form.date, today());
    // Sorted by institution, then by name, with a heading per institution (accounts without one last)
    const inst = (a) => a.institution ?? "";
    active.sort((a, b) => (inst(a) === "") - (inst(b) === "") || inst(a).localeCompare(inst(b)) || a.name.localeCompare(b.name));
    $("#update-rows").innerHTML = active.map((a, i) => (i === 0 || inst(a) !== inst(active[i - 1])
      ? `<h3 class="update-group">${esc(inst(a) || t("chart.no_institution"))}</h3>` : "") + `
      <label class="update-row">
        <span class="u-name">${esc(a.name)} <span class="sub">${esc(a.balance !== null ? t("update.last", { amount: exactMoney(a.balance, a.currency), date: fmtDate(a.balance_date) }) : t("update.never"))}</span> <span class="sub u-warn" data-id="${a.id}" hidden>${esc(t("update.uncovered"))}</span> <span class="sub u-error" role="alert" hidden></span></span>
        <span class="u-input"><input type="text" inputmode="decimal" data-id="${a.id}" value="${esc(amountText(a.balance))}" autocomplete="off"> <span class="cur">${esc(a.currency)}</span></span>
      </label>`).join("");
    // The separator is never guessed (#113): the dialog says which one the amounts take (#237)
    $("#update-decimal").textContent = t("update.decimal", { mark: decimalMark() });
    setError($("#update-error"), null);
    checkUpdateRows();
    openDialog($("#update-dlg"));
  });

  // New milestone, from the header: the account is picked in the dialog (grouped by institution)
  $("#milestone-btn").addEventListener("click", () => {
    const active = state.accounts.filter((a) => !a.archived);
    if (!active.length) { openAccount(null); return; }
    const inst = (a) => a.institution ?? "";
    active.sort((a, b) => (inst(a) === "") - (inst(b) === "") || inst(a).localeCompare(inst(b)) || a.name.localeCompare(b.name));
    const groups = [...new Set(active.map(inst))];
    $("#milestone-account").innerHTML = groups.map((g) => `<optgroup label="${esc(g || t("chart.no_institution"))}">` +
      active.filter((a) => inst(a) === g).map((a) => `<option value="${a.id}">${esc(a.name)} (${esc(a.currency)})</option>`).join("") +
      "</optgroup>").join("");
    const form = $("#milestone-form");
    form.reset();
    setDate(form.date, today());
    setError($("#milestone-error"), null);
    openDialog($("#milestone-dlg"));
  });

  $("#milestone-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    try {
      const amount = parseAmount(form.amount.value);
      if (amount === null) throw new Error(t("error.amount_required"));
      if (!form.description.value.trim()) throw new Error(t("milestones.description_required"));
      await api(`/api/accounts/${form.account.value}/milestones`, { json: { date: getDate(form.date), amount, description: form.description.value } });
      $("#milestone-dlg").close();
      await refresh();
    } catch (err) {
      setError($("#milestone-error"), err);
    }
  });

  // Each amount is checked when it is left, and marked in its own row: on a phone the error at the end of a long list
  // was out of sight, so Save looked dead (#237)
  $("#update-rows").addEventListener("change", (e) => { if (e.target.matches("input")) checkUpdateAmount(e.target); });
  $("#update-rows").addEventListener("input", (e) => {
    if (e.target.matches("input[aria-invalid]")) checkUpdateAmount(e.target);
  });

  $("#update-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const inputs = $$("#update-rows input");
    const wrong = inputs.filter((input) => !checkUpdateAmount(input));
    if (wrong.length) {
      setError($("#update-error"), new Error(t("update.invalid")));
      wrong[0].scrollIntoView({ block: "center" });
      wrong[0].focus();
      return;
    }
    try {
      const items = inputs.map((input) => ({ account_id: Number(input.dataset.id), amount: parseAmount(input.value) }))
        .filter((item) => item.amount !== null);
      await api("/api/balances/bulk", { json: { date: getDate(e.target.date), items } });
      $("#update-dlg").close();
      await refresh();
    } catch (err) {
      setError($("#update-error"), err);
      $("#update-error").scrollIntoView({ block: "center" });
    }
  });

  // Account dialog
  $("#account-type").innerHTML = ACCOUNT_TYPES.map((type) => `<option value="${type}" data-i18n="type.${type}">${esc(t(`type.${type}`))}</option>`).join("");
  $("#add-account-btn").addEventListener("click", () => openAccount(null));

  $("#nb-add").addEventListener("click", async () => {
    try {
      const amount = parseAmount($("#nb-amount").value);
      if (amount === null) throw new Error(t("error.amount_required"));
      await api(`/api/accounts/${state.editing.id}/balances`, { json: { date: getDate($("#nb-date")), amount, note: $("#nb-note").value } });
      $("#nb-amount").value = "";
      $("#nb-note").value = "";
      markClean($("#nb-add").parentElement);
      clearErrors();
      await Promise.all([loadBalances(), refresh()]);
      renderContributions();
    } catch (err) {
      addError($("#nb-add"), err);
    }
  });
  $("#nm-add").addEventListener("click", async () => {
    try {
      const amount = parseAmount($("#nm-amount").value);
      if (amount === null) throw new Error(t("error.amount_required"));
      if (!$("#nm-desc").value.trim()) throw new Error(t("milestones.description_required"));
      await api(`/api/accounts/${state.editing.id}/milestones`, { json: { date: getDate($("#nm-date")), amount, description: $("#nm-desc").value } });
      $("#nm-amount").value = "";
      $("#nm-desc").value = "";
      markClean($("#nm-add").parentElement);
      clearErrors();
      await refresh();
      renderMilestones();
    } catch (err) {
      addError($("#nm-add"), err);
    }
  });

  $("#account-type").addEventListener("change", () => { if (state.editing) renderContributions(); });
  $("#nb-date").addEventListener("input", checkNewBalance);
  $("#update-form").date.addEventListener("input", checkUpdateRows);
  $("#uncovered-fix").addEventListener("click", () => {
    const account = state.accounts.find((a) => a.id === state.editing?.id);
    if (!account?.uncovered_from) return;
    setDate($("#nc-date"), account.uncovered_from);
    $("#contributions-section").hidden = false;
    $("#nc-amount").scrollIntoView({ block: "center" });
    $("#nc-amount").focus();
  });
  $("#nc-add").addEventListener("click", async () => {
    try {
      const amount = parseAmount($("#nc-amount").value);
      if (amount === null) throw new Error(t("error.amount_required"));
      if (amount === 0) throw new Error(t("contributions.zero"));
      await api(`/api/accounts/${state.editing.id}/contributions`, { json: { date: getDate($("#nc-date")), amount, note: $("#nc-note").value } });
      $("#nc-amount").value = "";
      $("#nc-note").value = "";
      markClean($("#nc-add").parentElement);
      clearErrors();
      await refresh();
      renderContributions();
    } catch (err) {
      addError($("#nc-add"), err);
    }
  });
  $("#nr-frequency").addEventListener("change", () => {
    // A weekly one keeps the start's weekday; the others the start's day of the month
    let start = today();
    try { start = getDate($("#nr-start")); } catch { /* not a date yet */ }
    fillRecurringDays($("#nr-frequency").value === "weekly" ? isoWeekday(start) : Number(start.slice(8)));
  });
  $("#nr-cancel").addEventListener("click", () => resetRecurringForm());
  $("#nr-save").addEventListener("click", async () => {
    try {
      const amount = parseAmount($("#nr-amount").value);
      if (amount === null) throw new Error(t("error.amount_required"));
      if (amount <= 0) throw new Error(t("recurring.positive"));
      const json = {
        amount, frequency: $("#nr-frequency").value, day: Number($("#nr-day").value), start: getDate($("#nr-start")),
        end: $("#nr-end").value.trim() ? getDate($("#nr-end")) : null, note: $("#nr-note").value,
      };
      if (state.editingSchedule) await api(`/api/schedules/${state.editingSchedule}`, { method: "PUT", json });
      else await api(`/api/accounts/${state.editing.id}/schedules`, { json });
      resetRecurringForm();
      clearErrors();
      await refresh();
      renderContributions();
    } catch (err) {
      addError($("#nr-save"), err);
    }
  });
  $("#recurring-list").addEventListener("click", async (e) => {
    const edit = e.target.closest("[data-edit]");
    if (edit) {
      editRecurring(state.schedules.find((s) => s.id === Number(edit.dataset.edit)));
      return;
    }
    const btn = e.target.closest("[data-delete]");
    if (!btn || !confirm(t("recurring.confirm_delete"))) return;
    try {
      await api(`/api/schedules/${btn.dataset.delete}`, { method: "DELETE" });
      if (state.editingSchedule === Number(btn.dataset.delete)) resetRecurringForm();
      await refresh();
      renderContributions();
    } catch (err) {
      setError($("#account-error"), err);
    }
  });
  $("#contributions-table").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-delete]");
    if (!btn || !confirm(t("contributions.confirm_delete"))) return;
    try {
      await api(`/api/contributions/${btn.dataset.delete}`, { method: "DELETE" });
      await refresh();
      renderContributions();
    } catch (err) {
      setError($("#account-error"), err);
    }
  });

  $("#milestones-table").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-delete]");
    if (!btn || !confirm(t("milestones.confirm_delete"))) return;
    try {
      await api(`/api/milestones/${btn.dataset.delete}`, { method: "DELETE" });
      await refresh();
      renderMilestones();
    } catch (err) {
      setError($("#account-error"), err);
    }
  });

  $("#balances-table").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-delete]");
    if (!btn || !confirm(t("account.confirm_delete_balance"))) return;
    try {
      await api(`/api/balances/${btn.dataset.delete}`, { method: "DELETE" });
      await Promise.all([loadBalances(), refresh()]);
      renderContributions();
    } catch (err) {
      setError($("#account-error"), err);
    }
  });

  $("#account-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    try {
      const data = {
        name: form.name.value, institution: form.institution.value, type: form.type.value,
        currency: form.currency.value.toUpperCase(), notes: form.notes.value, archived: form.archived.checked,
        available_from: form.available_from.value.trim() ? getDate(form.available_from) : null,
      };
      if (state.editing) await api(`/api/accounts/${state.editing.id}`, { method: "PATCH", json: data });
      else await api("/api/accounts", { json: data });
      $("#account-dlg").close();
      await refresh();
    } catch (err) {
      setError($("#account-error"), err);
    }
  });

  $("#account-delete").addEventListener("click", async () => {
    const account = state.editing;
    if (!confirm(t("account.confirm_delete", { name: account.name }))) return;
    try {
      await api(`/api/accounts/${account.id}`, { method: "DELETE" });
      $("#account-dlg").close();
      await refresh();
    } catch (err) {
      setError($("#account-error"), err);
    }
  });

  // CSV import (#221): a preview of the file's accounts first, then only the chosen ones replace their balances
  const csvStage = (previewed) => {
    $("#csv-preview").hidden = !previewed;
    $("#csv-submit").textContent = t(previewed ? "csv.import" : "csv.preview");
    if (!previewed) $("#csv-preview").innerHTML = "";
  };
  $("#csv-import-btn").addEventListener("click", () => {
    $("#csv-form").reset();
    $("#csv-result").hidden = true;
    csvStage(false);
    // The decimal separator is stated, never guessed: the regional format's, which the user can change here
    $("#csv-decimal").value = decimalMark();
    $("#csv-decimal-hint").textContent = t("csv.decimal_hint", { locale: fmtLocale() });
    openDialog($("#csv-dlg"));
  });
  // Another file or separator: preview it again
  for (const field of ["#csv-form input[name=file]", "#csv-decimal"]) {
    $(field).addEventListener("change", () => { csvStage(false); $("#csv-result").hidden = true; });
  }

  const range = (n, first, last) => (n ? t("csv.balances_range", { count: n, first: fmtDate(first), last: fmtDate(last) }) : t("csv.no_balances"));

  $("#csv-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const out = $("#csv-result");
    const body = new FormData(e.target);
    out.hidden = true;
    try {
      if ($("#csv-preview").hidden) {
        body.set("preview", "true");
        const r = await api("/api/import/csv", { method: "POST", body });
        $("#csv-preview").innerHTML = `<table class="data"><thead><tr><th></th><th>${esc(t("csv.col_account"))}</th>
          <th>${esc(t("csv.col_now"))}</th><th>${esc(t("csv.col_file"))}</th></tr></thead><tbody>${r.accounts.map((a) => `<tr>
          <td><input type="checkbox" name="csv-account" value="${a.number}" checked aria-label="${esc(a.name)}"></td>
          <td>${esc(a.name)}${a.institution ? ` <span class="hint">${esc(a.institution)}</span>` : ""}
            ${a.new ? `<span class="badge">${esc(t("csv.new"))}</span>` : ""}</td>
          <td>${esc(a.new ? "" : range(a.balances_now, a.first_now, a.last_now))}</td>
          <td>${esc(range(a.balances_in_file, a.first_in_file, a.last_in_file))}</td></tr>`).join("")}</tbody></table>
          <p class="hint">${esc(t("csv.choose"))}</p>`;
        csvStage(true);
        return;
      }
      const chosen = [...document.querySelectorAll("#csv-preview input[name=csv-account]:checked")].map((c) => c.value);
      if (!chosen.length || !confirm(t("csv.confirm_replace"))) return;
      body.set("accounts", chosen.join(","));
      const r = await api("/api/import/csv", { method: "POST", body });
      out.textContent = t("csv.result", { accounts: r.accounts_created, replaced: r.accounts_replaced,
        deleted: r.balances_deleted, created: r.balances_created });
      csvStage(false);
      markClean(e.target); // the file was used
      await refresh();
    } catch (err) {
      out.textContent = err.message;
    }
    out.hidden = false;
  });
  // A download sends no headers: the user's date goes in the link, for the file name
  for (const link of [$("#csv-export-btn"), $("#json-export-btn")]) {
    link.addEventListener("click", () => {
      link.href = `${link.pathname}?local_date=${localDate()}`;
    });
  }
  // JSON import (everything)
  $("#json-import-btn").addEventListener("click", () => {
    $("#json-form").reset();
    $("#json-result").hidden = true;
    openDialog($("#json-dlg"));
  });

  $("#json-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const out = $("#json-result");
    const body = new FormData(e.target);
    if (body.get("mode") === "replace" && !confirm(t("json.confirm_replace"))) return;
    try {
      const r = await api("/api/import/json", { method: "POST", body });
      out.textContent = [t("json.result", { accounts: r.accounts_created, balances: r.balances_created, milestones: r.milestones_created, contributions: r.contributions_created, recurring: r.recurring_created ?? 0, mortgages: r.mortgages_created, prepayments: r.prepayments_created }),
        ...duplicateLines(r)].join("\n");
      await refresh();
    } catch (err) {
      out.textContent = err.message;
    }
    markClean(e.target); // the file was used, whatever the result
    out.hidden = false;
  });
}
