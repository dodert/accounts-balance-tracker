// The accounts list, with its search.
import { api } from "./api.js";
import { accountSinceCell, renderChart } from "./charts.js";
import { openAccount } from "./dialogs.js";
import { $, $$, esc, showError } from "./dom.js";
import { changeCell, exactMoney, fmtDate, lockBadge, uncoveredBadge } from "./format.js";
import { boxHeading, institutionBoxes, setBoxes, sumsByCurrency } from "./groups.js";
import { accountMatches, highlight, searchTerm } from "./search.js";
import { savePreferences } from "./settings.js";
import { state } from "./state.js";

// --- Accounts ---

export async function loadMilestones() {
  state.milestones = await api("/api/milestones");
}

export async function loadContributions() {
  state.contributions = await api("/api/contributions");
}

// Recurring contributions (#208): their contributions come with the others
export async function loadSchedules() {
  state.schedules = await api("/api/schedules");
}

export async function loadAccounts() {
  state.accounts = await api("/api/accounts");
  renderAccounts();
}

// Search in the accounts list (search.js): rows that do not match are dimmed, not hidden; the per-account charts
// follow it the same way (#210).
export function applySearch() {
  const term = searchTerm();
  const rows = $$("#accounts-table tbody tr[data-id]");
  let hits = 0;
  for (const row of rows) {
    const a = state.accounts.find((x) => x.id === Number(row.dataset.id));
    const match = accountMatches(a, term);
    row.classList.toggle("dim", !match);
    hits += match ? 1 : 0;
  }
  // A box with no account that matches is dimmed as a whole (its heading too)
  for (const box of $$("#accounts-table tbody.inst-box")) box.classList.toggle("dim", !box.querySelector("tr[data-id]:not(.dim)"));
  $("#account-search-count").textContent = term ? t("accounts.search_count", { n: hits, total: rows.length }) : "";
}

const accountRow = (a) => `
    <tr data-id="${a.id}" tabindex="0" class="${a.archived ? "archived" : ""}">
      <td><span class="t">${highlight(a.name)}</span>${a.institution ? `<span class="sub">${highlight(a.institution)}</span>` : ""}${a.archived ? ` <span class="badge">${esc(t("accounts.archived"))}</span>` : ""}${lockBadge(a)}${uncoveredBadge(a)}</td>
      <td>${highlight(t(`type.${a.type}`))}</td>
      <td class="num">${esc(exactMoney(a.balance, a.currency))}</td>
      <td class="num">${changeCell(a.balance, a.previous_balance, a.currency)}</td>
      <td class="num">${accountSinceCell(a) ?? changeCell(a.balance, a.first_balance, a.currency, true)}</td>
      <td>${esc(fmtDate(a.balance_date))}</td>
    </tr>`;

// A box's total also in the converted chart's currency, when "All in <currency>" is shown and every rate is known
function convertedTotal(sums) {
  const h = state.histories[0];
  if (!h?.isConverted || !sums.length) return null;
  let total = 0;
  for (const s of sums) {
    const rate = s.currency === h.currency ? 1 : h.rates?.[s.currency];
    if (rate === undefined || rate === null) return null;
    total += Math.round(s.total * rate);
  }
  return { total, currency: h.currency };
}

export function renderAccounts() {
  const showArchived = $("#show-archived").checked;
  const rows = state.accounts.filter((a) => showArchived || !a.archived);
  $("#empty").hidden = state.accounts.length > 0;
  const table = $("#accounts-table");
  table.hidden = rows.length === 0;
  table.classList.toggle("boxed", state.boxes);
  $$("tbody", table).forEach((b) => b.remove());
  // With the boxes on (#243), one <tbody> per institution, headed by its name, number of accounts and total, so the
  // columns stay aligned across the boxes
  const html = !state.boxes ? `<tbody>${rows.map(accountRow).join("")}</tbody>` : institutionBoxes(rows, (a) => a.institution, (a) => a.name).map((box) => {
    const sums = sumsByCurrency(box.items.map((a) => [a.balance, a.currency]));
    return `<tbody class="inst-box"><tr class="box-head"><th colspan="6" scope="rowgroup"><div class="box-heading">${boxHeading(box, sums, convertedTotal(sums))}</div></th></tr>` +
      `${box.items.map(accountRow).join("")}</tbody>`;
  }).join(`<tbody class="box-gap" aria-hidden="true"><tr><td colspan="6"></td></tr></tbody>`);
  table.insertAdjacentHTML("beforeend", html);
  applySearch();
}

export function initAccounts() {
  document.addEventListener("abt-history", renderAccounts);
  $("#show-archived").addEventListener("change", renderAccounts);
  // The boxes per institution (#243): the list and the account charts
  $("#institution-boxes").checked = state.boxes;
  $("#institution-boxes").addEventListener("change", (e) => {
    setBoxes(e.target.checked);
    renderAccounts();
    renderChart();
    // Kept with the user's preferences, so it follows them to any browser (like the language, #239)
    savePreferences().catch(showError);
  });
  // The charts are drawn again from the data already loaded (nothing is fetched), once per frame at most
  let frame = 0;
  const search = () => {
    renderAccounts();
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(renderChart);
  };
  $("#account-search").addEventListener("input", search);
  $("#account-search").addEventListener("keydown", (e) => {
    if (e.key === "Escape" && e.target.value) { e.target.value = ""; search(); }
  });
  $("#accounts-table").addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-id]");
    if (row) openAccount(Number(row.dataset.id));
  });
  $("#accounts-table").addEventListener("keydown", (e) => {
    const row = e.target.closest("tr[data-id]");
    if (row && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openAccount(Number(row.dataset.id)); }
  });
}
