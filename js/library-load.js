import { state } from "./state.js";
import { countryToCurrency, normalizeCurrencyCode, setBackendDisplayCurrency } from "./currency.js";
import { escapeHtml } from "./dom-util.js";
import {
  normalizeGame,
  dedupeWithinStore,
  recomputeCrossStoreHidden,
  applyCoopOverrides,
  gameKey,
  rebuildGameKeyIndex,
  itchIsGame,
} from "./game-core.js";
import { personalStore } from "./personal-store.js";
import {
  LIBRARY_STORE_JSON,
  WISHLIST_FETCHER_JSON,
  WISHLIST_FETCHER_META_KEY,
  ENRICH_FETCHER_KEYS,
  ENRICH_RELOAD_WISHLIST_KEYS,
} from "./fetcher-registry.js";
import { noteFetcherReload, noteLibraryMerge } from "./propagation-trace.js";
import {
  applyItadPriceSnapshot,
  slimItadSnapshot,
  buildOwnedNormNames,
} from "./deals.js";
import { isItadDealsAvailable } from "./itad-deal-gate.js";
import { itadConnectionEpoch } from "./connections-status.js";
import {
  loadManualGames,
  saveLibraryFirstSeen,
  saveKnownLibraryKeys,
  bumpPersonalMemo,
  canonicalizeNotesAcrossTitles,
  applyHiddenTitleNorms,
  reconcileReturnedMissingGames,
  filterCounted,
  libraryGamesBase,
  wishlistGamesBase,
  seedNoiseAutoHidden,
} from "./personal-storage.js";
import { savePrefs } from "./prefs.js";
import { isDebugEnabled } from "./debug-overlay.js";
import {
  invalidateTableCache,
  visibleRowCountForActiveView,
} from "./table-ui.js";
import { registerLibraryLoadApi } from "./library-load-api.js";
import {
  refreshFilterUI,
  renderGenreChips,
  renderStoreChips,
  renderWishlistStoreChips,
  renderCustomListFilterChips,
  switchView,
  updateWishlistDrawerVisibility,
  applyItchTabVisibility,
} from "./filters-ui.js";
import { renderPicks } from "./picks-ui.js";
import { scheduleDashboardRender } from "./dashboard.js";
import {
  consumeItadAutoRunFlag,
  diffItadDeals,
  maybeAutoEnrichNewAdditions,
} from "./fetcher-health.js";
import {
  loadClaimableNow,
  consumeClaimsAutoRunFlag,
  diffClaims,
  loadClaimsSnapshotKeys,
  showClaimableBanner,
  saveClaimsSnapshot,
  refreshClaimableUi,
} from "./claimable.js";
import { loadSponsoredDeals } from "./sponsored-deals.js";
import { fireLibraryCountFlash } from "./library-count-animation.js";
import { itadSnapshotStorageKey } from "./profiles.js";
import { dataFetch } from "./api-client.js";
import {
  deferPicksRender,
  deferSummaryRender,
  deferTableRender,
} from "./render-gate.js";

async function refreshLibraryChromeAfterMerge() {
  if (state.activeView === "dashboard") {
    scheduleDashboardRender();
    return;
  }
  if (state.activeView === "connections") {
    deferPicksRender();
    deferSummaryRender();
    deferTableRender();
    return;
  }
  // refreshFilterUI paints summary + picks + table — avoid duplicate chrome paints.
  await refreshFilterUI({ force: true });
  if (state.activeView === "wishlist") {
    updateWishlistDrawerVisibility();
    refreshClaimableUi();
  }
}

// Module-scoped previous counts so we only animate real fetch-driven jumps.
// Null sentinels mean "first paint" — no popups on cold start, just the
// initial roll handled inside applyMegaHeroCounters.
let _prevLibraryCount = null;
let _prevWishlistCount = null;
let _prevRowCountLibrary = null;
let _prevRowCountWishlist = null;

export async function loadItadPrices() {
  if (!isItadDealsAvailable()) {
    state.libraryMeta.itad = null;
    state.itadByKey = {};
    state.itadPriceDroppedKeys = new Set();
    return;
  }
  const connectionEpoch = itadConnectionEpoch();
  const stale = () => !isItadDealsAvailable() || connectionEpoch !== itadConnectionEpoch();
  let prevByKey = {};
  try {
    const raw = localStorage.getItem(itadSnapshotStorageKey());
    if (raw) prevByKey = JSON.parse(raw)?.by_key || {};
  } catch (_) {}
  try {
    const data = await fetchLibraryJson("itad_prices.json");
    if (stale()) return;
    state.libraryMeta.itad = data || null;
    if (data?.currency) setBackendDisplayCurrency(normalizeCurrencyCode(data.currency));
    else if (data?.country) setBackendDisplayCurrency(countryToCurrency(data.country));
    const nextByKey = data?.by_key || {};
    applyItadPriceSnapshot(prevByKey, nextByKey);
    state.itadByKey = nextByKey;
    try {
      localStorage.setItem(
        itadSnapshotStorageKey(),
        JSON.stringify({
          saved_at: Date.now(),
          by_key: slimItadSnapshot(nextByKey),
        }),
      );
    } catch (_) {}
  } catch {
    if (stale()) return;
    state.libraryMeta.itad = null;
    state.itadByKey = {};
    state.itadPriceDroppedKeys = new Set();
  }
}

