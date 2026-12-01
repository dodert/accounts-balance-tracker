// The accounts search (#210): the list dims the rows that do not match, the per-account charts dim their cards and
// lines, and both mark the part that matches. Case and accent insensitive ("ahorro" finds "Ahorro", "inversion"
// finds "Inversión"). The total chart doesn't change.
import { $, esc } from "./dom.js";
import { state } from "./state.js";

export const fold = (c) => c.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
export const searchTerm = () => fold($("#account-search")?.value.trim() ?? "");

// The text, escaped, with the part that matches the search marked
export function highlight(text) {
  const term = searchTerm();
  if (!term || !text) return esc(text);
  const chars = [...text];
  const folded = chars.map(fold);
  const flat = folded.join("");
  const at = flat.indexOf(term);
  if (at < 0) return esc(text);
  // Map the match in the folded text back to the original characters
  let pos = 0, start = -1, end = chars.length;
  for (let i = 0; i < chars.length; i++) {
    if (start < 0 && pos + folded[i].length > at) start = i;
    pos += folded[i].length;
    if (pos >= at + term.length) { end = i + 1; break; }
  }
  return esc(chars.slice(0, start).join("")) + `<mark>${esc(chars.slice(start, end).join(""))}</mark>` + esc(chars.slice(end).join(""));
}

// Whether an account matches: its name, institution or (translated) type
export function accountMatches(account, term = searchTerm()) {
  return !term || [account?.name, account?.institution, account && t(`type.${account.type}`)].some((v) => v && fold(v).includes(term));
}

// Whether a chart series matches: the total always; an account as in the list; an institution's group when its
// institution or any of its accounts matches
export function seriesMatches(s, term = searchTerm()) {
  if (!term || s.total || !s.ids) return true;
  if (typeof s.account_id === "string" && s.institution && fold(s.institution).includes(term)) return true;
  return s.ids.some((id) => accountMatches(state.accounts.find((x) => x.id === id), term));
}
