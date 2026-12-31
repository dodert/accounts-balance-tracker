// What the page shows now: data from the server and the user's choices.

export const ACCOUNT_TYPES = ["bank", "savings", "investment", "pension", "crypto", "cash", "loan", "other"];
// The types whose account dialog has contributions (money put in), drawn next to the balance on the charts
export const INVESTMENT_TYPES = ["investment", "pension", "crypto"];
// The types whose money takes a few days to get (#250; app/history.py LATER_TYPES): not available now in the totals
export const LATER_TYPES = ["investment", "crypto"];

// ALL_CURRENCIES: the charts of every currency, one after the other, each in its own currency
export const ALL_CURRENCIES = "*";
// CONVERTED: every account converted into the default currency (every date at today's rate), on one chart
export const CONVERTED = "=";
export const state = { about: null, accounts: [], milestones: [], contributions: [], schedules: [], mortgages: [], histories: [], ownHistories: [], currencies: [], mode: "amounts", currency: null, editing: null, maximized: null, group: savedGroup(), boxes: savedBoxes(), trendMode: savedTrendMode(), investmentDays: savedInvestmentDays() };

// Chart grouping (by account or by institution), remembered in this browser
export function savedGroup() {
  try { return localStorage.getItem("abt-group") === "institution" ? "institution" : "account"; } catch { return "account"; }
}

// The accounts of each institution together in one box, in the list and the charts (#243; groups.js): the browser's
// copy of the user's preference (settings.js), used until it is loaded
export function savedBoxes() {
  try { return localStorage.getItem("abt-boxes") === "1"; } catch { return false; }
}

// In how many days the money of investment and crypto accounts can be had (#250): the boxes at the top show it apart
// from what is available now (0 = available now). The browser's copy of the user's preference (settings.js)
export function savedInvestmentDays() {
  try {
    const days = Number.parseInt(localStorage.getItem("abt-investment-days") ?? "", 10);
    return Number.isInteger(days) && days >= 0 && days <= 30 ? days : 3;
  } catch { return 3; }
}
export function setInvestmentDays(days) {
  const n = Number.parseInt(days, 10);
  state.investmentDays = Number.isInteger(n) && n >= 0 && n <= 30 ? n : 3;
  try { localStorage.setItem("abt-investment-days", String(state.investmentDays)); } catch {}
}

// What the chart's background compares (#148): "gain" (the default) = the value minus what was contributed, for
// the accounts with contributions; "value" = the balance alone. Remembered in this browser
export function savedTrendMode() {
  try { return localStorage.getItem("abt-trend") === "value" ? "value" : "gain"; } catch { return "gain"; }
}
export function setTrendMode(mode) {
  state.trendMode = mode === "value" ? "value" : "gain";
  try { localStorage.setItem("abt-trend", state.trendMode); } catch {}
}

// Whether a balance on `day` needs a contribution first (#153): an investment-like account can't be worth anything
// before money was put in. `type`, `availableFrom`: the account's (as in its dialog, maybe not saved yet); an account
// with an "available from" date holds granted shares (e.g. unvested stock options), not money put in
export function contributionMissing(accountId, type, day, availableFrom = null) {
  if (!INVESTMENT_TYPES.includes(type) || !day || availableFrom) return false;
  const first = state.contributions.find((c) => c.account_id === accountId); // oldest first, as the API sends them
  return !first || day < first.date;
}
