import { state, STORAGE_KEY, MANUAL_KEY } from './state.js';
import { knownLibraryKeysStorageKey, libraryFirstSeenStorageKey, profileScopedStorageKey, prefsStorageKey } from './profiles.js';

export function personalStorageKey() {
  return profileScopedStorageKey(STORAGE_KEY);
}

export function manualStorageKey() {
  return profileScopedStorageKey(MANUAL_KEY);
}
import { personalStore, configurePersonalStore, recordPendingSteamMatch } from './personal-store.js';
import { noteDownstreamSync } from './propagation-trace.js';
import { createMemo } from './memo.js';
import {
  gameKey,
  gameId,
  findGameByKey,
  getSameTitleKeysInRealm,
  getTitleKeyIndex,
  isWishlistGame,
  isWishlistGameKey,
  normalizeNameForDedup,
  itchIsGame,
} from './game-core.js';
import { PRE_HIDDEN_KEYS, getPreHiddenFallback } from './hidden-defaults.js';
import { shouldAutoHideLibraryRow, isCatalogNoiseRow, shouldAutoHideByTitle, isStoreSpecificLibraryNoise } from './library-noise.js';
import { visibleItchGames } from './connections-status.js';
import { migrateColumnPrefs } from './table-columns.js';

const personalMemo = createMemo();

export function bumpPersonalMemo() {
  personalMemo.bump();
}

// === Storage ===
export function loadPersonal() {
  try { return JSON.parse(localStorage.getItem(personalStorageKey()) || "{}"); } catch { return {}; }
}