export function showItadAlertBanner({ newSales, newHistoricalLows }) {
  if (!isItadDealsAvailable()) return;
  const parts = [];
  if (newSales > 0)
    parts.push(`${newSales} new sale${newSales === 1 ? "" : "s"}`);
  if (newHistoricalLows > 0) {
    parts.push(
      `${newHistoricalLows} new historical low${newHistoricalLows === 1 ? "" : "s"}`,
    );
  }
  if (!parts.length) return;
  const html = `
    <div class="migration-banner-body">
      <span><strong>Prices refreshed</strong> - ${escapeHtml(parts.join(" · "))}.
        <button type="button" class="text-sky-300 hover:text-sky-200 underline ml-1" data-itad-view-deals>View deals →</button>
      </span>
      <span class="migration-banner-actions">
        <button type="button" class="fh-log-btn" data-itad-dismiss>Dismiss</button>
      </span>
    </div>`;
  // Dynamic import keeps notice-toast off the library-load critical path.
  void import("./notice-toast.js").then(({ showNoticeToast, hideNoticeToast }) => {
    const el = showNoticeToast({
      id: "itadAlertBanner",
      html,
      variant: "itad",
    });
    if (!el) return;
    el.querySelector("[data-itad-dismiss]")?.addEventListener(
      "click",
      () => {
        state.prefs.itadAlertLastDismissedAt = Date.now();
        savePrefs();
        hideNoticeToast("itadAlertBanner");
      },
      { once: true },
    );
    el.querySelector("[data-itad-view-deals]")?.addEventListener(
      "click",
      () => {
        state.prefs.itadAlertLastDismissedAt = Date.now();
        savePrefs();
        hideNoticeToast("itadAlertBanner");
        if (state.activeView !== "wishlist") {
          switchView("wishlist");
        } else {
          state.prefs.picksTab = "wishlistDeals";
          savePrefs();
          document.querySelectorAll(".pick-tab").forEach((btn) => {
            btn.classList.toggle("active", btn.dataset.tab === "wishlistDeals");
          });
          renderPicks();
        }
      },
      { once: true },
    );
  });
}

export async function loadCacheMeta(url, metaKey) {
  try {
    const res = await dataFetch(`${url}?t=${Date.now()}`);
    if (!res.ok) {
      state.libraryMeta[metaKey] = null;
      return;
    }
    const data = await res.json();
    if (data && !data.fetched_at) {
      const lm = res.headers.get("Last-Modified");
      if (lm) {
        const ts = Date.parse(lm);
        if (Number.isFinite(ts)) data.fetched_at = new Date(ts).toISOString();
      }
    }
    state.libraryMeta[metaKey] = data || null;
  } catch {
    state.libraryMeta[metaKey] = null;
  }
}

export async function loadHltbCache() {
  await loadCacheMeta("cache/hltb_map.json", "hltb");
}

export async function loadSteamReviewCache() {
  await loadCacheMeta("cache/steam_review_map.json", "steamReviews");
}

export async function loadSteamCoversMeta() {
  await loadCacheMeta("cache/cross_store_images_meta.json", "steamCovers");
}

export async function loadSteamTagsMeta() {
  await loadCacheMeta("cache/steam_tags_meta.json", "steamTags");
}

export async function loadProtondbCache() {
  await loadCacheMeta("cache/protondb_map.json", "protondb");
}

export async function loadNintendoMetaCache() {
  await loadCacheMeta("cache/nintendo_catalog_map.json", "nintendoMeta");
}

/** Snapshot library keys before a catalog rebuild so merge diff can stamp real first-seen times.
 *  Keep the first snapshot in a reload burst so a later enrich reload cannot
 *  hide the library merge diff. */
export function captureLibraryKeysBeforeMerge() {
  if (state._libraryKeysBeforeMerge instanceof Set) return;
  const itchGames = Array.isArray(state.itchGames) ? state.itchGames : [];
  state._libraryKeysBeforeMerge = new Set(
    [...state.allGames, ...itchGames].map(gameKey),
  );
}

/** Keys stamped together in one import (e.g. first Steam sync) stay baseline (div 0). */
export const BULK_FIRST_SEEN_THRESHOLD = 8;

export function shouldBaselineImportBatch(newStampCount, priorKeyCount) {
  if (newStampCount <= 1) return false;
  if (priorKeyCount === 0 && newStampCount >= BULK_FIRST_SEEN_THRESHOLD)
    return true;
  if (
    newStampCount >= BULK_FIRST_SEEN_THRESHOLD &&
    newStampCount > priorKeyCount
  )
    return true;
  return false;
}

