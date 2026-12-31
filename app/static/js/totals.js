// The boxes with the totals per currency and all of them in the default currency.
import { api } from "./api.js";
import { $, esc, showError } from "./dom.js";
import { hideTooltip, placeTooltip } from "./charts.js";
import { changeCell, fmtDate, money, notAvailableYet, signedMoney } from "./format.js";
import { institutionBoxes } from "./groups.js";
import { ALL_CURRENCIES, CONVERTED, LATER_TYPES, state } from "./state.js";

// --- Totals ---

// The big figures: available now (main colour); if part is in investments, what is available within the days set in
// ⚙ (#250); and if part is not available yet, the total with it. Each figure adds the previous ones, its caption
// says what it adds. With 0 days set, investments count as available now.
// `conv` (a box in another currency): {rate, currency} to also show each figure in the default currency, small
// (amounts in ten-thousandths; a converted one rounded to the ten-thousandth)
export const converted = (value, conv) => (conv ? Math.round(value * conv.rate) : null);
export const convertedLine = (value, conv) => (conv ? `<div class="tile-converted">≈ ${esc(money(converted(value, conv), conv.currency))}</div>` : "");
// Each figure names its part (now, later, locked or total) and what that part adds up to, for the list of its
// accounts on hover or focus (#252); `all`: the combined box, whose accounts are in every currency
const figure = (value, currency, caption, conv, part, amount, all, cls = "") =>
  `<div class="tile-figure${cls ? ` ${cls}` : ""}" tabindex="0" data-part="${part}" data-amount="${amount}" data-currency="${esc(all ? "" : currency)}">` +
  `<div class="tile-value">${esc(money(value, currency))}</div>${convertedLine(value, conv)}${caption ? `<div class="tile-caption">${esc(caption)}</div>` : ""}</div>`;
export function figures(c, conv = null, all = false) {
  const days = state.investmentDays;
  const later = days > 0 ? (c.available_later ?? 0) : 0;
  const locked = c.total - c.available;
  if (!later && !locked) return figure(c.total, c.currency, "", conv, "total", c.total, all);
  return `
      <div class="tile-figures">
        ${figure(c.available - later, c.currency, t("totals.available_now"), conv, "now", c.available - later, all)}
        ${later ? figure(c.available, c.currency, `⏳ ${t("totals.with_later", { days, later: money(later, c.currency) })}`, conv, "later", later, all, "tile-later") : ""}
        ${locked ? figure(c.total, c.currency, `🔒 ${t("totals.with_locked", { locked: money(locked, c.currency) })}`, conv, "locked", locked, all, "tile-locked") : ""}
      </div>`;
}

// The part of the totals an account's balance is in: locked (available_from still to come), later (investments,
// with days set in ⚙) or now
const partOf = (a) => (notAvailableYet(a) ? "locked" : state.investmentDays > 0 && LATER_TYPES.includes(a.type) ? "later" : "now");

// The list behind a figure (#252): the accounts with a balance (not 0) in its part, by institution, each with its last
// balance; in the combined box, converted at its rates (≈) next to its own amount. A figure that adds to the previous
// one lists only what it adds. The sum is the figure's part, as the server added it up.
export function breakdown(part, currency, amount) {
  const combined = currency === "" ? state.combined : null;
  const target = combined?.currency ?? currency;
  const rates = Object.fromEntries((combined?.rates ?? []).map((r) => [r.base, r.rate]));
  const accounts = state.accounts.filter((a) => a.balance && (combined ? !combined.missing.includes(a.currency) : a.currency === currency)
    && (part === "total" || partOf(a) === part));
  const value = (a) => {
    if (!combined || a.currency === target) return `<span class="tt-value">${esc(money(a.balance, a.currency))}</span>`;
    return `<span class="tt-value">≈ ${esc(money(Math.round(a.balance * rates[a.currency]), target))}</span> <span class="tt-own">${esc(money(a.balance, a.currency))}</span>`;
  };
  const title = { now: t("totals.available_now"), later: `⏳ ${t("totals.part_later", { days: state.investmentDays })}`, locked: `🔒 ${t("totals.part_locked")}`, total: t("totals.part_total") }[part];
  const boxes = institutionBoxes(accounts, (a) => a.institution, (a) => a.name);
  return `<div class="tt-date">${esc(title)}</div>` + (accounts.length ? boxes.map((box) =>
    `<div class="tt-institution">${esc(box.institution ?? t("chart.no_institution"))}</div>` +
    box.items.map((a) => `<div class="tt-row"><span class="tt-name">${esc(a.name)}</span>${value(a)}</div>`).join("")).join("")
    : `<div class="tt-row">${esc(t("totals.part_none"))}</div>`) +
    `<div class="tt-row tt-total"><span class="tt-name">${esc(t("totals.part_sum"))}</span><span class="tt-value">${combined ? "≈ " : ""}${esc(money(amount, target))}</span></div>`;
}

// A change in the box's currency and, with `conv`, the same change in the default currency
export function changeLine(current, previous, currency, percent, conv) {
  const own = changeCell(current, previous, currency, percent);
  if (!conv || !own) return own;
  const diff = converted(current, conv) - converted(previous, conv);
  return `${own} <span class="tile-converted-change">(≈ ${esc(signedMoney(diff, conv.currency))})</span>`;
}