export function loadLibraryFirstSeen() {
  try {
    const raw = localStorage.getItem(libraryFirstSeenStorageKey());
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

export function saveLibraryFirstSeen(map) {
  try {
    localStorage.setItem(
      libraryFirstSeenStorageKey(),
      JSON.stringify(map && typeof map === 'object' ? map : {}),
    );
  } catch { /* quota / private mode */ }
}

export function loadKnownLibraryKeys() {
  try {
    const raw = localStorage.getItem(knownLibraryKeysStorageKey());
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    return new Set(Array.isArray(parsed) ? parsed : []);
  } catch {
    return new Set();
  }
}

export function saveKnownLibraryKeys(set) {
  try {
    localStorage.setItem(knownLibraryKeysStorageKey(), JSON.stringify([...(set || [])]));
  } catch { /* quota / private mode */ }
}

export function migrateV3() {
  if (state.personal.__migrated_v3) return;
  const next = {};
  for (const [k, v] of Object.entries(state.personal)) {
    if (k === "__migrated_v3") continue;
    if (String(k).startsWith('__')) { next[k] = v; continue; }
    if (String(k).includes(":")) next[k] = v;
    else next[`steam:${k}`] = v;
  }
  next.__migrated_v3 = true;
  state.personal = next;
  savePersonal();
}

/** One-shot: strip legacy `tags` field and tag filter prefs. Idempotent via __tags_removed_v1. */
export function stripLegacyTags() {
  if (state.personal.__tags_removed_v1) return false;
  let changed = false;
  for (const val of Object.values(state.personal)) {
    if (!val || typeof val !== "object") continue;
    if ("tags" in val) {
      delete val.tags;
      changed = true;
    }
  }
  if ("__tags_canonicalized_v1" in state.personal) {
    delete state.personal.__tags_canonicalized_v1;
    changed = true;
  }
  state.personal.__tags_removed_v1 = true;
  if (state.prefs) {
    if ("tagFilters" in state.prefs) { delete state.prefs.tagFilters; changed = true; }
    if ("tagFilterMode" in state.prefs) { delete state.prefs.tagFilterMode; changed = true; }
  }
  if (changed) savePersonal();
  return changed;
}

let _savePersonalTimer = null;
let _storageSyncInstalled = false;

export function hasPendingPersonalSave() {
  return _savePersonalTimer != null;
}

/** Cross-tab sync: when another tab writes profile-scoped personal JSON to LS. */
export function installPersonalStorageSync() {
  if (_storageSyncInstalled || typeof window === 'undefined') return;
  _storageSyncInstalled = true;
  window.addEventListener('storage', (e) => {
    if (e.storageArea !== localStorage) return;
    if (e.key !== personalStorageKey()) return;
    if (!e.newValue || hasPendingPersonalSave()) return;
    try {
      const parsed = JSON.parse(e.newValue);
      if (!parsed || typeof parsed !== 'object') return;
      state.personal = parsed;
      bumpPersonalMemo();
      scheduleDownstreamSync();
    } catch {
      /* corrupt LS payload */
    }
  });
}

/**
 * Best-effort localStorage write. Quota exhaustion / private-mode blocks are
 * logged but never thrown — the server personal-doc PUT (via personalStore
 * subscribers) is the durable copy, so a failed local cache write must not
 * crash a save path.
 */
function safeLocalSet(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch (err) {
    const quota = err && (err.name === 'QuotaExceededError' || err.code === 22);
    console.warn(`[personal] localStorage write failed${quota ? ' (quota exceeded)' : ''}`, err);
  }
}

export function cancelPendingPersonalSave() {
  if (_savePersonalTimer) {
    clearTimeout(_savePersonalTimer);
    _savePersonalTimer = null;
  }
}

let _visibilityChangeHandler = null;
let _visibilitySuspendDepth = 0;

export function configureVisibilityChangeHandler(fn) {
  _visibilityChangeHandler = fn;
}

export function savePersonal() {
  if (personalStore.isProfileSwitchSaveBlocked?.()) return;
  if (_visibilityChangeHandler && !_visibilitySuspendDepth) _visibilityChangeHandler();
  clearTimeout(_savePersonalTimer);
  _savePersonalTimer = setTimeout(() => {
    _savePersonalTimer = null;
    if (personalStore.isProfileSwitchSaveBlocked?.()) return;
    safeLocalSet(personalStorageKey(), JSON.stringify(state.personal));
    personalStore.notify();
  }, 250);
}

export function flushSavePersonal() {
  if (personalStore.isProfileSwitchSaveBlocked?.()) return;
  if (!_savePersonalTimer) return;
  clearTimeout(_savePersonalTimer);
  _savePersonalTimer = null;
  safeLocalSet(personalStorageKey(), JSON.stringify(state.personal));
  personalStore.notify();
}

window.addEventListener("beforeunload", flushSavePersonal);
window.addEventListener("blur", flushSavePersonal);

export function loadManualGames() {
  try {
    const raw = JSON.parse(localStorage.getItem(manualStorageKey()) || "[]");
    return Array.isArray(raw) ? raw : [];
  } catch { return []; }
}

export function saveManualGames(list) {
  safeLocalSet(manualStorageKey(), JSON.stringify(list));
  personalStore.notify();
}

let manualGames = loadManualGames();

export function addManualGame(g) {
  manualGames = loadManualGames();
  const dupIdx = manualGames.findIndex(m => m.id === g.id && m.store === g.store);
  if (dupIdx >= 0) manualGames[dupIdx] = g;
  else manualGames.push(g);
  saveManualGames(manualGames);
}

export function removeManualGame(store, id) {
  manualGames = loadManualGames().filter(m => !(m.store === store && m.id === id));
  saveManualGames(manualGames);
}

configurePersonalStore({
  getManualGames: loadManualGames,
  setManualGames: (list) => { manualGames = list; },
  flushLocalSave: () => flushSavePersonal(),
});

const PERSONAL_DEFAULT = { status: "backlog", notes: "", priority: 0, hltb_override: null, steam_match_override: null, hidden: false, started_at: null, finished_at: null, exclude_from_count: false, hidden_scope: null, noise_restore: false };
const PERSONAL_EMPTY = Object.freeze({ status: "backlog", notes: "", priority: 0, hltb_override: null, steam_match_override: null, hidden: false, started_at: null, finished_at: null, exclude_from_count: false, hidden_scope: null, noise_restore: false });

const META_KEYS = new Set([
  "__migrated_v3",
  "__notes_canonicalized_v1",
  "__tags_removed_v1",
  "__pre_hidden_v1_seeded",
  "__hidden_mirrored_v1",
  "__hidden_title_norms_v1",
  "__hidden_title_norms_wishlist_v1",
  "__hidden_title_norms_migrated_v1",
  "__hidden_title_norms_realm_split_v1",
  "__hidden_title_norms_scrub_unused_v1",
  "__nintendo_dropped_ids_v1",
  "__dropped_ids_v1",
]);

export const HIDDEN_TITLE_NORMS_LIBRARY_KEY = "__hidden_title_norms_v1";
export const HIDDEN_TITLE_NORMS_WISHLIST_KEY = "__hidden_title_norms_wishlist_v1";

export const NINTENDO_DROPPED_KEY = '__nintendo_dropped_ids_v1';

export function loadNintendoDroppedIds() {
  const raw = state.personal[NINTENDO_DROPPED_KEY];
  if (!Array.isArray(raw)) return new Set();
  return new Set(raw.filter(Boolean).map(String));
}

function saveNintendoDroppedIds(ids, options) {
  const list = [...ids].sort();
  const prev = state.personal[NINTENDO_DROPPED_KEY];
  const same = Array.isArray(prev)
    && prev.length === list.length
    && prev.every((v, i) => v === list[i]);
  if (same) return false;
  state.personal[NINTENDO_DROPPED_KEY] = list;
  window._dataVersion = (window._dataVersion || 0) + 1;
  personalMemo.bump();
  savePersonal();
  if (!options?.silent) scheduleDownstreamSync();
  return true;
}

export function addNintendoDroppedId(id, options) {
  if (!id) return false;
  const ids = loadNintendoDroppedIds();
  const key = String(id);
  if (ids.has(key)) return false;
  ids.add(key);
  return saveNintendoDroppedIds(ids, options);
}

export function removeNintendoDroppedId(id, options) {
  if (!id) return false;
  const ids = loadNintendoDroppedIds();
  const key = String(id);
  if (!ids.delete(key)) return false;
  return saveNintendoDroppedIds(ids, options);
}

/**
 * Per-store ids the user removed while the row was "missing from last sync".
 * Shape: { "<store>": ["<id>", ...] }. Fetchers read it (fetchers/_base.py
 * load_dropped_ids) and stop carrying those rows forward, so the next sync of
 * that store prunes them from the catalog. Nintendo keeps its own key above.
 */
export const DROPPED_IDS_KEY = '__dropped_ids_v1';

/** Catalog id a fetcher uses to carry a row (Steam: appid, others: id). */
export function droppedIdForGame(g) {
  const raw = g?.store === 'steam' ? (g.appid ?? g.id) : g?.id;
  return raw == null || raw === '' ? '' : String(raw);
}

function droppedIdsDoc() {
  const raw = state.personal[DROPPED_IDS_KEY];
  return raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
}

export function isDroppedId(store, id) {
  const list = droppedIdsDoc()[store];
  return Array.isArray(list) && list.includes(String(id));
}

function saveDroppedIds(store, ids, options) {
  const doc = { ...droppedIdsDoc() };
  const list = [...ids].sort();
  const prev = Array.isArray(doc[store]) ? doc[store] : [];
  if (prev.length === list.length && prev.every((v, i) => v === list[i])) return false;
  if (list.length) doc[store] = list;
  else delete doc[store];
  state.personal[DROPPED_IDS_KEY] = doc;
  window._dataVersion = (window._dataVersion || 0) + 1;
  personalMemo.bump();
  savePersonal();
  if (!options?.silent) flushSavePersonal();
  if (!options?.silent) scheduleDownstreamSync();
  return true;
}

export function addDroppedId(store, id, options) {
  if (!store || id == null || id === '') return false;
  const ids = new Set((droppedIdsDoc()[store] || []).map(String));
  const key = String(id);
  if (ids.has(key)) return false;
  ids.add(key);
  return saveDroppedIds(store, ids, options);
}

export function removeDroppedId(store, id, options) {
  if (!store || id == null || id === '') return false;
  const ids = new Set((droppedIdsDoc()[store] || []).map(String));
  if (!ids.delete(String(id))) return false;
  return saveDroppedIds(store, ids, options);
}

/** Hide a single missing-from-sync row via Clear without adding a title-wide norm. */
export function markGameClearedMissing(g, options) {
  if (!g) return;
  const key = gameKey(g);
  if (!key || isMetaPersonalKey(key)) return;
  if (!state.personal[key]) state.personal[key] = { ...PERSONAL_DEFAULT };
  state.personal[key].hidden = true;
  state.personal[key].cleared_missing = true;
  delete state.personal[key].noise_restore;
  window._dataVersion = (window._dataVersion || 0) + 1;
  personalMemo.bump();
  savePersonal();
  if (!options?.silent) flushSavePersonal();
  if (!options?.silent) scheduleDownstreamSync();
}

/** When a store returns a game again (!stale), end any prior Clear/drop state. */
export function reconcileReturnedMissingGames(games, options) {
  let changed = false;
  for (const g of games || []) {
    if (!g || g.manual || g.stale || g.store === 'nintendo') continue;
    const id = droppedIdForGame(g);
    if (id && isDroppedId(g.store, id)) {
      if (removeDroppedId(g.store, id, { silent: true })) changed = true;
    }
    const key = gameKey(g);
    const rec = state.personal[key];
    if (rec?.cleared_missing === true) {
      rec.hidden = false;
      delete rec.cleared_missing;
      changed = true;
    }
  }
  if (changed) {
    window._dataVersion = (window._dataVersion || 0) + 1;
    personalMemo.bump();
    savePersonal();
    if (!options?.silent) scheduleDownstreamSync();
  }
  return changed;
}

function isMetaPersonalKey(key) {
  return META_KEYS.has(key) || String(key).startsWith("__");
}

function normalizePersonalRecord(found) {
  return {
    status: found.status ?? "backlog",
    notes: found.notes ?? "",
    priority: found.priority ?? 0,
    hltb_override: found.hltb_override === undefined ? null : found.hltb_override,
    steam_match_override: found.steam_match_override === undefined ? null : found.steam_match_override,
    hidden: found.hidden === true,
    started_at: found.started_at ?? null,
    finished_at: found.finished_at ?? null,
    exclude_from_count: found.exclude_from_count === true,
    hidden_scope: found.hidden_scope === "store" ? "store" : null,
    noise_restore: found.noise_restore === true,
  };
}

function hiddenNormsStorageKey(wishlistRealm) {
  return wishlistRealm
    ? HIDDEN_TITLE_NORMS_WISHLIST_KEY
    : HIDDEN_TITLE_NORMS_LIBRARY_KEY;
}

function hiddenTitleNorms(wishlistRealm = false) {
  const key = hiddenNormsStorageKey(wishlistRealm);
  if (!state.personal[key]) state.personal[key] = [];
  const raw = state.personal[key];
  if (!Array.isArray(raw)) return new Set();
  return new Set(raw.filter(Boolean));
}

function saveHiddenTitleNorms(norms, options, wishlistRealm = false) {
  const key = hiddenNormsStorageKey(wishlistRealm);
  const list = [...norms].sort();
  const prev = state.personal[key];
  const same = Array.isArray(prev)
    && prev.length === list.length
    && prev.every((v, i) => v === list[i]);
  if (same) return false;
  state.personal[key] = list;
  window._dataVersion = (window._dataVersion || 0) + 1;
  personalMemo.bump();
  savePersonal();
  if (!options?.silent) scheduleDownstreamSync();
  return true;
}

/** One-shot: copy library title-norms onto wishlist set when wishlist rows already carry that hide. */
function ensureHiddenTitleNormsRealmSplit() {
  if (state.personal.__hidden_title_norms_realm_split_v1) return false;
  const libNorms = hiddenTitleNorms(false);
  const wishNorms = hiddenTitleNorms(true);
  let changed = false;
  for (const [key, rec] of Object.entries(state.personal)) {
    if (isMetaPersonalKey(key)) continue;
    if (!rec || rec.hidden !== true) continue;
    if (!isWishlistGameKey(key)) continue;
    const norm = rec.hidden_title_norm || null;
    if (!norm || !libNorms.has(norm)) continue;
    if (!wishNorms.has(norm)) {
      wishNorms.add(norm);
      changed = true;
    }
  }
  state.personal.__hidden_title_norms_realm_split_v1 = true;
  if (changed) {
    saveHiddenTitleNorms(wishNorms, { silent: true }, true);
    return true;
  }
  savePersonal();
  return false;
}

function titleNormStillUsedInRealm(norm, wishlistRealm, { exceptKey = null } = {}) {
  if (!norm) return false;
  for (const [key, rec] of Object.entries(state.personal)) {
    if (key === exceptKey) continue;
    if (isMetaPersonalKey(key)) continue;
    if (isWishlistGameKey(key) !== wishlistRealm) continue;
    if (rec?.hidden !== true) continue;
    if (rec.hidden_title_norm === norm) return true;
    const g = findGameByKey(key);
    if (g && normalizeNameForDedup(g.name) === norm) return true;
  }
  const index = getTitleKeyIndex();
  for (const key of index.get(norm) || []) {
    if (key === exceptKey) continue;
    if (isWishlistGameKey(key) !== wishlistRealm) continue;
    if (state.personal[key]?.hidden === true) return true;
  }
  return false;
}

/** Drop hide norms with no remaining hidden keys in that realm (heals pre-split pollution). */
function scrubUnusedHideNorms() {
  if (state.personal.__hidden_title_norms_scrub_unused_v1) return false;
  let changed = false;
  for (const wishlistRealm of [false, true]) {
    const norms = hiddenTitleNorms(wishlistRealm);
    let next = null;
    for (const norm of norms) {
      if (titleNormStillUsedInRealm(norm, wishlistRealm)) continue;
      if (!next) next = new Set(norms);
      next.delete(norm);
      changed = true;
    }
    if (next) saveHiddenTitleNorms(next, { silent: true }, wishlistRealm);
  }
  state.personal.__hidden_title_norms_scrub_unused_v1 = true;
  if (changed) {
    window._dataVersion = (window._dataVersion || 0) + 1;
    personalMemo.bump();
    savePersonal();
    return true;
  }
  savePersonal();
  return false;
}

export function getPersonal(g) {
  const key = gameKey(g);
  const ver = window._dataVersion || 0;
  return personalMemo.get(`${key}:${ver}`, () => {
    const found = state.personal[key] || (typeof state.personal[gameId(g)] === "object" ? state.personal[gameId(g)] : null);
    if (!found) return PERSONAL_EMPTY;
    return normalizePersonalRecord(found);
  });
}

export function hasPersonalEntry(g) {
  const key = gameKey(g);
  return !!(state.personal[key] || (typeof state.personal[gameId(g)] === "object" && state.personal[gameId(g)]));
}

// Downstream sync callbacks are registered from app.js to avoid hard cycles
// with filters-ui/picks-ui/dashboard. setPersonal triggers a debounced
// re-render of summary/picks/dashboard via these callbacks.
const downstreamCallbacks = {
  renderSummary: () => {},
  scheduleDashboardRender: () => {},
  renderPicks: () => {},
};

export function configureDownstreamSync({ renderSummary, scheduleDashboardRender, renderPicks }) {
  if (renderSummary) downstreamCallbacks.renderSummary = renderSummary;
  if (scheduleDashboardRender) downstreamCallbacks.scheduleDashboardRender = scheduleDashboardRender;
  if (renderPicks) downstreamCallbacks.renderPicks = renderPicks;
}

let _downstreamSyncTimer = null;
export function scheduleDownstreamSync() {
  clearTimeout(_downstreamSyncTimer);
  _downstreamSyncTimer = setTimeout(() => {
    noteDownstreamSync();
    downstreamCallbacks.renderSummary();
    if (state.activeView === "dashboard") downstreamCallbacks.scheduleDashboardRender();
    else downstreamCallbacks.renderPicks();
  }, 200);
}

export function mergeImportedPersonal(incoming) {
  for (const [key, val] of Object.entries(incoming || {})) {
    if (isMetaPersonalKey(key)) continue;
    if (!val || typeof val !== "object") continue;
    const existing = state.personal[key] || { ...PERSONAL_DEFAULT };
    const { tags: _ignored, ...rest } = val;
    state.personal[key] = { ...existing, ...rest };
  }
  state.personal.__migrated_v3 = true;
  state.personal.__tags_removed_v1 = true;
  window._dataVersion = (window._dataVersion || 0) + 1;
  personalMemo.bump();
  savePersonal();
  reconcileNotesAcrossTitles();
}

const DISMISSAL_MAP_KEYS = new Set(['__dismissedClaims', '__dismissedClaimKeys', '__purgedClaimKeys']);

/** Prefs that describe the live tab; never overwrite from an imported backup. */
const IMPORT_KEEP_LOCAL_PREF_KEYS = new Set([
  'activeView',
  'picksTab',
  'libraryPicksTab',
  'itchPicksTab',
  'picksCollapsed',
  'viewPicksLimits',
  'viewSorts',
  'rowHeroBackdrop',
  'rowHeroBackdropDefaulted',
  'librarySeenSeeded',
  'steamEnrichOfferSeen',
]);

function mergeDismissalMaps(baseMap, incomingMap) {
  const base = baseMap && typeof baseMap === 'object' && !Array.isArray(baseMap) ? baseMap : {};
  const incoming = incomingMap && typeof incomingMap === 'object' && !Array.isArray(incomingMap) ? incomingMap : {};
  const out = { ...base };
  for (const [key, ts] of Object.entries(incoming)) {
    if (!(key in out)) { out[key] = ts; continue; }
    const a = Number(out[key]);
    const b = Number(ts);
    if (Number.isFinite(a) && Number.isFinite(b)) {
      if (b > a) out[key] = ts;
    } else if (!Number.isFinite(a) && Number.isFinite(b)) {
      out[key] = ts;
    }
  }
  return out;
}

function mergeImportedFirstSeen(localSeen, incomingSeen) {
  const out = { ...(localSeen && typeof localSeen === 'object' ? localSeen : {}) };
  for (const [key, sv] of Object.entries(incomingSeen || {})) {
    const sn = Number(sv);
    const ln = Number(out[key]);
    if ((!Number.isFinite(sn) || sn <= 0) && Number.isFinite(ln) && ln > 0) continue;
    if (Number.isFinite(sn) && sn > 0 && Number.isFinite(ln) && ln > 0) {
      out[key] = sn >= ln ? sv : out[key];
      continue;
    }
    out[key] = sv;
  }
  return out;
}

function mergeManualGameLists(current, incoming) {
  const byKey = new Map();
  for (const g of current || []) {
    if (!g || !g.store || g.id == null) continue;
    byKey.set(`${g.store}:${g.id}`, g);
  }
  for (const g of incoming || []) {
    if (!g || !g.store || g.id == null) continue;
    const k = `${g.store}:${g.id}`;
    const prev = byKey.get(k);
    byKey.set(k, prev ? { ...prev, ...g } : g);
  }
  return [...byKey.values()];
}

function normalizeImportPayload(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const hasDocShape = (
    Object.prototype.hasOwnProperty.call(raw, 'personal')
    || Object.prototype.hasOwnProperty.call(raw, 'prefs')
    || Object.prototype.hasOwnProperty.call(raw, 'manual')
    || Object.prototype.hasOwnProperty.call(raw, 'libraryFirstSeen')
  );
  if (hasDocShape) return raw;
  return { personal: raw };
}

function mergeImportedPrefs(incomingPrefs) {
  if (!incomingPrefs || typeof incomingPrefs !== 'object' || Array.isArray(incomingPrefs)) return false;
  const cleaned = { ...incomingPrefs };
  delete cleaned.activeView;
  delete cleaned.crossStoreDedup;
  delete cleaned.hideSponsoredDeals;
  delete cleaned.itchHideNonGames;
  delete cleaned.tagFilters;
  delete cleaned.tagFilterMode;
  const merged = { ...state.prefs, ...cleaned };
  for (const key of IMPORT_KEEP_LOCAL_PREF_KEYS) {
    if (Object.prototype.hasOwnProperty.call(state.prefs, key)) {
      merged[key] = state.prefs[key];
    }
  }
  migrateColumnPrefs(merged);
  merged.picksCollapsed = merged.picksCollapsed === true;
  state.prefs = merged;
  try {
    localStorage.setItem(prefsStorageKey(), JSON.stringify(state.prefs));
  } catch { /* quota / private mode */ }
  return true;
}

/** Full personal.json document for backup or transfer (matches server PUT shape). */
export function exportPersonalDoc() {
  return {
    schema_version: 1,
    personal: JSON.parse(JSON.stringify(state.personal || {})),
    prefs: JSON.parse(JSON.stringify(state.prefs || {})),
    manual: JSON.parse(JSON.stringify(loadManualGames())),
    libraryFirstSeen: JSON.parse(JSON.stringify(state.libraryFirstSeenByKey || {})),
    exported_at: new Date().toISOString(),
  };
}

/** Merge a full personal.json backup or legacy personal-only export. */
export function mergeImportedPersonalDoc(raw) {
  const incoming = normalizeImportPayload(raw);
  if (!incoming) throw new Error('invalid personal backup');

  const incPersonal = incoming.personal && typeof incoming.personal === 'object' ? incoming.personal : {};
  for (const key of DISMISSAL_MAP_KEYS) {
    if (incPersonal[key]) {
      state.personal[key] = mergeDismissalMaps(state.personal[key], incPersonal[key]);
    }
  }
  for (const [key, val] of Object.entries(incPersonal)) {
    if (DISMISSAL_MAP_KEYS.has(key)) continue;
    if (isMetaPersonalKey(key)) {
      if (!(key in state.personal)) state.personal[key] = val;
      continue;
    }
    if (!val || typeof val !== 'object') continue;
    const existing = state.personal[key] || { ...PERSONAL_DEFAULT };
    const { tags: _ignored, ...rest } = val;
    state.personal[key] = { ...existing, ...rest };
  }
  state.personal.__migrated_v3 = true;
  state.personal.__tags_removed_v1 = true;

  let prefsChanged = false;
  if (incoming.prefs) prefsChanged = mergeImportedPrefs(incoming.prefs);

  let manualChanged = false;
  if (Array.isArray(incoming.manual) && incoming.manual.length) {
    const mergedManual = mergeManualGameLists(loadManualGames(), incoming.manual);
    saveManualGames(mergedManual);
    manualChanged = true;
  }

  let firstSeenChanged = false;
  if (incoming.libraryFirstSeen && typeof incoming.libraryFirstSeen === 'object') {
    state.libraryFirstSeenByKey = mergeImportedFirstSeen(
      state.libraryFirstSeenByKey,
      incoming.libraryFirstSeen,
    );
    saveLibraryFirstSeen(state.libraryFirstSeenByKey);
    firstSeenChanged = true;
  }

  window._dataVersion = (window._dataVersion || 0) + 1;
  personalMemo.bump();
  savePersonal();
  reconcileNotesAcrossTitles();
  if (prefsChanged || manualChanged || firstSeenChanged) personalStore.notify();
}

function noteTextForKey(key) {
  return String(state.personal[key]?.notes ?? "").trim();
}

function pickLongestNoteForKeys(keys) {
  let best = "";
  for (const key of keys) {
    const n = noteTextForKey(key);
    if (n.length > best.length) best = n;
  }
  return best;
}

function mirrorNoteToKeys(keys, note, options) {
  const text = String(note ?? "");
  let changed = false;
  for (const key of keys) {
    if (isMetaPersonalKey(key)) continue;
    if (!text && !state.personal[key]) continue;
    if (!state.personal[key]) state.personal[key] = { ...PERSONAL_DEFAULT };
    if (String(state.personal[key].notes ?? "") === text) continue;
    state.personal[key].notes = text;
    changed = true;
  }
  if (changed) {
    window._dataVersion = (window._dataVersion || 0) + 1;
    personalMemo.bump();
    savePersonal();
    if (!options?.silent) scheduleDownstreamSync();
  }
  return changed;
}

function mirrorHiddenToKeys(keys, hidden, options) {
  const flag = !!hidden;
  let changed = false;
  for (const key of keys) {
    if (isMetaPersonalKey(key)) continue;
    if (!state.personal[key]) state.personal[key] = { ...PERSONAL_DEFAULT };
    if (!flag && options?.restoreNoise) {
      const copy = findGameByKey(key);
      if (
        copy &&
        (isCatalogNoiseRow(copy) || shouldAutoHideLibraryRow(copy, { itchIsGameFn: itchIsGame })) &&
        state.personal[key].noise_restore !== true
      ) {
        state.personal[key].noise_restore = true;
        changed = true;
      }
    }
    if (state.personal[key].hidden === flag) continue;
    state.personal[key].hidden = flag;
    if (flag) {
      delete state.personal[key].noise_restore;
      if (options?.storeScope) state.personal[key].hidden_scope = "store";
      else if (options?.titleNorm) state.personal[key].hidden_title_norm = options.titleNorm;
    } else {
      if ('hidden_title_norm' in state.personal[key]) delete state.personal[key].hidden_title_norm;
      if (options?.noiseRestore) state.personal[key].noise_restore = true;
      delete state.personal[key].hidden_scope;
    }
    changed = true;
  }
  if (changed) {
    window._dataVersion = (window._dataVersion || 0) + 1;
    personalMemo.bump();
    savePersonal();
    if (!options?.silent) scheduleDownstreamSync();
  }
  return changed;
}

/** Pick the longest non-empty note per same-realm title group and mirror within that realm. */
export function reconcileNotesAcrossTitles() {
  const index = getTitleKeyIndex();
  const processed = new Set();
  let changed = false;

  const applyToRealmGroup = (keys, wishlistRealm) => {
    const realmKeys = keys.filter((k) => isWishlistGameKey(k) === wishlistRealm);
    const sig = `${wishlistRealm ? "w" : "l"}:${realmKeys.slice().sort().join("|")}`;
    if (processed.has(sig)) return;
    processed.add(sig);
    if (!realmKeys.length) return;
    const canonical = pickLongestNoteForKeys(realmKeys);
    if (mirrorNoteToKeys(realmKeys, canonical, { silent: true })) changed = true;
  };

  const applyToGroup = (keys) => {
    applyToRealmGroup(keys, false);
    applyToRealmGroup(keys, true);
  };

  for (const keys of index.values()) applyToGroup(keys);

  for (const [key] of Object.entries(state.personal)) {
    if (isMetaPersonalKey(key)) continue;
    const g = findGameByKey(key);
    if (!g) continue;
    const norm = normalizeNameForDedup(g.name);
    if (!norm) continue;
    applyToGroup(index.get(norm) || [key]);
  }

  if (changed) scheduleDownstreamSync();
  return changed;
}

export function canonicalizeNotesAcrossTitles() {
  if (state.personal.__notes_canonicalized_v1) return false;
  const changed = reconcileNotesAcrossTitles();
  state.personal.__notes_canonicalized_v1 = true;
  savePersonal();
  return changed;
}

/** One-shot: migrate key-based hidden flags into title-norm hidden set. */
export function migrateHiddenTitleNorms() {
  if (state.personal.__hidden_title_norms_migrated_v1) return false;
  const libNorms = hiddenTitleNorms(false);
  const wishNorms = hiddenTitleNorms(true);
  let changed = false;

  // Any catalog-backed hidden entry implies the title norm is hidden (per realm).
  for (const [key, rec] of Object.entries(state.personal)) {
    if (isMetaPersonalKey(key)) continue;
    if (!rec || rec.hidden !== true || rec.cleared_missing === true || rec.hidden_scope === "store") continue;
    const g = findGameByKey(key);
    if (!g) continue;
    const norm = normalizeNameForDedup(g.name);
    if (!norm) continue;
    const wish = isWishlistGameKey(key);
    const norms = wish ? wishNorms : libNorms;
    if (!norms.has(norm)) {
      norms.add(norm);
      changed = true;
    }
    if (state.personal[key] && state.personal[key].hidden_title_norm !== norm) {
      state.personal[key].hidden_title_norm = norm;
      changed = true;
    }
  }

  state.personal.__hidden_title_norms_migrated_v1 = true;
  state.personal.__hidden_title_norms_realm_split_v1 = true;
  if (changed) {
    saveHiddenTitleNorms(libNorms, { silent: true }, false);
    saveHiddenTitleNorms(wishNorms, { silent: true }, true);
    window._dataVersion = (window._dataVersion || 0) + 1;
    personalMemo.bump();
    savePersonal();
    scheduleDownstreamSync();
  } else {
    savePersonal();
  }
  return changed;
}

function applyNormSetToRealm(norms, wishlistRealm) {
  if (!norms.size) return false;
  const index = getTitleKeyIndex();
  let changed = false;
  for (const norm of norms) {
    const keys = (index.get(norm) || []).filter(
      (k) => isWishlistGameKey(k) === wishlistRealm,
    );
    if (!keys.length) continue;
    if (mirrorHiddenToKeys(keys, true, { silent: true, titleNorm: norm })) changed = true;
  }
  return changed;
}

/** Apply title-level hidden norms onto whatever keys exist in the current catalog. */
export function applyHiddenTitleNorms({ silent = false } = {}) {
  migrateHiddenTitleNorms();
  ensureHiddenTitleNormsRealmSplit();
  scrubUnusedHideNorms();
  const libChanged = applyNormSetToRealm(hiddenTitleNorms(false), false);
  const wishChanged = applyNormSetToRealm(hiddenTitleNorms(true), true);
  const changed = libChanged || wishChanged;
  if (changed && !silent) scheduleDownstreamSync();
  return changed;
}

/**
 * Unhide by personal key (catalog row or orphan). Updates the correct realm
 * title-norm set so applyHiddenTitleNorms cannot immediately re-hide.
 */
export function unhidePersonalKey(key, options) {
  if (!key || isMetaPersonalKey(key)) return;
  const g = findGameByKey(key);
  if (g) {
    setGameHidden(g, false, options);
    return;
  }
  const wishlistRealm = isWishlistGameKey(key);
  if (!state.personal[key]) return;
  const norm = state.personal[key].hidden_title_norm || null;
  if (state.personal[key].hidden !== true && !norm) return;
  state.personal[key].hidden = false;
  if ("hidden_title_norm" in state.personal[key]) {
    delete state.personal[key].hidden_title_norm;
  }
  window._dataVersion = (window._dataVersion || 0) + 1;
  personalMemo.bump();
  if (norm) {
    const norms = hiddenTitleNorms(wishlistRealm);
    if (
      norms.has(norm) &&
      !titleNormStillUsedInRealm(norm, wishlistRealm, { exceptKey: key })
    ) {
      norms.delete(norm);
      saveHiddenTitleNorms(norms, { ...options, silent: true }, wishlistRealm);
    }
  }
  savePersonal();
  if (!options?.silent) scheduleDownstreamSync();
}

/** Sync hidden flag across same-realm store copies of the same title (fixes key churn). */
export function reconcileHiddenAcrossTitles() {
  const index = getTitleKeyIndex();
  const processed = new Set();
  let changed = false;

  const applyToRealmGroup = (keys, wishlistRealm) => {
    const realmKeys = keys.filter((k) => isWishlistGameKey(k) === wishlistRealm);
    const sig = `${wishlistRealm ? "w" : "l"}:${realmKeys.slice().sort().join("|")}`;
    if (processed.has(sig)) return;
    processed.add(sig);
    const catalogKeys = realmKeys.filter((k) => findGameByKey(k));
    if (!catalogKeys.length) return;
    if (catalogKeys.some((k) => state.personal[k]?.hidden_scope === "store" || state.personal[k]?.noise_restore)) {
      return;
    }
    const anyVisible = catalogKeys.some((k) => state.personal[k]?.hidden !== true);
    const target = !anyVisible;
    if (mirrorHiddenToKeys(realmKeys, target, { silent: true })) changed = true;
  };

  const applyToGroup = (keys) => {
    applyToRealmGroup(keys, false);
    applyToRealmGroup(keys, true);
  };

  for (const keys of index.values()) applyToGroup(keys);

  for (const [key] of Object.entries(state.personal)) {
    if (isMetaPersonalKey(key)) continue;
    const g = findGameByKey(key);
    if (!g) continue;
    const norm = normalizeNameForDedup(g.name);
    if (!norm) continue;
    applyToGroup(index.get(norm) || [key]);
  }

  if (changed) scheduleDownstreamSync();
  return changed;
}

export function canonicalizeHiddenAcrossTitles() {
  if (state.personal.__hidden_mirrored_v1) return false;
  const changed = reconcileHiddenAcrossTitles();
  state.personal.__hidden_mirrored_v1 = true;
  savePersonal();
  return changed;
}

export function setPersonalByKey(key, field, value, options) {
  if (isMetaPersonalKey(key)) return;
  if (!state.personal[key]) state.personal[key] = { ...PERSONAL_DEFAULT };
  if (field === "status") {
    const prev = state.personal[key].status || "backlog";
    const now = new Date().toISOString();
    if (value === "finished" && prev !== "finished") {
      state.personal[key].finished_at = now;
    }
    if (value === "playing" && prev !== "playing" && !state.personal[key].started_at) {
      state.personal[key].started_at = now;
    }
  }
  state.personal[key][field] = value;
  if (field === "steam_match_override" && !personalStore.isProfileSwitchSaveBlocked?.()) {
    recordPendingSteamMatch(key, value);
  }
  window._dataVersion = (window._dataVersion || 0) + 1;
  personalMemo.bump();
  savePersonal();
  if (options?.silent) return;
  scheduleDownstreamSync();
}

export function setPersonal(g, field, value, options) {
  if (field === "notes") {
    // Same-realm only: wishlist notes must not rewrite owned-library notes (and
    // vice versa). Cross-store library copies still share one note.
    mirrorNoteToKeys(getSameTitleKeysInRealm(g), value, options);
    return;
  }
  if (field === "hidden") {
    const rec = getPersonal(g);
    const flag = !!value;
    if (!flag && rec.hidden_scope === "store") {
      const key = gameKey(g);
      if (!state.personal[key]) state.personal[key] = { ...PERSONAL_DEFAULT };
      state.personal[key].hidden = false;
      state.personal[key].noise_restore = true;
      delete state.personal[key].hidden_scope;
      if ("hidden_title_norm" in state.personal[key]) delete state.personal[key].hidden_title_norm;
      window._dataVersion = (window._dataVersion || 0) + 1;
      personalMemo.bump();
      savePersonal();
      if (!options?.silent) scheduleDownstreamSync();
      return;
    }
    const realmKeys = getSameTitleKeysInRealm(g);
    const wishlistRealm = isWishlistGame(g);
    const norm = normalizeNameForDedup(g?.name);
    const hideOpts = flag
      ? options
      : {
          ...options,
          restoreNoise: true,
          noiseRestore: isCatalogNoiseRow(g) || shouldAutoHideLibraryRow(g),
        };
    if (!norm) {
      mirrorHiddenToKeys(realmKeys, flag, hideOpts);
      return;
    }
    const norms = hiddenTitleNorms(wishlistRealm);
    const didChange = flag ? !norms.has(norm) : norms.has(norm);
    if (didChange) {
      if (flag) norms.add(norm);
      else norms.delete(norm);
      saveHiddenTitleNorms(norms, options, wishlistRealm);
    }
    mirrorHiddenToKeys(realmKeys, flag, { ...hideOpts, titleNorm: flag ? norm : undefined });
    return;
  }
  setPersonalByKey(gameKey(g), field, value, options);
}

export function isGameHidden(g) {
  return getPersonal(g).hidden === true;
}

export function filterOutHidden(list) {
  return list.filter(g => !isGameHidden(g));
}

/** Whether a game contributes to the headline library total. Only manual rows
 *  can opt out (via the per-row Count toggle); fetched store rows never set
 *  exclude_from_count, so this is always true for them. */
export function countsInLibraryTotal(g) {
  return getPersonal(g).exclude_from_count !== true;
}

export function filterCounted(list) {
  return list.filter(countsInLibraryTotal);
}

/** Main catalog + itch tab games, minus cross-store dupes and user-hidden rows. */
export function libraryGamesBase() {
  const itch = visibleItchGames().filter(itchIsGame);
  const main = state.allGames.filter(g => !state.crossStoreHiddenKeys.has(gameKey(g)));
  const seen = new Set();
  const out = [];
  for (const g of [...main, ...itch]) {
    const k = gameKey(g);
    if (seen.has(k)) continue;
    seen.add(k);
    out.push(g);
  }
  return filterOutHidden(out);
}

/** Visible wishlist: not user-hidden, not a cross-store dupe. Same universe as
 *  the wishlist table (minus search / deal-filter chips). */
export function wishlistGamesBase() {
  const hidden = state.wishlistCrossStoreHiddenKeys || new Set();
  return filterOutHidden(
    (state.wishlistGames || []).filter(g => !hidden.has(gameKey(g))),
  );
}

/** Visible, counted library size: drops cross-store dupes, user-hidden rows,
 *  and manual rows toggled out of the count. Single source of truth for the
 *  "of Y" denominators and headline totals. */
export function countedLibraryDenominator() {
  return filterCounted(libraryGamesBase()).length;
}

/** One-shot: seed pre-hidden defaults from former fetcher denylists. */
export function seedPreHiddenDefaults() {
  if (state.personal.__pre_hidden_v1_seeded) return false;
  let changed = false;
  for (const { key } of PRE_HIDDEN_KEYS) {
    if (state.personal[key]) continue;
    state.personal[key] = { ...PERSONAL_DEFAULT, hidden: true };
    changed = true;
  }
  state.personal.__pre_hidden_v1_seeded = true;
  window._dataVersion = (window._dataVersion || 0) + 1;
  personalMemo.bump();
  savePersonal();
  return changed;
}

function hideStoreScopedNoise(g, options) {
  const key = gameKey(g);
  if (!key || isMetaPersonalKey(key)) return false;
  if (!state.personal[key]) state.personal[key] = { ...PERSONAL_DEFAULT };
  const rec = state.personal[key];
  if (rec.hidden === true && rec.hidden_scope === "store") return false;
  rec.hidden = true;
  rec.hidden_scope = "store";
  delete rec.noise_restore;
  if ("hidden_title_norm" in rec) delete rec.hidden_title_norm;
  window._dataVersion = (window._dataVersion || 0) + 1;
  personalMemo.bump();
  savePersonal();
  if (!options?.silent) scheduleDownstreamSync();
  return true;
}

/** Apply several visibility changes and notify once before rendering. */
export function batchVisibilityChanges(fn) {
  _visibilitySuspendDepth++;
  try {
    return fn();
  } finally {
    _visibilitySuspendDepth--;
    if (!_visibilitySuspendDepth && _visibilityChangeHandler) _visibilityChangeHandler();
  }
}

/** Auto-hide catalog noise rows (streaming apps, vouchers, etc.) via personal.hidden. */
export function seedNoiseAutoHidden(games, { itchIsGameFn } = {}) {
  return batchVisibilityChanges(() => _seedNoiseAutoHidden(games, { itchIsGameFn }));
}

function _seedNoiseAutoHidden(games, { itchIsGameFn } = {}) {
  let changed = false;
  for (const g of games || []) {
    if (!g || !String(g.name || "").trim()) continue;
    const rec = getPersonal(g);
    if (rec.hidden === true) continue;
    if (rec.noise_restore) continue;
    if (!shouldAutoHideLibraryRow(g, { itchIsGameFn })) continue;
    if (isStoreSpecificLibraryNoise(g, { itchIsGameFn })) {
      if (hideStoreScopedNoise(g, { silent: true })) changed = true;
      continue;
    }
    setGameHidden(g, true, { silent: true });
    changed = true;
  }
  return changed;
}

/** True when a hidden row matches built-in library noise rules (not user preference). */
export function isLibraryNoiseEntry(entry) {
  if (!entry) return false;
  const g = entry.game;
  if (g) return isCatalogNoiseRow(g) || shouldAutoHideLibraryRow(g);
  const name = entry.fallbackName || entry.key || "";
  return shouldAutoHideByTitle(name);
}

export function countHiddenLibraryNoiseGames(games) {
  let n = 0;
  for (const g of games || []) {
    if (!g || !isGameHidden(g)) continue;
    if (isCatalogNoiseRow(g) || shouldAutoHideLibraryRow(g)) n++;
  }
  return n;
}

export function setGameHidden(g, hidden, options) {
  setPersonal(g, "hidden", !!hidden, options);
}

function entryDisplayName(entry) {
  if (entry.game?.name) return entry.game.name;
  if (entry.fallbackName) return entry.fallbackName;
  return entry.key;
}

/** Keys with user-hidden flag (game may still exist in catalog). */
export function listUserHiddenEntries({ noiseOnly = false } = {}) {
  const out = [];
  for (const [key, rec] of Object.entries(state.personal)) {
    if (isMetaPersonalKey(key)) continue;
    if (!rec || rec.hidden !== true) continue;
    const g = findGameByKey(key);
    const fallback = g ? null : getPreHiddenFallback(key);
    const entry = {
      key,
      game: g || null,
      status: rec.status || "backlog",
      notes: String(rec.notes || ""),
      fallbackName: fallback?.name || null,
      fallbackStore: fallback?.store || null,
    };
    entry.isLibraryNoise = isLibraryNoiseEntry(entry);
    if (noiseOnly && !entry.isLibraryNoise) continue;
    out.push(entry);
  }
  out.sort((a, b) => entryDisplayName(a).localeCompare(entryDisplayName(b)));
  return out;
}

export function countUserHiddenGames() {
  let n = 0;
  for (const [key, rec] of Object.entries(state.personal)) {
    if (isMetaPersonalKey(key)) continue;
    if (rec?.hidden === true) n++;
  }
  return n;
}

export function countUserHiddenLibrary() {
  let n = 0;
  for (const [key, rec] of Object.entries(state.personal)) {
    if (isMetaPersonalKey(key)) continue;
    if (rec?.hidden !== true) continue;
    if (String(key).startsWith("wishlist:")) continue;
    n++;
  }
  return n;
}

export function countUserHiddenWishlist() {
  let n = 0;
  for (const [key, rec] of Object.entries(state.personal)) {
    if (isMetaPersonalKey(key)) continue;
    if (rec?.hidden !== true) continue;
    if (!String(key).startsWith("wishlist:")) continue;
    n++;
  }
  return n;
}

/**
 * Personal keys whose game is no longer present in any loaded catalog.
 *
 * Caller MUST ensure the relevant catalogs have already loaded before acting
 * on this (auto-prune is unsafe — a partial library load would flag valid
 * data as orphan). The kebab modal exists so a human triggers cleanup
 * explicitly.
 */
export function findOrphanPersonalKeys() {
  const orphans = [];
  for (const [key, rec] of Object.entries(state.personal)) {
    if (isMetaPersonalKey(key)) continue;
    if (!rec || typeof rec !== "object") continue;
    if (findGameByKey(key)) continue;
    const status = String(rec.status || "").trim();
    const notes = String(rec.notes || "").trim();
    const hltbOverride = rec.hltb_override;
    const hasData = Boolean(
      rec.hidden === true ||
      (status && status !== "backlog") ||
      notes ||
      (hltbOverride != null && hltbOverride !== "") ||
      (rec.steam_match_override != null && rec.steam_match_override !== ""),
    );
    orphans.push({
      key,
      status: status || "backlog",
      notes,
      hltbOverride: hltbOverride ?? null,
      hasData,
    });
  }
  orphans.sort((a, b) => {
    if (a.hasData !== b.hasData) return b.hasData - a.hasData;
    return a.key.localeCompare(b.key);
  });
  return orphans;
}

export function countOrphanPersonalKeys() {
  let n = 0;
  for (const key of Object.keys(state.personal)) {
    if (isMetaPersonalKey(key)) continue;
    if (!findGameByKey(key)) n++;
  }
  return n;
}

/**
 * Delete keys from state.personal. The server's rotating backup in
 * data/personal_backups/ is the recoverability story — the next savePersonal
 * triggers a PUT which the server writes atomically with a timestamped backup.
 */
export function prunePersonalKeys(keys) {
  let removed = 0;
  for (const key of keys || []) {
    if (isMetaPersonalKey(key)) continue;
    if (key in state.personal) {
      delete state.personal[key];
      removed++;
    }
  }
  if (removed) {
    window._dataVersion = (window._dataVersion || 0) + 1;
    personalMemo.bump();
    savePersonal();
    scheduleDownstreamSync();
  }
  return removed;
}