/** Collapse first-import batches already persisted (same second, many keys).
 *  A genuine haul into an already-seeded library is left alone. */
export function repairBulkFirstSeenStamps(map) {
  if (!map || typeof map !== "object") return false;
  const totalKeys = Object.keys(map).length;
  const bySecond = new Map();
  for (const [key, val] of Object.entries(map)) {
    const n = Number(val);
    if (!Number.isFinite(n) || n <= 0) continue;
    const sec = Math.floor(n / 1000);
    if (!bySecond.has(sec)) bySecond.set(sec, []);
    bySecond.get(sec).push(key);
  }
  let changed = false;
  for (const keys of bySecond.values()) {
    if (keys.length < BULK_FIRST_SEEN_THRESHOLD) continue;
    const priorKeyCount = totalKeys - keys.length;
    if (!shouldBaselineImportBatch(keys.length, priorKeyCount)) continue;
    for (const key of keys) {
      if (map[key] !== 0) {
        map[key] = 0;
        changed = true;
      }
    }
  }
  return changed;
}

function collectMergeDiffFirstSeenKeys(priorKeys, pendingRealKeys) {
  if (!priorKeys || priorKeys.size === 0) return 0;
  const itchGames = Array.isArray(state.itchGames) ? state.itchGames : [];
  let n = 0;
  for (const g of [...state.allGames, ...itchGames]) {
    const key = gameKey(g);
    if (priorKeys.has(key)) continue;
    const cur = state.libraryFirstSeenByKey[key] ?? 0;
    if (cur > 0) continue;
    pendingRealKeys.add(key);
    n += 1;
  }
  return n;
}

function applyPendingFirstSeenStamps(pendingRealKeys, priorKeyCount) {
  const baseline = shouldBaselineImportBatch(
    pendingRealKeys.size,
    priorKeyCount,
  );
  if (baseline) return 0;
  const now = Date.now();
  for (const key of pendingRealKeys) {
    state.libraryFirstSeenByKey[key] = now;
  }
  return pendingRealKeys.size;
}

/** Stamp first-seen timestamps for library keys (silent seed on first load).
 *  Returns count of keys newly stamped with a real timestamp (0 on first seed). */
export function recordLibraryFirstSeen() {
  if (
    !state.libraryFirstSeenByKey ||
    typeof state.libraryFirstSeenByKey !== "object"
  ) {
    state.libraryFirstSeenByKey = {};
  }
  let changed = repairBulkFirstSeenStamps(state.libraryFirstSeenByKey);
  const mapWasEmpty = Object.keys(state.libraryFirstSeenByKey).length === 0;
  const seeded = !!state.prefs.librarySeenSeeded;
  // If the persisted map is empty but seeding already happened, the first-seen
  // data was lost upstream (server doc reset, or the migration path skipped
  // applyServerDoc, leaving the in-memory map empty while the prefs flag stayed
  // true). Re-seed as baseline rather than flooding "Recently added" with the
  // entire library stamped at the current time.
  const effectiveSeeded = seeded && !mapWasEmpty;
  const isReseed = seeded && mapWasEmpty;
  const priorKeys = state._libraryKeysBeforeMerge;
  const priorKeyCount = priorKeys?.size ?? 0;
  let newlyStamped = 0;
  const pendingRealKeys = new Set();
  const debugNewKeys = isDebugEnabled() && effectiveSeeded ? [] : null;
  // itch games live in state.itchGames (their own tab), not state.allGames.
  // Stamp them too so itch additions get a first-seen timestamp and can
  // surface in recents / the +N added flash instead of vanishing silently.
  const itchGames = Array.isArray(state.itchGames) ? state.itchGames : [];
  for (const g of [...state.allGames, ...itchGames]) {
    const key = gameKey(g);
    if (key in state.libraryFirstSeenByKey) {
      if (
        state.libraryFirstSeenByKey[key] === 0 &&
        priorKeys?.size > 0 &&
        !priorKeys.has(key)
      ) {
        pendingRealKeys.add(key);
      }
      continue;
    }
    state.libraryFirstSeenByKey[key] = 0;
    changed = true;
    if (effectiveSeeded) {
      pendingRealKeys.add(key);
    } else if (isReseed && priorKeys?.size > 0 && !priorKeys.has(key)) {
      pendingRealKeys.add(key);
    }
  }
  collectMergeDiffFirstSeenKeys(priorKeys, pendingRealKeys);
  const applied = applyPendingFirstSeenStamps(pendingRealKeys, priorKeyCount);
  if (applied > 0) {
    changed = true;
    newlyStamped = applied;
    if (debugNewKeys) {
      for (const key of pendingRealKeys) debugNewKeys.push(key);
    }
  }
  state._libraryKeysBeforeMerge = null;
  const currentKeys = new Set([...state.allGames, ...itchGames].map(gameKey));
  state.knownLibraryKeySet = currentKeys;
  saveKnownLibraryKeys(currentKeys);
  if (isDebugEnabled()) {
    console.debug("[baklog-recents] recordLibraryFirstSeen", {
      mapWasEmpty,
      seeded,
      effectiveSeeded,
      isReseed,
      priorKeyCount,
      pendingRealCount: pendingRealKeys.size,
      appliedRealStamps: applied,
      totalKeys: Object.keys(state.libraryFirstSeenByKey).length,
      newlyStamped,
      newlyStampedKeys: debugNewKeys ?? [],
    });
  }
  if (!state.prefs.librarySeenSeeded) {
    state.prefs.librarySeenSeeded = true;
    changed = true;
  }
  if (changed) {
    saveLibraryFirstSeen(state.libraryFirstSeenByKey);
    personalStore.notify();
  }
  if (isDebugEnabled()) {
    // Expose diagnostics on ?debug=1 so the user can inspect first-seen state
    // from the console: window.__baklogRecentsDebug()
    window.__baklogRecentsDebug = () => {
      const seen = state.libraryFirstSeenByKey || {};
      const byStore = {};
      const zeroKeys = [];
      const stampedKeys = [];
      for (const [key, val] of Object.entries(seen)) {
        const store = key.split(":")[0] || "?";
        if (!byStore[store]) byStore[store] = { zero: 0, stamped: 0 };
        if (Number(val) > 0) {
          byStore[store].stamped++;
          stampedKeys.push({ key, ts: new Date(Number(val)).toISOString() });
        } else {
          byStore[store].zero++;
          zeroKeys.push(key);
        }
      }
      return {
        totalEntries: Object.keys(seen).length,
        byStore,
        zeroCount: zeroKeys.length,
        zeroKeysSample: zeroKeys.slice(0, 20),
        stampedCount: stampedKeys.length,
        recentStamped: stampedKeys
          .sort((a, b) => b.ts.localeCompare(a.ts))
          .slice(0, 30),
      };
    };
  }
  return newlyStamped;
}

