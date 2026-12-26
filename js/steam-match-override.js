// Shift/Alt+click on the Steam % cell: set, change, or clear the Steam app a
// non-Steam game's review score is matched to. The enricher reads the override
// from personal data on its next run (`steam_match_override`).

import { escapeHtml } from './dom-util.js';
import { findGameByKey } from './game-core.js';
import { flushSavePersonal, getPersonal, setPersonal } from './personal-storage.js';
import { personalStore } from './personal-store.js';
import { parseSteamMatchInput, steamMatchOverridable } from './score.js';
import { renderTable } from './table-ui.js';

const TOAST_ID = 'steamMatchToast';
const TOAST_MS = 7000;
let toastTimer = 0;

function notify(message) {
  void import('./notice-toast.js').then(({ showNoticeToast, hideNoticeToast }) => {
    showNoticeToast({ id: TOAST_ID, html: `<div class="migration-banner-text">${escapeHtml(message)}</div>` });
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => hideNoticeToast(TOAST_ID), TOAST_MS);
  });
}

/** @returns {boolean} true when the click was a Steam-match gesture and was handled. */
export function handleSteamMatchClick(e) {
  const cell = e.target.closest('[data-steam-match]');
  if (!cell || !(e.shiftKey || e.altKey)) return false;
  const g = findGameByKey(cell.dataset.steamMatch);
  if (!g) return true;
  if (!steamMatchOverridable(g)) {
    notify('Steam scores for this game come from its own store page, so there is no match to change.');
    return true;
  }
  const existing = getPersonal(g).steam_match_override ?? '';
  const next = prompt(
    'Steam app id or store link for this game (blank to reset to the automatic match, none for no Steam match):',
    existing,
  );
  if (next === null) return true;
  const parsed = parseSteamMatchInput(next);
  if (!parsed.ok) {
    notify('That is not a Steam app id. Paste a number or a store.steampowered.com/app/... link.');
    return true;
  }
  setPersonal(g, 'steam_match_override', parsed.value);
  flushSavePersonal();
  void personalStore.flush();
  renderTable();
  notify('Steam match saved. The score updates the next time Steam reviews are refreshed.');
  return true;
}