// The box of one currency
export function currencyTile(c, conv = null) {
  return `
    <div class="tile">
      <div class="tile-label">${esc(t("totals.total", { currency: c.currency }))}</div>
      ${figures(c, conv)}
      <div class="tile-sub">${c.previous_total !== null ? `${changeLine(c.total, c.previous_total, c.currency, false, conv)} ${esc(t("totals.since", { date: fmtDate(c.previous_date) }))}` : esc(t("totals.accounts", { n: c.accounts }))}</div>
      ${c.first_total !== null ? `<div class="tile-sub">${changeLine(c.total, c.first_total, c.currency, true, conv)} ${esc(t("totals.since_first", { date: fmtDate(c.first_date) }))}</div>` : ""}
    </div>`;
}

// Every box: with the combined total (when there is one), the other currencies also in the default one at today's rate
export function renderTotals(totals, combined = null) {
  const rates = Object.fromEntries((combined?.rates ?? []).map((r) => [r.base, r.rate]));
  const conv = (c) => (combined && c.currency !== combined.currency && rates[c.currency] !== undefined
    ? { rate: rates[c.currency], currency: combined.currency } : null);
  state.combined = combined;
  $("#totals").innerHTML = (combined ? combinedTile(combined) : "") + totals.map((c) => currencyTile(c, conv(c))).join("");
}

// Every currency added up in the default one, at today's exchange rates (fetched once a day by the server)
export function combinedTile(c) {
  const rate = (r) => `${esc(t("fx.rate", { base: r.base, rate: new Intl.NumberFormat(fmtLocale(), { maximumFractionDigits: 4 }).format(r.rate), quote: r.quote }))}` +
    ` <span class="fx-date">${esc(t(r.stale ? "fx.stale" : "fx.from", { date: fmtDate(r.rate_date) }))}</span>`;
  return `
    <div class="tile tile-combined">
      <div class="tile-label">${esc(t("totals.combined", { currency: c.currency }))}
        <button type="button" class="icon fx-refresh" title="${esc(t("fx.refresh"))}" aria-label="${esc(t("fx.refresh"))}">↻</button></div>
      ${figures(c, null, true)}
      ${c.rates.map((r) => `<div class="tile-sub">${rate(r)}</div>`).join("")}
      ${c.missing.length ? `<div class="tile-sub error">${esc(t("fx.missing", { currencies: c.missing.join(", ") }))}</div>` : ""}
    </div>`;
}

export async function loadTotals() {
  const totals = await api("/api/summary");
  state.totals = totals;
  renderTotals(totals);
  const currencies = totals.map((c) => c.currency);
  state.currencies = currencies;
  const select = $("#chart-currency");
  const multi = currencies.length > 1;
  const target = state.about?.default_currency ?? "EUR";
  select.innerHTML = (multi ? `<option value="${ALL_CURRENCIES}">${esc(t("chart.all_currencies"))}</option>` +
    `<option value="${CONVERTED}">${esc(t("chart.converted", { currency: target }))}</option>` : "") +
    currencies.map((c) => `<option>${esc(c)}</option>`).join("");
  select.hidden = !multi;
  // With more than one currency, all of them are shown until one is picked
  if (!currencies.includes(state.currency) && !(multi && [ALL_CURRENCIES, CONVERTED].includes(state.currency))) state.currency = multi ? ALL_CURRENCIES : currencies[0] ?? null;
  select.value = state.currency ?? "";
  // All currencies in the default one, only with more than one currency. Not awaited: fetching the
  // rate can take a while (or fail), and the other boxes and the charts must not wait for it
  if (totals.length > 1) {
    const request = (state.combinedRequest = api("/api/summary/combined").catch(() => null));
    request.then((combined) => {
      if (combined && request === state.combinedRequest) renderTotals(totals, combined);
    });
  }
}

export function initTotals() {
  // The accounts behind a figure (#252): on hover, or on focus (keyboard, a tap on a touch screen)
  const show = (el, e) => {
    $("#tooltip").innerHTML = breakdown(el.dataset.part, el.dataset.currency, Number(el.dataset.amount));
    placeTooltip(e);
  };
  $("#totals").addEventListener("pointermove", (e) => {
    const el = e.target.closest(".tile-figure");
    if (el) show(el, e);
  });
  $("#totals").addEventListener("pointerout", (e) => {
    const el = e.target.closest(".tile-figure");
    if (el && !el.contains(e.relatedTarget) && document.activeElement !== el) hideTooltip();
  });
  $("#totals").addEventListener("focusin", (e) => {
    const el = e.target.closest(".tile-figure");
    if (!el) return;
    const r = el.getBoundingClientRect();
    show(el, { clientX: r.left + 20, clientY: r.top });
  });
  $("#totals").addEventListener("focusout", (e) => {
    if (e.target.closest(".tile-figure")) hideTooltip();
  });
  // Refresh the exchange rates now (only the currencies and the date go to the service, never amounts)
  $("#totals").addEventListener("click", async (e) => {
    const btn = e.target.closest(".fx-refresh");
    if (!btn) return;
    btn.disabled = true;
    btn.classList.add("spinning");
    try {
      renderTotals(state.totals, await api("/api/fx/refresh", { method: "POST" }));
    } catch (err) {
      showError(err);
      btn.disabled = false;
      btn.classList.remove("spinning");
    }
  });
}