function countLibraryVisible() {
  return filterCounted(libraryGamesBase()).length;
}
function countWishlistVisible() {
  // Match table / wishlistGamesBase: drop cross-store dupes and user-hidden.
  return wishlistGamesBase().length;
}

/** When reloadGames fails (no JSON files), still mark data ready and paint empty UI. */
export async function finishEmptyLibraryLoad() {
  if (state.dashboardDataReady) return;
  window._dataVersion = (window._dataVersion || 0) + 1;
  invalidateTableCache();
  recomputeCrossStoreHidden();
  rebuildGameKeyIndex();
  state.dashboardDataReady = true;
  buildOwnedNormNames();
  _prevLibraryCount = countLibraryVisible();
  _prevWishlistCount = countWishlistVisible();
  _prevRowCountLibrary = visibleRowCountForActiveView("library");
  _prevRowCountWishlist = visibleRowCountForActiveView("wishlist");
  renderStoreChips();
  renderWishlistStoreChips();
  renderCustomListFilterChips();
  renderGenreChips();
  await refreshLibraryChromeAfterMerge();
}

let _mergeChain = Promise.resolve();

/** Serialize catalog merges so concurrent reload/manual paths cannot tear state. */
export function applyMergedLibrary(mergeKey = null) {
  const run = _mergeChain.then(() => applyMergedLibraryUnlocked(mergeKey));
  _mergeChain = run.catch(() => {});
  return run;
}

