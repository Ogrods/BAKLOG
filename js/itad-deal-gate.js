/**
 * Native store sales can power deal cards, steals, picks, and spotlight.
 * ITAD still gates historical lows and the cross-store Price line.
 */
import { isItadDealsAvailable, itadConnectionEpoch } from './connections-status.js';
import { state } from './state.js';
import { savePrefs } from './prefs.js';
import { applyColumnVisibility } from './table-columns.js';
import { wishlistGamesBase } from './personal-storage.js';

export { isItadDealsAvailable };

let _lastItadAvailable = null;
let _lastItadEpoch = null;
let _invalidateTable = null;

/** table-ui registers synchronous invalidation without creating an import cycle. */
export function registerItadTableInvalidation(fn) {
  _invalidateTable = fn;
}

function invalidateItadTables() {
  if (typeof window !== 'undefined') {
    window._dataVersion = (window._dataVersion || 0) + 1;
  }
  if (_invalidateTable) _invalidateTable();
}

/** Reset connect-edge tracking (Vitest). */
export function _resetItadDealGateForTests() {
  _lastItadAvailable = null;
  _lastItadEpoch = null;
}

/** Clear ITAD-only deal filters. Native On sale, steals, and price prefs stay. */
export function clearItadDealPrefs() {
  let changed = false;
  if (state.prefs.dealHistoricalLowOnly) {
    state.prefs.dealHistoricalLowOnly = false;
    changed = true;
  }
  if (changed) savePrefs();
  return changed;
}

export function wishlistRowHasNativePrice(g) {
  if (!g) return false;
  if (g.discount_percent != null && Number(g.discount_percent) > 0) return true;
  if (g.discount_percent === 0 && g.price) return true;
  const price = g.price;
  if (price == null) return false;
  return String(price).trim() !== '';
}

/** True when the price column should render on the wishlist table. */
export function isWishlistPriceColumnAvailable() {
  if (isItadDealsAvailable()) return true;
  return wishlistGamesBase().some(wishlistRowHasNativePrice);
}

/** Deal radar, picks, and spotlight: ITAD or any native store price. */
export function isWishlistDealSurfacesAvailable() {
  return isWishlistPriceColumnAvailable();
}

/**
 * Reconcile DOM + prefs when ITAD connect state changes.
 * Reloads itad_prices.json when ITAD becomes connected (or meta is still null)
 * so a boot race that wiped libraryMeta.itad before auth arrived can heal.
 * @param {{ rerender?: boolean }} [options]
 */
export async function syncItadDealSurfaces(options = {}) {
  const available = isItadDealsAvailable();
  const prev = _lastItadAvailable;
  const epoch = itadConnectionEpoch();
  const hadItadData = !!(state.libraryMeta?.itad || Object.keys(state.itadByKey || {}).length);
  const changed = prev === null
    ? available || hadItadData
    : prev !== available || (_lastItadEpoch !== null && _lastItadEpoch !== epoch);
  _lastItadAvailable = available;
  _lastItadEpoch = epoch;

  if (typeof document !== 'undefined') {
    const dealSurfaces = isWishlistDealSurfacesAvailable();
    document.documentElement.dataset.itadDeals = available ? '1' : '0';
    document.getElementById('dashboardWishlistStats')?.classList.toggle('hidden', !dealSurfaces);
    // Wishlist Deals is a wishlist-only pick tab. Never unhide it on library/itch
    // (updateViewChrome awaits this after updatePickTabsVisibility).
    const showWishlistDeals = dealSurfaces && state.activeView === 'wishlist';
    document.querySelector('[data-tab="wishlistDeals"]')?.classList.toggle('hidden', !showWishlistDeals);
    document.getElementById('wishlistItadCta')?.classList.toggle('hidden', available);
  }

  if (!available && prev !== false) {
    clearItadDealPrefs();
  }
  if (!available) {
    // Native deal surfaces stay up after disconnect. Drop cached ITAD so
    // cards cannot keep showing that provider's cuts and historical lows.
    if (state.libraryMeta) state.libraryMeta.itad = null;
    state.itadByKey = {};
    state.itadPriceDroppedKeys = new Set();
  }

  if (changed) invalidateItadTables();

  applyColumnVisibility(state.activeView);

  // Boot races reloadGames (loadItadPrices) with initConnections. If library
  // load wins while ITAD is still disconnected, meta is wiped; auth-status
  // must reload prices (stubItadConnected already did this explicitly).
  const needsPriceReload = available && (changed || prev !== true || !state.libraryMeta?.itad);
  const metaBeforeReload = state.libraryMeta?.itad || null;
  const priceReload = needsPriceReload
    ? import('./library-load.js')
      .then((m) => m.loadItadPrices())
      .then(() => {
        if (epoch !== itadConnectionEpoch() || !isItadDealsAvailable()) return;
        const loaded = (state.libraryMeta?.itad || null) !== metaBeforeReload;
        if (changed || loaded) invalidateItadTables();
        if (typeof document === 'undefined') return;
        // Prices arrive after the immediate render on connect.
        if ((changed || loaded) && (options.rerender !== false || (changed && state.dashboardDataReady))) {
          renderItadSurfaces(true);
        }
        return import('./fetcher/render/dashboard.js')
          .then((m) => {
            try { m.renderDashboardFetcherHealth?.(); } catch (_) { /* not mounted */ }
          })
          .catch(() => {});
      })
      .catch(() => {})
    : Promise.resolve();

  if (options.rerender === false || typeof document === 'undefined') {
    await priceReload;
    return;
  }

  renderItadSurfaces(changed);
  await priceReload;
}

function renderItadSurfaces(includeOtherViews = false) {
  if (state.activeView === 'wishlist') {
    void import('./filters-ui.js').then((m) => {
      m.renderSummary();
      m.updateWishlistDrawerVisibility();
      m.updatePickTabsVisibility();
    });
    void import('./picks-ui.js').then((m) => m.renderPicks());
    void import('./table-ui.js').then((m) => m.renderTable?.());
  } else if (state.activeView === 'dashboard') {
    void import('./dashboard.js').then((m) => m.scheduleDashboardRender?.());
  } else if (includeOtherViews && state.activeView === 'library') {
    void import('./filters-ui.js').then((m) => m.renderSummary());
    void import('./table-ui.js').then((m) => m.renderTable?.());
  } else if (includeOtherViews && state.activeView === 'connections') {
    void import('./render-gate.js').then((m) => {
      m.deferTableRender();
      m.deferPicksRender();
      m.deferSummaryRender();
    });
  }
}
