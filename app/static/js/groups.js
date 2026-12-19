// The accounts of the same institution shown together in one box (#243), in the accounts list and among the account
// charts: only placed together, every account keeps its own row and chart (summing them is the charts' "By
// institution", #9). On or off per user (/api/preferences, settings.js), with a copy in the browser.
import { esc } from "./dom.js";
import { money } from "./format.js";
import { highlight } from "./search.js";
import { state } from "./state.js";

export function setBoxes(on) {
  state.boxes = !!on;
  try { localStorage.setItem("abt-boxes", state.boxes ? "1" : "0"); } catch {}
}

const byName = (a, b) => a.localeCompare(b, undefined, { sensitivity: "base", numeric: true });

// `items` in boxes per institution: institutions in alphabetical order (those without one last), and their items in
// alphabetical order too. `institution(item)` and `name(item)` read them.
export function institutionBoxes(items, institution, name) {
  const boxes = new Map();
  for (const item of items) {
    const key = institution(item) || "";
    if (!boxes.has(key)) boxes.set(key, []);
    boxes.get(key).push(item);
  }
  return [...boxes.keys()]
    .toSorted((a, b) => (a === "") - (b === "") || byName(a, b))
    .map((key) => ({ institution: key || null, items: boxes.get(key).toSorted((a, b) => byName(name(a), name(b))) }));
}

// The sums per currency (amounts in ten-thousandths), in the order the currencies first appear
export function sumsByCurrency(pairs) {
  const sums = new Map();
  for (const [value, currency] of pairs) {
    if (value === null || value === undefined) continue;
    sums.set(currency, (sums.get(currency) ?? 0) + value);
  }
  return [...sums].map(([currency, total]) => ({ currency, total }));
}

// A box's heading: the institution's name (marked when it matches the search), its number of accounts and its total
// (one figure per currency; `converted`, when given, the same total in another currency)
export function boxHeading(box, sums, converted = null) {
  const name = box.institution ? highlight(box.institution) : esc(t("chart.no_institution"));
  const count = t(box.items.length === 1 ? "chart.one_account" : "chart.n_accounts", { n: box.items.length });
  const totals = sums.map((s) => esc(money(s.total, s.currency))).join(" · ");
  const conv = converted && (sums.length > 1 || sums[0]?.currency !== converted.currency)
    ? ` <span class="box-converted">(≈ ${esc(money(converted.total, converted.currency))})</span>` : "";
  return `<span class="box-name">${name}</span><span class="box-count">${esc(count)}</span><span class="box-total">${totals}${conv}</span>`;
}