async function applyMergedLibraryUnlocked(mergeKey = null) {
  noteLibraryMerge(mergeKey);
  window._dataVersion = (window._dataVersion || 0) + 1;
  bumpPersonalMemo();
  // keepDom: clearing #tbody here collapses height and clamps scroll to top
  // before the async renderTable rebuild (fetch completion while scanning).
  invalidateTableCache({ keepDom: true });
  // Refresh the gameKey lookup before any findGameByKey consumers run — the
  // length-based fingerprint can't see same-size content swaps after a merge.
  rebuildGameKeyIndex();
  reconcileReturnedMissingGames([...state.allGames, ...(state.itchGames || [])], {
    silent: true,
  });
  recomputeCrossStoreHidden();
  state._lastNewlyAddedCount = recordLibraryFirstSeen();
  canonicalizeNotesAcrossTitles();
  applyHiddenTitleNorms({ silent: true });
  if (seedNoiseAutoHidden([...state.allGames, ...(state.itchGames || [])], {
    itchIsGameFn: itchIsGame,
  })) {
    recomputeCrossStoreHidden();
  }
  state.dashboardDataReady = true;
  buildOwnedNormNames();
  const banner = document.getElementById("bootErrorBanner");
  if (banner) {
    banner.classList.add("hidden");
    banner.innerHTML = "";
  }

  // Diff before render so the UI repaints AND we know what delta to flash.
  const libNow = countLibraryVisible();
  const wlNow = countWishlistVisible();
  const libPrev = _prevLibraryCount;
  const wlPrev = _prevWishlistCount;
  const rowLibPrev = _prevRowCountLibrary;
  const rowWlPrev = _prevRowCountWishlist;
  const rowLibNow = visibleRowCountForActiveView("library");
  const rowWlNow = visibleRowCountForActiveView("wishlist");
  _prevLibraryCount = libNow;
  _prevWishlistCount = wlNow;
  _prevRowCountLibrary = rowLibNow;
  _prevRowCountWishlist = rowWlNow;

  renderStoreChips();
  renderWishlistStoreChips();
  renderCustomListFilterChips();
  renderGenreChips();
  await refreshLibraryChromeAfterMerge();

  // Fire after the render so popup hosts exist in the DOM. Wrapped in
  // try/catch — this is pure polish; never let it break a real merge.
  // Gate the library burst on genuinely-new keys (recordLibraryFirstSeen),
  // not the raw visible-count delta: un-hiding a game, a cross-store dedup
  // change, or a wishlist->library move all bump libNow by 1 without adding a
  // real acquisition, which would flash a celebratory +1 that never shows up
  // in "Recently added".
  try {
    const newlyAdded = state._lastNewlyAddedCount ?? 0;
    if (libPrev != null && libNow > libPrev && newlyAdded > 0) {
      fireLibraryCountFlash("library", libPrev, libNow, {
        rowPrev: rowLibPrev,
        rowNext: rowLibNow,
      });
    }
    if (wlPrev != null && wlNow > wlPrev) {
      fireLibraryCountFlash("wishlist", wlPrev, wlNow, {
        rowPrev: rowWlPrev,
        rowNext: rowWlNow,
      });
    }
  } catch (err) {
    console.warn("[library-count-anim]", err);
  }

  applyItchTabVisibility();
}

export async function fetchLibraryJson(path) {
  const res = await dataFetch(`${path}?t=${Date.now()}`);
  if (!res.ok) return null;
  return res.json();
}

/** Keep the in-memory catalog when a reload misses (never wipe on a failed fetch). */
function preserveLibraryMeta(metaKey, fetched) {
  return fetched ?? state.libraryMeta[metaKey] ?? null;
}

/** Bumped at the start of reloadGames / reloadAfterFetcher so a stale await cannot clobber newer meta. */
let _loadGeneration = 0;

function beginLoadGeneration() {
  return ++_loadGeneration;
}

function isStaleLoad(gen) {
  return gen !== _loadGeneration;
}

/** Test helpers for Vitest load-generation races. */
export function _resetLoadGenerationForTests() {
  _loadGeneration = 0;
}

export function _beginLoadGenerationForTests() {
  return beginLoadGeneration();
}

export function _isStaleLoadForTests(gen) {
  return isStaleLoad(gen);
}

export { LIBRARY_STORE_JSON };

/** Pre-legacy carry catalogs may still have stale=true on disk until the next Nintendo sync. */
function nintendoLibraryRow(g) {
  const row = { ...g, store: "nintendo", id: g.id ?? g.nintendo_id };
  if (row.stale) {
    row.nintendo_legacy = true;
    delete row.stale;
    delete row.stale_since;
  }
  return normalizeGame(row);
}

export function rebuildAllGamesFromMetas() {
  const allManual = loadManualGames().map((g) => normalizeGame(g));
  const nonWishlistManual = allManual.filter((g) => !g.wishlist);
  const manualItch = nonWishlistManual.filter((g) => g.store === "itch");
  const manualLibrary = nonWishlistManual.filter((g) => g.store !== "itch");
  const {
    steam: steamData,
    gog,
    psn,
    epic,
    amazon,
    nintendo,
    xbox,
    battlenet,
    ubisoft,
    itch,
    humble,
    ea,
  } = state.libraryMeta;
  const sources = [
    (steamData?.games || []).map((g) =>
      normalizeGame({ ...g, store: g.store || "steam", id: g.id ?? g.appid }),
    ),
    (gog?.games || []).map((g) =>
      normalizeGame({ ...g, store: "gog", id: g.id ?? g.gog_id }),
    ),
    (psn?.games || []).map((g) =>
      normalizeGame({ ...g, store: "psn", id: g.id ?? g.psn_id }),
    ),
    (epic?.games || []).map((g) =>
      normalizeGame({ ...g, store: "epic", id: g.id }),
    ),
    (amazon?.games || []).map((g) =>
      normalizeGame({ ...g, store: "amazon", id: g.id ?? g.amazon_id }),
    ),
    (nintendo?.games || []).map(nintendoLibraryRow),
    (xbox?.games || []).map((g) =>
      normalizeGame({ ...g, store: "xbox", id: g.id ?? g.xbox_title_id }),
    ),
    (battlenet?.games || []).map((g) =>
      normalizeGame({ ...g, store: "battlenet", id: g.id ?? g.battlenet_id }),
    ),
    (ubisoft?.games || []).map((g) =>
      normalizeGame({ ...g, store: "ubisoft", id: g.id ?? g.ubisoft_id }),
    ),
    (humble?.games || []).map((g) =>
      normalizeGame({
        ...g,
        store: "humble",
        id: g.id ?? `humble-${g.humble_id}`,
      }),
    ),
    (ea?.games || []).map((g) =>
      normalizeGame({ ...g, store: "ea", id: g.id ?? g.ea_id }),
    ),
    manualLibrary,
  ];
  state.allGames = sources.flatMap(dedupeWithinStore).map(applyCoopOverrides);
  state.itchGames = dedupeWithinStore([
    ...(itch?.games || []).map((g) =>
      normalizeGame({ ...g, store: "itch", id: g.id ?? g.itch_id }),
    ),
    ...manualItch,
  ]).map(applyCoopOverrides);
}

