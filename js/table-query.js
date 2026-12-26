/**
 * Pure filter/sort for the library table (main thread + worker).
 */

import {
  state,
  ITCH_NON_GAME_CLASSIFICATIONS,
  isCleanupCandidateFromParts,
} from './state.js';
// Genre canonicalization is single-sourced from genres.js (a worker-safe,
// DOM-free module) so the worker/table path can never drift from the genre
// filter chips / dashboard genre breakdown. See tests/table-query-parity.test.js.
import { gameMatchesGenreFilters } from './genres.js';
import { isItadDealsAvailable, visibleItchGames } from './connections-status.js';
import { mcOffsetFor, scoreInfo, scoreValue } from './score.js';
import { countryToCurrency, displayCurrency as currentDisplayCurrency } from './currency.js';

const HLTB_BUCKETS_QUERY = [
  { minExclusive: null, maxInclusive: 2 },
  { minExclusive: 2, maxInclusive: 5 },
  { minExclusive: 5, maxInclusive: 10 },
  { minExclusive: 10, maxInclusive: 20 },
  { minExclusive: 20, maxInclusive: 40 },
  { minExclusive: 40, maxInclusive: null },
];

const WORKER_THRESHOLD = 500;
let _worker = null;
let _workerGen = 0;

export function escapeAttr(s) {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
}

/**
 * Snapshot the 6 in-flight filter controls.
 *
 * Reads from the supplied `sessionPrefs` object — typically `state.sessionPrefs`.
 * Pass it explicitly so this module stays importable from the worker (which
 * has no DOM and no live `state` reference).
 */
export function collectTableParams(sessionPrefs) {
  const s = sessionPrefs || {};
  return {
    q: String(s.search || '').trim().toLowerCase(),
    status: s.statusFilter || '',
    unplayed: !!s.unplayedOnly,
    earlyAccess: !!s.earlyAccessOnly,
    staleOnly: !!s.staleOnly,
    minRating: +(s.minRating || 0),
    maxHours: s.maxHours == null ? 200 : +s.maxHours,
  };
}

const COOP_FILTER_MODES = new Set(['off', 'any', 'online', 'local', 'both']);

/** @returns {'off'|'any'|'online'|'local'|'both'} */
export function resolveCoopFilterMode(prefs) {
  const m = prefs?.coopFilterMode;
  if (COOP_FILTER_MODES.has(m)) return m;
  if (prefs?.coopAny) return 'any';
  return 'off';
}

export function passesCoopFilter(g, mode) {
  if (mode === 'off') return true;
  if (mode === 'any') return !!(g.coop_online || g.coop_local);
  if (mode === 'online') return !!g.coop_online;
  if (mode === 'local') return !!g.coop_local;
  if (mode === 'both') return !!(g.coop_online && g.coop_local);
  return true;
}

export function isEarlyAccess(g) {
  if (!g) return false;
  if (g.early_access === true) return true;
  const tokens = [...(g.genres || []), ...(g.tags || [])];
  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i];
    if (typeof t === 'string' && t.toLowerCase().includes('early access')) return true;
  }
  return false;
}

function gameStore(g) {
  return g.store || 'steam';
}

function gameId(g) {
  return g.id ?? g.appid ?? g.gog_id ?? g.psn_id ?? g.epic_catalog_id ?? g.amazon_id
    ?? g.nintendo_id ?? g.itch_id ?? g.xbox_title_id ?? g.battlenet_id ?? g.ubisoft_id ?? g.humble_id ?? g.ea_id;
}

export function gameKey(g) {
  return `${gameStore(g)}:${gameId(g)}`;
}

function normalizeGame(g) {
  if (g.store && g.id != null) return g;
  return { ...g, store: gameStore(g), id: gameId(g) };
}

