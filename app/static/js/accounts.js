// The accounts list, with its search.
import { api } from "./api.js";
import { accountSinceCell, renderChart } from "./charts.js";
import { openAccount } from "./dialogs.js";
import { $, $$, esc } from "./dom.js";
import { changeCell, exactMoney, fmtDate, lockBadge, uncoveredBadge } from "./format.js";
import { accountMatches, highlight, searchTerm } from "./search.js";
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
  $("#account-search-count").textContent = term ? t("accounts.search_count", { n: hits, total: rows.length }) : "";
}

export function renderAccounts() {
  const showArchived = $("#show-archived").checked;
  const rows = state.accounts.filter((a) => showArchived || !a.archived);
  $("#empty").hidden = state.accounts.length > 0;
  $("#accounts-table").hidden = rows.length === 0;
  $("#accounts-table tbody").innerHTML = rows.map((a) => `
    <tr data-id="${a.id}" tabindex="0" class="${a.archived ? "archived" : ""}">
      <td><span class="t">${highlight(a.name)}</span>${a.institution ? `<span class="sub">${highlight(a.institution)}</span>` : ""}${a.archived ? ` <span class="badge">${esc(t("accounts.archived"))}</span>` : ""}${lockBadge(a)}${uncoveredBadge(a)}</td>
      <td>${highlight(t(`type.${a.type}`))}</td>
      <td class="num">${esc(exactMoney(a.balance, a.currency))}</td>
      <td class="num">${changeCell(a.balance, a.previous_balance, a.currency)}</td>
      <td class="num">${accountSinceCell(a) ?? changeCell(a.balance, a.first_balance, a.currency, true)}</td>
      <td>${esc(fmtDate(a.balance_date))}</td>
    </tr>`).join("");
  applySearch();
}

export function initAccounts() {
  document.addEventListener("abt-history", renderAccounts);
  $("#show-archived").addEventListener("change", renderAccounts);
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
  $("#accounts-table tbody").addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-id]");
    if (row) openAccount(Number(row.dataset.id));
  });
  $("#accounts-table tbody").addEventListener("keydown", (e) => {
    const row = e.target.closest("tr[data-id]");
    if (row && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openAccount(Number(row.dataset.id)); }
  });
}