export function rebuildWishlistFromMetas() {
  const allManual = loadManualGames().map((g) => normalizeGame(g));
  const manualWishlist = allManual.filter((g) => !!g.wishlist);
  const {
    wishlist,
    wishlistGog,
    wishlistEpic,
    wishlistPsn,
    wishlistUbisoft,
    wishlistXbox,
    wishlistNintendo,
    wishlistHumble,
  } = state.libraryMeta;
  const fetchedWishlist = [
    ...(wishlist?.games || []).map((g) =>
      normalizeGame({ ...g, store: "wishlist", id: g.id ?? g.appid }),
    ),
    ...(wishlistGog?.games || []).map((g) =>
      normalizeGame({
        ...g,
        store: "wishlist",
        id: `gog-${g.id ?? g.gog_id}`,
        wishlist_store: "gog",
      }),
    ),
    ...(wishlistEpic?.games || []).map((g) =>
      normalizeGame({
        ...g,
        store: "wishlist",
        id: g.id ?? `epic-${g.epic_namespace}:${g.epic_offer_id}`,
        wishlist_store: "epic",
      }),
    ),
    ...(wishlistPsn?.games || []).map((g) =>
      normalizeGame({
        ...g,
        store: "wishlist",
        id: g.id ?? `psn-${g.psn_product_id}`,
        wishlist_store: "psn",
      }),
    ),
    ...(wishlistUbisoft?.games || []).map((g) =>
      normalizeGame({
        ...g,
        store: "wishlist",
        id: g.id ?? `ubisoft-${g.ubisoft_product_id}`,
        wishlist_store: "ubisoft",
      }),
    ),
    ...(wishlistXbox?.games || []).map((g) =>
      normalizeGame({
        ...g,
        store: "wishlist",
        id: g.id ?? `xbox-${g.xbox_product_id}`,
        wishlist_store: "xbox",
      }),
    ),
    ...(wishlistNintendo?.games || []).map((g) =>
      normalizeGame({
        ...g,
        store: "wishlist",
        id: g.id ?? `nintendo-${g.nintendo_product_id}`,
        wishlist_store: "nintendo",
      }),
    ),
    ...(wishlistHumble?.games || []).map((g) =>
      normalizeGame({
        ...g,
        store: "wishlist",
        id: g.id ?? `humble-${g.humble_product_id}`,
        wishlist_store: "humble",
      }),
    ),
  ];
  state.wishlistGames = [...fetchedWishlist, ...manualWishlist];
}

export async function reloadAllLibraryStoreFiles(loadGen = null) {
  captureLibraryKeysBeforeMerge();
  const entries = await Promise.all(
    Object.entries(LIBRARY_STORE_JSON).map(async ([metaKey, file]) => {
      try {
        const data = await fetchLibraryJson(file);
        return [metaKey, preserveLibraryMeta(metaKey, data)];
      } catch {
        return [metaKey, state.libraryMeta[metaKey] ?? null];
      }
    }),
  );
  if (loadGen != null && isStaleLoad(loadGen)) return;
  for (const [metaKey, data] of entries) state.libraryMeta[metaKey] = data;
  rebuildAllGamesFromMetas();
}

export async function reloadAllWishlistStoreFiles(loadGen = null) {
  const entries = await Promise.all(
    Object.entries(WISHLIST_FETCHER_JSON).map(async ([fetcherKey, file]) => {
      const metaKey = WISHLIST_FETCHER_META_KEY[fetcherKey];
      try {
        const data = await fetchLibraryJson(file);
        return [metaKey, preserveLibraryMeta(metaKey, data)];
      } catch {
        return [metaKey, state.libraryMeta[metaKey] ?? null];
      }
    }),
  );
  if (loadGen != null && isStaleLoad(loadGen)) return;
  for (const [metaKey, data] of entries) state.libraryMeta[metaKey] = data;
  rebuildWishlistFromMetas();
}