export function normalizeNameForDedup(name) {
  return String(name || '')
    .toLowerCase()
    .replace(/[\u2122\u00ae\u00a9]/g, '')
    .replace(/[^a-z0-9]+/g, ' ')
    .replace(/\b(remastered|edition|complete|gold|definitive|enhanced|classic|goty|of the year|game of the year|special|standard|deluxe|collection|anthology|pack|the)\b/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function getPersonalRecord(personal, g) {
  const key = gameKey(g);
  const found = personal[key] || (typeof personal[gameId(g)] === 'object' ? personal[gameId(g)] : null);
  if (!found) {
    return { status: 'backlog', notes: '', priority: 0, hltb_override: null, hidden: false };
  }
  return {
    status: found.status ?? 'backlog',
    notes: found.notes ?? '',
    priority: found.priority ?? 0,
    hltb_override: found.hltb_override ?? null,
    hidden: found.hidden === true,
  };
}

function hasPersonalEntry(personal, g) {
  const key = gameKey(g);
  return !!(personal[key] || (typeof personal[gameId(g)] === 'object' && personal[gameId(g)]));
}

export function hltbMain(personal, g) {
  const p = getPersonalRecord(personal, g);
  if (p.hltb_override != null && p.hltb_override !== '') return +p.hltb_override;
  return g.hltb_main_hours;
}

/** Same contract as game-core ratingValue; `opts` comes from ctx.scoreOpts. */
export function ratingValue(g, opts = {}) {
  return scoreValue(g, opts);
}

/** Score options snapshot for a query (serializable for the worker). */
export function scoreOptionsFromState(state) {
  return {
    mcFallback: state.prefs?.mcScoreFallback !== false,
    mcOffset: mcOffsetFor(state.allGames, typeof window !== 'undefined' ? window._dataVersion || 0 : 0),
  };
}

export function parseReleaseForSort(d) {
  const t = Date.parse(d || '');
  return Number.isNaN(t) ? 0 : t;
}

function parseReleaseYear(d) {
  if (!d) return null;
  const s = String(d);
  const m = s.match(/\b(19\d{2}|20\d{2}|21\d{2})\b/);
  if (m) return parseInt(m[1], 10);
  const t = Date.parse(s);
  if (!Number.isNaN(t)) return new Date(t).getUTCFullYear();
  return null;
}

function matchesReleaseYearFilter(g, filterVal) {
  if (!filterVal) return true;
  const y = parseReleaseYear(g.release_date);
  if (y == null) return false;
  const decade = /^(\d{4})s$/.exec(filterVal);
  if (decade) {
    const start = parseInt(decade[1], 10);
    return y >= start && y <= start + 9;
  }
  if (/^\d{4}$/.test(filterVal)) return y === parseInt(filterVal, 10);
  return true;
}

function parsePriceLike(v) {
  if (v == null) return null;
  if (typeof v === 'number') return v;
  if (/^\s*free\s*$/i.test(String(v))) return 0;
  // Mirror deals.parsePriceLike: drop grouping commas so ¥9,000 compares as 9000.
  const normalized = String(v).replace(/,(?=\d{3}(?:\D|$))/g, '');
  const m = normalized.match(/-?\d+(?:\.\d+)?/);
  return m ? parseFloat(m[0]) : null;
}

let _workerItadAvailable = null;

/** Worker receives the main thread's ITAD connection state with each query. */
export function setWorkerItadAvailable(available) {
  _workerItadAvailable = !!available;
}

function itadLookupAllowed() {
  return _workerItadAvailable ?? isItadDealsAvailable();
}

function getItadForGame(itadByKey, g) {
  if (!itadLookupAllowed() || !itadByKey) return null;
  const key = gameKey(g);
  if (itadByKey[key]) return itadByKey[key];
  const ng = normalizeGame(g);
  if (ng.store === 'steam' || ng.store === 'wishlist') {
    return itadByKey[`steam:${ng.id}`] || itadByKey[`wishlist:${ng.id}`] || null;
  }
  return null;
}

function normalizeRowCurrency(code) {
  const raw = String(code || '').trim().toUpperCase();
  return /^[A-Z]{3}$/.test(raw) ? raw : '';
}

export function comparableStorePrice(g, displayCcy) {
  const disp = normalizeRowCurrency(displayCcy);
  if (g?.price_amount != null && Number.isFinite(Number(g.price_amount))) {
    return Number(g.price_amount);
  }
  const rowCur = normalizeRowCurrency(g?.currency);
  if (rowCur && disp && rowCur !== disp) return null;
  return parsePriceLike(g.price);
}

function isWishlistRow(g) {
  return !!(g && (g.store === 'wishlist' || g.wishlist_store || g.manual));
}

export function nativeDiscountPercent(g) {
  if (g?.price_unverified_since) return 0;
  return Number(g?.discount_percent) || 0;
}

export function itadDiscountPercent(itadByKey, g) {
  const itad = getItadForGame(itadByKey, g);
  if (!itad || itad.price == null) return 0;
  return Number(itad.cut) || 0;
}

/** Display-only amounts when the store currency could not be converted. */
export function originalCurrencyPrice(g, price, displayCcy) {
  if (!g || price != null) return null;
  const cur = normalizeRowCurrency(g.currency);
  const disp = normalizeRowCurrency(displayCcy);
  if (!cur || !disp || cur === disp) return null;
  const original = parsePriceLike(g.price);
  if (original == null || !Number.isFinite(original)) return null;
  return {
    originalPrice: original,
    originalRegular: parsePriceLike(g.price_initial),
    originalCurrency: cur,
  };
}

export function getNativeDealInfo(g, displayCcy) {
  if (!g) return null;
  const price = comparableStorePrice(g, displayCcy);
  const cut = nativeDiscountPercent(g);
  const hasPrice = g.price != null && String(g.price).trim() !== '';
  if (price == null && !cut && !hasPrice && g.discount_percent == null) return null;
  return {
    price, cut, isHistoricalLow: false,
    ...(g.price_unverified_since ? { unverified: true } : {}),
    ...originalCurrencyPrice(g, price, displayCcy),
  };
}

export function isWishlistOnSale(itadByKey, g) {
  if (nativeDiscountPercent(g) > 0 || itadDiscountPercent(itadByKey, g) > 0) return true;
  return visibleCrossStoreOffers(g).some(o =>
    nativeDiscountPercent(o) > 0 || itadDiscountPercent(itadByKey, o) > 0);
}

function cheaperDealPrice(a, b) {
  const left = a != null && Number.isFinite(Number(a)) ? Number(a) : null;
  const right = b != null && Number.isFinite(Number(b)) ? Number(b) : null;
  if (left == null) return right;
  if (right == null) return left;
  return Math.min(left, right);
}

export function nativeSaleUsable(native) {
  return !!(native && !native.unverified && (native.price != null || native.cut || native.originalPrice != null));
}

function finiteAmount(v) {
  if (v == null || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

/** Shared by display and worker queries. First candidate wins exact ties. */
export function selectBestDeal(candidates, displayCcy) {
  const list = candidates.filter(Boolean);
  if (!list.length) return null;
  const sales = list.filter(d => Number(d.cut) > 0);
  const pool = sales.length ? sales : list;
  let best = pool[0];
  for (let i = 1; i < pool.length; i++) {
    if (dealBeats(pool[i], best, displayCcy)) best = pool[i];
  }
  return best;
}

function dealBeats(a, b, displayCcy) {
  const aCur = normalizeRowCurrency(a.currency || displayCcy);
  const bCur = normalizeRowCurrency(b.currency || displayCcy);
  const aPrice = finiteAmount(a.price);
  const bPrice = finiteAmount(b.price);
  const aCut = Number(a.cut) || 0;
  const bCut = Number(b.cut) || 0;

  if (aPrice != null && bPrice != null && (!aCur || !bCur || aCur === bCur)) {
    if (aPrice !== bPrice) return aPrice < bPrice;
    return aCut > bCut;
  }
  // Prefer a price in the display currency over an unconverted one.
  const disp = normalizeRowCurrency(displayCcy);
  const aComparable = aPrice != null && (!aCur || !disp || aCur === disp);
  const bComparable = bPrice != null && (!bCur || !disp || bCur === disp);
  if (aComparable !== bComparable) return aComparable;

  const aOriginal = finiteAmount(a.originalPrice);
  const bOriginal = finiteAmount(b.originalPrice);
  if (aOriginal != null && bOriginal != null && a.originalCurrency === b.originalCurrency) {
    if (aOriginal !== bOriginal) return aOriginal < bOriginal;
  }
  return aCut > bCut;
}

/** Historical-low flags for a native price, based on the price actually displayed. */
export function qualifiedHistoricalLows(native, itad, displayCcy) {
  const none = { isHistoricalLow: false, isHistoricalLowYear: false, lowKind: null };
  if (!native || !itad) return none;
  const price = finiteAmount(native.price);
  if (price == null) return none;
  const nativeCur = normalizeRowCurrency(native.currency || displayCcy);
  const itadCur = normalizeRowCurrency(itad.currency || displayCcy);
  if (nativeCur && itadCur && nativeCur !== itadCur) return none;

  const allLow = finiteAmount(itad.historyLowAll);
  const yearLow = finiteAmount(itad.historyLowYear);
  const itadPrice = finiteAmount(itad.price);
  const notAboveItad = itadPrice != null && price <= itadPrice + 0.009;

  const itadAll = itad.lowKind === 'all' || (itad.isHistoricalLow && !itad.isHistoricalLowYear);
  const isAll = allLow != null ? price <= allLow + 0.01 : !!(itadAll && notAboveItad);
  const isYear = !isAll && (yearLow != null
    ? price <= yearLow + 0.01
    : !!(itad.isHistoricalLowYear && notAboveItad));
  return {
    isHistoricalLow: isAll || isYear,
    isHistoricalLowYear: isYear,
    lowKind: isAll ? 'all' : isYear ? 'year' : null,
  };
}

let _ignoreCrossStoreOffers = false;

function crossStoreOffers(g) {
  if (_ignoreCrossStoreOffers || !g?._crossStoreOffers) return [];
  return g._crossStoreOffers;
}

let _queryPersonal = null;

export function visibleCrossStoreOffers(g) {
  const offers = crossStoreOffers(g);
  if (!offers.length) return offers;
  if (!_queryPersonal && state.activeView === 'wishlist' && state.prefs?.wishlistStoreFilter) return [];
  const personal = _queryPersonal || state.personal || {};
  return offers.filter(o => !getPersonalRecord(personal, o).hidden);
}

export function getDealInfo(itadByKey, g, displayCcy) {
  const itad = getItadForGame(itadByKey, g);
  const toItadDeal = (entry) => entry && entry.price != null
    ? {
        source: 'itad',
        price: entry.price,
        currency: entry.currency || undefined,
        cut: entry.cut || 0,
        // Mirror deals.js getDealInfo: a 1-year low counts as a historical low for
        // the wishlist "historical low only" filter and sort, so the worker/table
        // path agrees with the dashboard steals card.
        isHistoricalLow: !!entry.is_historical_low || !!entry.is_historical_low_year,
        isHistoricalLowYear: !!entry.is_historical_low_year,
        lowKind: entry.is_historical_low ? 'all' : entry.is_historical_low_year ? 'year' : null,
        historyLowAll: entry.history_low_all ?? null,
        historyLowYear: entry.history_low_year ?? null,
      }
    : null;
  const itadDeal = toItadDeal(itad);
  const native = getNativeDealInfo(g, displayCcy);
  const nativeOk = nativeSaleUsable(native);
  const candidates = [itadDeal, nativeOk ? native : null];
  for (const offer of visibleCrossStoreOffers(g)) {
    const other = getNativeDealInfo(offer, displayCcy);
    if (nativeSaleUsable(other) && other.cut > 0) candidates.push(other);
    const otherItad = toItadDeal(getItadForGame(itadByKey, offer));
    if (otherItad && otherItad.cut > 0) candidates.push(otherItad);
  }
  const best = selectBestDeal(candidates, displayCcy);
  if (!best) return null;
  if (best.source === 'itad') return best;
  const history = itadDeal || candidates.find(d => d?.source === 'itad') || null;
  if (!history) return best;
  return { ...best, ...qualifiedHistoricalLows(best, history, displayCcy) };
}

export function wishlistFilterPrice(itadByKey, g, displayCcy) {
  if (isWishlistRow(g)) {
    const native = comparableStorePrice(g, displayCcy);
    const itad = getItadForGame(itadByKey, g);
    let cheapest = cheaperDealPrice(native, itad?.price);
    for (const offer of visibleCrossStoreOffers(g)) {
      if (nativeDiscountPercent(offer) > 0) {
        cheapest = cheaperDealPrice(cheapest, comparableStorePrice(offer, displayCcy));
      }
      const otherItad = getItadForGame(itadByKey, offer);
      if (otherItad && Number(otherItad.cut) > 0) {
        cheapest = cheaperDealPrice(cheapest, otherItad.price);
      }
    }
    if (cheapest != null) return cheapest;
  }
  const d = getDealInfo(itadByKey, g, displayCcy);
  if (d && d.price != null) return d.price;
  return comparableStorePrice(g, displayCcy);
}

export function isOwnedByTitle(ownedNormNames, name) {
  const n = normalizeNameForDedup(name);
  return !!(n && ownedNormNames.has(n));
}

/** Mirror deals.js isStealDeal for the worker/table path (same rating + cut/low gate). */
export function isStealDealCtx(ctx, g) {
  const d = getDealInfo(ctx.itadByKey, g, ctx.displayCurrency);
  if (!d) return false;
  const cut = d.cut || 0;
  if (cut <= 0) return false;
  const score = scoreInfo(g, ctx.scoreOpts);
  // `shown`, not the calibrated `value`: a deal must clear 80 on the number the row displays.
  if (!score.credible || score.shown < 80) return false;
  return cut >= 50 || d.isHistoricalLow;
}

export function passesDealFilters(ctx, g) {
  const { prefs, ownedNormNames, itadByKey, displayCurrency: displayCcy } = ctx;
  if (prefs.dealHideOwned && isOwnedByTitle(ownedNormNames, g.name)) return false;
  if (prefs.dealStealsOnly && !isStealDealCtx(ctx, g)) return false;
  const d = getDealInfo(itadByKey, g, displayCcy);
  const onSale = prefs.dealOnSaleOnly;
  const lowOnly = prefs.dealHistoricalLowOnly;
  const minCut = +(prefs.dealMinDiscount || 0);
  const maxPrice = +(prefs.dealMaxPrice ?? 100);
  const cut = effectiveDiscountPercent(ctx, g);
  if (onSale && cut <= 0) return false;
  if (lowOnly && !(d && d.isHistoricalLow)) return false;
  if (minCut > 0 && cut < minCut) return false;
  if (maxPrice < 100) {
    const price = wishlistFilterPrice(itadByKey, g, displayCcy);
    if (price == null) {
      if (g.manual && cut > 0) return true;
      return false;
    }
    if (price > maxPrice) return false;
  }
  return true;
}

/**
 * Combined playtime for a row, honoring cross-store dedup aggregation.
 * `ctx.combinedPlaytime` is built fresh per query (Map on main thread, hydrated
 * from an array of entries inside the worker — see queryGamesAsync + the worker
 * bridge). Falls back to the row's own `playtime_minutes` when no aggregate.
 */
function rowPlaytime(ctx, g) {
  const entry = ctx?.combinedPlaytime?.get(gameKey(g));
  if (entry != null) return entry;
  return Math.max(0, Number(g.playtime_minutes) || 0);
}

export function isCleanupCandidate(ctx, g) {
  const p = getPersonalRecord(ctx.personal, g);
  const explicitBacklog = hasPersonalEntry(ctx.personal, g) && p.status === 'backlog';
  const norm = normalizeNameForDedup(g.name);
  const played = rowPlaytime(ctx, g) > 0 || !!(norm && ctx.playedTitleNorms?.has(norm));
  const score = scoreInfo(g, ctx.scoreOpts);
  const rating = score.credible ? score.value : 0;
  const releaseMs = parseReleaseForSort(g.release_date);
  return isCleanupCandidateFromParts({ explicitBacklog, played, rating, releaseMs });
}

export function itchIsGame(g) {
  const c = g.classification;
  if (!c || c === 'game') return true;
  return !ITCH_NON_GAME_CLASSIFICATIONS.has(c);
}

export function priorityScore(ctx, g) {
  const review = scoreInfo(g, ctx.scoreOpts).value;
  if (review == null) return null;
  const h = hltbMain(ctx.personal, g) || 20;
  return review / Math.log2(h + 2);
}

export function effectiveDiscountPercent(ctx, g) {
  return Math.max(
    nativeDiscountPercent(g),
    itadDiscountPercent(ctx.itadByKey, g),
    getDealInfo(ctx.itadByKey, g, ctx.displayCurrency)?.cut || 0,
  );
}

export function effectiveSortPrice(ctx, g) {
  return wishlistFilterPrice(ctx.itadByKey, g, ctx.displayCurrency);
}

function passesSearchQuery(g, p, q) {
  if (g.name.toLowerCase().includes(q)) return true;
  const notes = String(p.notes || "").toLowerCase();
  if (notes.includes(q)) return true;
  return false;
}

function matchesStoreFilter(view, g, store) {
  if (view === 'wishlist') {
    const target = g.wishlist_store || g.store_target || (g.manual ? 'manual' : 'steam');
    return target === store;
  }
  return gameStore(g) === store;
}

/** Rows belonging to the selected store, before other table filters.
 *  Store-specific views include rows hidden by cross-store deduplication. */
export function storeFilteredBaseRows(state, view) {
  const store = view === 'wishlist'
    ? state.prefs?.wishlistStoreFilter
    : view === 'library' ? state.prefs?.storeFilter : '';
  if (!store) return null;
  const source = (view === 'wishlist' ? state.wishlistGames : state.allGames) || [];
  const personal = state.personal || {};
  return source.filter(g =>
    !getPersonalRecord(personal, g).hidden && matchesStoreFilter(view, g, store));
}

function passesFilter(ctx, g) {
  const { view, prefs, params, personal, hiddenKeys } = ctx;
  const ng = normalizeGame(g);
  const p = getPersonalRecord(personal, g);
  if (p.hidden) return false;
  if (view === 'library') {
    if (prefs.storeFilter && !matchesStoreFilter('library', g, prefs.storeFilter)) return false;
    if (prefs.releaseYearFilter && !matchesReleaseYearFilter(g, prefs.releaseYearFilter)) return false;
    if (!prefs.storeFilter && hiddenKeys.has(gameKey(g))) return false;
    if (ctx.customListKeySet && !ctx.customListKeySet.has(gameKey(g))) return false;
  }
  if (view === 'wishlist') {
    if (prefs.wishlistStoreFilter && !matchesStoreFilter('wishlist', g, prefs.wishlistStoreFilter)) return false;
    if (!prefs.wishlistStoreFilter && hiddenKeys && hiddenKeys.has(gameKey(g))) return false;
    if (!passesDealFilters(ctx, g)) return false;
  }
  if (view === 'itch' && ctx.sessionPrefs?.itchHideNonGames && !itchIsGame(g)) return false;
  if (ctx.cleanupModeActive && view === 'library' && !isCleanupCandidate(ctx, g)) return false;
  if (params.q && !passesSearchQuery(g, p, params.q)) return false;
  if ((view === 'library' || view === 'itch') && params.status) {
    if (params.status === '__none__') {
      if (hasPersonalEntry(personal, g)) return false;
    } else if (params.status === 'backlog') {
      if (hasPersonalEntry(personal, g) && p.status !== 'backlog') return false;
    } else if (p.status !== params.status) {
      return false;
    }
  }
  if (view === 'wishlist' && params.status) {
    if (params.status === '__none__') {
      if (hasPersonalEntry(personal, g)) return false;
    } else if (params.status === 'backlog') {
      if (hasPersonalEntry(personal, g) && p.status !== 'backlog') return false;
    } else if (p.status !== params.status) {
      return false;
    }
  }
  if (params.unplayed && rowPlaytime(ctx, g) > 0) return false;
  if (params.earlyAccess && !isEarlyAccess(g)) return false;
  if (params.staleOnly && !g.stale) return false;
  if (!passesCoopFilter(g, resolveCoopFilterMode(prefs))) return false;
  // Not gated on review count: the filter compares against the score the row shows
  // (raw Metacritic for fallback rows, not the calibrated sort value).
  const rating = scoreInfo(g, ctx.scoreOpts).shown ?? 0;
  if (params.minRating > 0 && rating < params.minRating) return false;
  const h = hltbMain(personal, g);
  if (params.maxHours < 200 && h != null && h > params.maxHours) return false;
  if (prefs.hltbBucket != null && HLTB_BUCKETS_QUERY[prefs.hltbBucket]) {
    if (h == null) return false;
    const b = HLTB_BUCKETS_QUERY[prefs.hltbBucket];
    if (b.minExclusive != null && h <= b.minExclusive) return false;
    if (b.maxInclusive != null && h > b.maxInclusive) return false;
  }
  const genres = prefs.genreFilters || [];
  if (genres.length && !gameMatchesGenreFilters(g, genres, prefs.genreFilterMode)) return false;
  return true;
}

function sortCompare(ctx, a, b) {
  const { sortKey, sortDir, personal } = ctx;
  const pa = getPersonalRecord(personal, a);
  const pb = getPersonalRecord(personal, b);
  let va;
  let vb;
  switch (sortKey) {
    case 'status': va = pa.status; vb = pb.status; break;
    case 'priority_score': va = priorityScore(ctx, a); vb = priorityScore(ctx, b); break;
    case 'steam_review_percent': va = scoreInfo(a, ctx.scoreOpts).value; vb = scoreInfo(b, ctx.scoreOpts).value; break;
    case 'metacritic_score': va = a.metacritic_score || null; vb = b.metacritic_score || null; break;
    case 'last_played': va = a.last_played || 0; vb = b.last_played || 0; break;
    case 'release_date': va = parseReleaseForSort(a.release_date); vb = parseReleaseForSort(b.release_date); break;
    case 'hltb_main_hours': va = hltbMain(personal, a); vb = hltbMain(personal, b); break;
    case 'discount_percent': va = effectiveDiscountPercent(ctx, a); vb = effectiveDiscountPercent(ctx, b); break;
    case 'deal_price': va = effectiveSortPrice(ctx, a); vb = effectiveSortPrice(ctx, b); break;
    case 'playtime_minutes': va = rowPlaytime(ctx, a); vb = rowPlaytime(ctx, b); break;
    default: va = a[sortKey]; vb = b[sortKey];
  }
  if (va == null) va = sortDir > 0 ? Infinity : -Infinity;
  if (vb == null) vb = sortDir > 0 ? Infinity : -Infinity;
  if (typeof va === 'string') return sortDir * va.localeCompare(vb);
  return sortDir * (va - vb);
}

function customListFilterKeysFromPrefs(prefs) {
  const val = prefs?.customListFilter;
  if (val == null || val === '') return null;
  const idx = Number(val);
  if (!Number.isInteger(idx) || idx < 0 || idx > 2) return null;
  const lists = prefs?.customLists;
  if (!Array.isArray(lists) || !lists[idx]) return [];
  const keys = lists[idx].keys;
  return Array.isArray(keys) ? keys.filter(k => typeof k === 'string' && k.trim()) : [];
}

export function buildQueryContext(state, params) {
  const itadAvailable = isItadDealsAvailable();
  const itadMeta = itadAvailable ? state.libraryMeta?.itad : null;
  let displayCurrency = currentDisplayCurrency();
  if (itadMeta?.currency) {
    const c = String(itadMeta.currency).trim().toUpperCase();
    if (/^[A-Z]{3}$/.test(c)) displayCurrency = c;
  } else if (itadMeta?.country) {
    displayCurrency = countryToCurrency(itadMeta.country);
  }
  return {
    view: state.activeView,
    displayCurrency,
    prefs: state.prefs,
    // Session-scoped prefs (itchHideNonGames, crossStoreDedup) — serialize across
    // to the worker so passesFilter() can read them on the off-main-thread path too.
    sessionPrefs: { ...(state.sessionPrefs || {}) },
    params,
    personal: state.personal,
    hiddenKeys: state.activeView === 'wishlist'
      ? state.wishlistCrossStoreHiddenKeys
      : state.crossStoreHiddenKeys,
    ownedNormNames: state.ownedNormNames,
    itadAvailable,
    itadByKey: itadAvailable ? state.itadByKey : {},
    cleanupModeActive: state.cleanupModeActive,
    sortKey: state.sortKey,
    sortDir: state.sortDir,
    // Map<gameKey, totalMinutes> — only populated for cross-store dedup
    // representatives. Used by rowPlaytime() so the worker path stays
    // consistent with the main-thread display.
    combinedPlaytime: combinedPlaytimeLookup(state),
    playedTitleNorms: state.playedTitleNorms,
    customListFilterKeys: customListFilterKeysFromPrefs(state.prefs),
    scoreOpts: scoreOptionsFromState(state),
  };
}

function combinedPlaytimeLookup(state) {
  const src = state.crossStorePlaytimeByKey;
  if (!src || src.size === 0) return new Map();
  const out = new Map();
  for (const [key, entry] of src) out.set(key, entry.total);
  return out;
}

export function querySourceForView(state) {
  if (state.activeView === 'wishlist') return state.wishlistGames;
  if (state.activeView === 'itch') return visibleItchGames();
  return state.allGames;
}

export function queryGames(payload) {
  const ctx = payload.ctx;
  const prevIgnore = _ignoreCrossStoreOffers;
  const prevPersonal = _queryPersonal;
  _ignoreCrossStoreOffers = ctx.view === 'wishlist' && !!ctx.prefs?.wishlistStoreFilter;
  _queryPersonal = ctx.personal || {};
  try {
    return runQueryGames(payload);
  } finally {
    _ignoreCrossStoreOffers = prevIgnore;
    _queryPersonal = prevPersonal;
  }
}

function runQueryGames(payload) {
  const ctx = payload.ctx;
  if (ctx.customListFilterKeys != null && !ctx.customListKeySet) {
    ctx.customListKeySet = new Set(ctx.customListFilterKeys);
  }
  const source = payload.source;
  const wantIndices = !!payload.returnIndices;
  const filtered = [];
  const indices = wantIndices ? [] : null;
  for (let i = 0; i < source.length; i++) {
    const g = source[i];
    if (passesFilter(ctx, g)) {
      filtered.push(g);
      if (indices) indices.push(i);
    }
  }
  if (indices) {
    indices.sort((ia, ib) => sortCompare(ctx, source[ia], source[ib]));
    return { list: indices.map((i) => source[i]), indices };
  }
  filtered.sort((a, b) => sortCompare(ctx, a, b));
  return filtered;
}

/** Dev: sibling js/; built chunks live under dist/js/chunks/ so use fixed dist/js path. */
function tableQueryWorkerUrl() {
  if (import.meta.url.includes('/dist/js/')) {
    return '/dist/js/table-query.worker.js';
  }
  return new URL('./table-query.worker.js', import.meta.url);
}

function invalidateWorker() {
  if (_worker) {
    try {
      _worker.terminate();
    } catch {
      /* ignore */
    }
  }
  _worker = null;
}

function getWorker() {
  if (_worker) return _worker;
  try {
    _worker = new Worker(tableQueryWorkerUrl(), { type: 'module' });
    _worker.addEventListener('error', () => {
      invalidateWorker();
    }, { once: true });
  } catch {
    _worker = null;
    return null;
  }
  return _worker;
}

export function queryGamesAsync(state, params) {
  const source = querySourceForView(state);
  const baseCtx = buildQueryContext(state, params);
  const payload = {
    source,
    ctx: {
      ...baseCtx,
      hiddenKeys: [
        ...(state.activeView === 'wishlist'
          ? state.wishlistCrossStoreHiddenKeys
          : state.crossStoreHiddenKeys),
      ],
      ownedNormNames: [...state.ownedNormNames],
      // Maps don't survive structured clone for our worker bridge cleanly when
      // we treat the payload as opaque, so flatten to entries; the worker
      // rebuilds the Map on the other side.
      combinedPlaytime: [...baseCtx.combinedPlaytime],
      playedTitleNorms: [...state.playedTitleNorms],
    },
  };
  if (source.length < WORKER_THRESHOLD) {
    return Promise.resolve(queryGames({
      source,
      ctx: {
        ...payload.ctx,
        hiddenKeys: state.activeView === 'wishlist'
          ? state.wishlistCrossStoreHiddenKeys
          : state.crossStoreHiddenKeys,
        ownedNormNames: state.ownedNormNames,
        combinedPlaytime: baseCtx.combinedPlaytime,
      },
    }));
  }
  const worker = getWorker();
  if (!worker) {
    return Promise.resolve(queryGames({ source, ctx: buildQueryContext(state, params) }));
  }
  const id = ++_workerGen;
  return new Promise((resolve, reject) => {
    const onMessage = (ev) => {
      if (ev.data?.id !== id) return;
      worker.removeEventListener('message', onMessage);
      worker.removeEventListener('error', onError);
      const indices = ev.data.indices || [];
      resolve(indices.map(i => source[i]));
    };
    const onError = (err) => {
      worker.removeEventListener('message', onMessage);
      worker.removeEventListener('error', onError);
      invalidateWorker();
      reject(err);
    };
    worker.addEventListener('message', onMessage);
    worker.addEventListener('error', onError);
    worker.postMessage({ id, payload });
  });
}