export async function reloadAfterFetcher(key) {
  const gen = beginLoadGeneration();
  noteFetcherReload(key);
  if (key === "itad") {
    const prevByKey = { ...state.itadByKey };
    const wasAuto = consumeItadAutoRunFlag();
    await loadItadPrices();
    if (isStaleLoad(gen)) return;
    await reloadAllWishlistStoreFiles(gen);
    if (isStaleLoad(gen)) return;
    if (wasAuto) {
      const diff = diffItadDeals(prevByKey, state.itadByKey);
      if (diff.newSales > 0 || diff.newHistoricalLows > 0) {
        showItadAlertBanner(diff);
      }
    }
  } else if (ENRICH_FETCHER_KEYS.has(key)) {
    await reloadAllLibraryStoreFiles(gen);
    if (isStaleLoad(gen)) return;
    if (ENRICH_RELOAD_WISHLIST_KEYS.has(key)) {
      await reloadAllWishlistStoreFiles(gen);
      if (isStaleLoad(gen)) return;
    }
    if (key === "hltb") await loadHltbCache();
    if (key === "steamReviews") await loadSteamReviewCache();
    if (key === "steamCovers") await loadSteamCoversMeta();
    if (key === "steamTags") await loadSteamTagsMeta();
    if (key === "protondb") await loadProtondbCache();
    if (key === "nintendoMeta") await loadNintendoMetaCache();
    if (isStaleLoad(gen)) return;
  } else if (key === "claims") {
    const wasAuto = consumeClaimsAutoRunFlag();
    const prevKeys = loadClaimsSnapshotKeys();
    await loadClaimableNow();
    if (isStaleLoad(gen)) return;
    const { newCount } = diffClaims(prevKeys, state.claimableFeed?.items || []);
    if (wasAuto && newCount > 0) showClaimableBanner(newCount);
    saveClaimsSnapshot(state.claimableFeed?.items || []);
    refreshClaimableUi();
  } else if (WISHLIST_FETCHER_JSON[key]) {
    const metaKey = WISHLIST_FETCHER_META_KEY[key];
    const data = await fetchLibraryJson(WISHLIST_FETCHER_JSON[key]);
    if (isStaleLoad(gen)) return;
    state.libraryMeta[metaKey] = preserveLibraryMeta(metaKey, data);
    rebuildWishlistFromMetas();
  } else if (LIBRARY_STORE_JSON[key]) {
    captureLibraryKeysBeforeMerge();
    const data = await fetchLibraryJson(LIBRARY_STORE_JSON[key]);
    if (isStaleLoad(gen)) return;
    state.libraryMeta[key] = preserveLibraryMeta(key, data);
    rebuildAllGamesFromMetas();
  } else {
    await reloadGames();
    return;
  }
  if (isStaleLoad(gen)) return;
  await applyMergedLibrary(key);
  if (isStaleLoad(gen)) return;
  const newCount = state._lastNewlyAddedCount ?? 0;
  if (LIBRARY_STORE_JSON[key] && !ENRICH_FETCHER_KEYS.has(key)) {
    void maybeAutoEnrichNewAdditions(newCount).catch(() => {});
  }
  if (key === "steam") {
    void import("./library-watch.js").then((m) => m.onSteamCatalogReloaded());
    // First Steam success: one-time enrich offer (newCount is 0 on seed).
    void import("./steam-enrich-offer.js")
      .then((m) => m.maybeShowSteamEnrichOffer())
      .catch(() => {});
  }
}

export async function reloadGames() {
  const gen = beginLoadGeneration();
  const [
    steam,
    gog,
    psn,
    epic,
    amazon,
    nintendo,
    itch,
    xbox,
    battlenet,
    ubisoft,
    humble,
    ea,
    wishlist,
    wishlistGog,
    wishlistEpic,
    wishlistPsn,
    wishlistUbisoft,
    wishlistXbox,
    wishlistNintendo,
    wishlistHumble,
  ] = await Promise.all([
    fetchLibraryJson("games_steam.json"),
    fetchLibraryJson("games_gog.json"),
    fetchLibraryJson("games_psn.json"),
    fetchLibraryJson("games_epic.json"),
    fetchLibraryJson("games_amazon.json"),
    fetchLibraryJson("games_nintendo.json"),
    fetchLibraryJson("games_itch.json"),
    fetchLibraryJson("games_xbox.json"),
    fetchLibraryJson("games_battlenet.json"),
    fetchLibraryJson("games_ubisoft.json"),
    fetchLibraryJson("games_humble.json"),
    fetchLibraryJson("games_ea.json"),
    fetchLibraryJson("games_wishlist.json"),
    fetchLibraryJson("games_wishlist_gog.json"),
    fetchLibraryJson("games_wishlist_epic.json"),
    fetchLibraryJson("games_wishlist_psn.json"),
    fetchLibraryJson("games_wishlist_ubisoft.json"),
    fetchLibraryJson("games_wishlist_xbox.json"),
    fetchLibraryJson("games_wishlist_nintendo.json"),
    fetchLibraryJson("games_wishlist_humble.json"),
  ]);
  if (isStaleLoad(gen)) return;
  if (
    !steam &&
    !gog &&
    !psn &&
    !epic &&
    !amazon &&
    !nintendo &&
    !itch &&
    !xbox &&
    !battlenet &&
    !ubisoft &&
    !humble &&
    !ea
  )
    throw new Error("No library files found");
  state.libraryMeta.steam = preserveLibraryMeta("steam", steam);
  state.libraryMeta.gog = preserveLibraryMeta("gog", gog);
  state.libraryMeta.psn = preserveLibraryMeta("psn", psn);
  state.libraryMeta.epic = preserveLibraryMeta("epic", epic);
  state.libraryMeta.amazon = preserveLibraryMeta("amazon", amazon);
  state.libraryMeta.nintendo = preserveLibraryMeta("nintendo", nintendo);
  state.libraryMeta.itch = preserveLibraryMeta("itch", itch);
  state.libraryMeta.xbox = preserveLibraryMeta("xbox", xbox);
  state.libraryMeta.battlenet = preserveLibraryMeta("battlenet", battlenet);
  state.libraryMeta.ubisoft = preserveLibraryMeta("ubisoft", ubisoft);
  state.libraryMeta.humble = preserveLibraryMeta("humble", humble);
  state.libraryMeta.ea = preserveLibraryMeta("ea", ea);
  captureLibraryKeysBeforeMerge();
  rebuildAllGamesFromMetas();
  state.libraryMeta.wishlist = preserveLibraryMeta("wishlist", wishlist);
  state.libraryMeta.wishlistGog = preserveLibraryMeta(
    "wishlistGog",
    wishlistGog,
  );
  state.libraryMeta.wishlistEpic = preserveLibraryMeta(
    "wishlistEpic",
    wishlistEpic,
  );
  state.libraryMeta.wishlistPsn = preserveLibraryMeta(
    "wishlistPsn",
    wishlistPsn,
  );
  state.libraryMeta.wishlistUbisoft = preserveLibraryMeta(
    "wishlistUbisoft",
    wishlistUbisoft,
  );
  state.libraryMeta.wishlistXbox = preserveLibraryMeta(
    "wishlistXbox",
    wishlistXbox,
  );
  state.libraryMeta.wishlistNintendo = preserveLibraryMeta(
    "wishlistNintendo",
    wishlistNintendo,
  );
  state.libraryMeta.wishlistHumble = preserveLibraryMeta(
    "wishlistHumble",
    wishlistHumble,
  );
  rebuildWishlistFromMetas();
  await Promise.all([
    loadItadPrices(),
    loadSponsoredDeals(),
    loadHltbCache(),
    loadSteamReviewCache(),
    loadSteamCoversMeta(),
    loadSteamTagsMeta(),
    loadProtondbCache(),
    loadNintendoMetaCache(),
  ]);
  if (isStaleLoad(gen)) return;
  await applyMergedLibrary();
  if (isStaleLoad(gen)) return;
  // Load claimables after buildOwnedNormNames() so owned-library games are
  // filtered on the first paint, not briefly shown until merge completes.
  await loadClaimableNow();
  if (isStaleLoad(gen)) return;
  saveClaimsSnapshot(state.claimableFeed?.items || []);
  if (state.activeView === "wishlist") refreshClaimableUi();
  void import("./library-watch.js").then((m) => m.onSteamCatalogReloaded());
}

export function refreshAfterManualChange() {
  captureLibraryKeysBeforeMerge();
  const allManual = loadManualGames().map((g) => normalizeGame(g));
  const manualWishlist = allManual.filter((g) => !!g.wishlist);
  const nonWishlistManual = allManual.filter((g) => !g.wishlist);
  // Manual entries added under the itch.io platform belong in the itch tab
  // (state.itchGames), matching where fetched store === "itch" rows live.
  // Without this they leak into the Library catalog and never show on the itch tab.
  const manualItch = nonWishlistManual.filter((g) => g.store === "itch");
  const manualLibrary = nonWishlistManual.filter((g) => g.store !== "itch");
  const nonManualLibrary = state.allGames.filter((g) => !g.manual);
  state.allGames = [
    ...nonManualLibrary,
    ...dedupeWithinStore(manualLibrary).map(applyCoopOverrides),
  ];
  const fetchedWishlist = state.wishlistGames.filter((g) => !g.manual);
  state.wishlistGames = [...fetchedWishlist, ...manualWishlist];
  const fetchedItch = state.itchGames.filter((g) => !g.manual);
  state.itchGames = [
    ...fetchedItch,
    ...dedupeWithinStore(manualItch).map(applyCoopOverrides),
  ];
  void applyMergedLibrary();
}

registerLibraryLoadApi({ refreshAfterManualChange });

/** @internal test helper — wait for queued merges to settle. */
export function whenLibraryMergesIdle() {
  return _mergeChain;
}
