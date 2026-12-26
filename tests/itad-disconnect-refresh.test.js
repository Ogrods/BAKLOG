import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { state } from '../js/state.js';
import { setAuthStatusSnapshot } from '../js/connections-status.js';
import { syncItadDealSurfaces, _resetItadDealGateForTests } from '../js/itad-deal-gate.js';
import { loadItadPrices } from '../js/library-load.js';
import * as apiClient from '../js/api-client.js';
import { getDealInfo, getItadForGame, itadPriceDropped } from '../js/deals.js';
import * as query from '../js/table-query.js';
import { renderTable, tableFingerprint, isViewCached, clearQueryResultCache } from '../js/table-ui.js';
import { dashboardFingerprint } from '../js/dashboard.js';
import { renderPicks } from '../js/picks-ui.js';
import { displayCurrency } from '../js/currency.js';
import { dismissSponsoredDeal, __resetDismissedSponsorsForTest, __setSponsorsForTest } from '../js/sponsored-deals.js';
import * as authGate from '../js/auth-gate.js';
import { itadSnapshotStorageKey } from '../js/profiles.js';

const connect = () => setAuthStatusSnapshot([{ key: 'itad', status: 'connected' }]);
const disconnect = () => setAuthStatusSnapshot([{ key: 'itad', status: 'disconnected' }]);

let fixture;
const game = () => ({ store: 'wishlist', id: '101', name: 'Alpha Quest', wishlist_store: 'steam' });

function setPrices(entry = { price: 9.99, regular: 19.99, cut: 50, shop: 'GOG', is_historical_low: true }, currency = 'USD') {
  fixture = { fetched_at: '2026-11-26T12:00:00Z', currency, by_key: { 'wishlist:101': entry } };
  state.libraryMeta.itad = fixture;
  state.itadByKey = fixture.by_key;
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((a, b) => { resolve = a; reject = b; });
  return { promise, resolve, reject };
}

beforeEach(() => {
  localStorage.clear();
  _resetItadDealGateForTests();
  __resetDismissedSponsorsForTest();
  __setSponsorsForTest({ version: 2, ads: {}, locations: {} });
  vi.spyOn(authGate, 'isPro').mockReturnValue(false);
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
  connect();
  state.activeView = 'wishlist';
  state.allGames = [];
  state.itchGames = [];
  state.wishlistGames = [game()];
  state.personal = {};
  state.prefs = { dealOnSaleOnly: true, viewPicksLimits: { wishlist: 16 }, quickWinMaxHours: 15 };
  state.sessionPrefs = { crossStoreDedup: true, search: '' };
  state.crossStoreHiddenKeys = new Set();
  state.wishlistCrossStoreHiddenKeys = new Set();
  state.wishlistCrossStoreOwnedStores = new Map();
  state.ownedNormNames = new Set();
  state.itadPriceDroppedKeys = new Set();
  state.playedTitleNorms = new Set();
  state.sortKey = 'name';
  state.sortDir = 1;
  state.selectedKeys = new Set();
  state.dashboardDataReady = true;
  setPrices();
  clearQueryResultCache();
  vi.spyOn(apiClient, 'dataFetch').mockImplementation(async (url) => {
    if (String(url).includes('itad_prices.json')) return { ok: true, json: async () => fixture };
    return { ok: false, json: async () => null };
  });
  document.body.innerHTML = `
    <div id="pickMeta"></div><div id="picksGrid"></div>
    <div id="rowCount"></div><div id="rowCountTop"></div>
    <div id="bulkBar" class="hidden"><span id="bulkCount"></span></div>
    <nav id="alphaNav"></nav>
    <div id="tableShell"><div id="tableWrap"><table class="games-table">
      <thead><th id="statusHeader">Status</th><th id="priceHeader">Price</th></thead>
      <tbody id="tbody"></tbody>
    </table></div></div>`;
});

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
  _resetItadDealGateForTests();
  __setSponsorsForTest({ version: 2, ads: {}, locations: {} });
});

describe('ITAD connection gating', () => {
  it('ignores retained ITAD data in every lookup once disconnected', () => {
    const g = state.wishlistGames[0];
    state.itadPriceDroppedKeys = new Set(['wishlist:101']);
    state.libraryMeta.itad = { ...fixture, currency: 'EUR' };
    expect(getItadForGame(g)?.price).toBe(9.99);
    disconnect();

    expect(getItadForGame(g)).toBeNull();
    expect(getDealInfo(g)).toBeNull();
    expect(itadPriceDropped(g)).toBe(false);
    const ctx = query.buildQueryContext(state, query.collectTableParams(state.sessionPrefs));
    expect(query.getDealInfo(ctx.itadByKey, g, ctx.displayCurrency)).toBeNull();
    expect(query.queryGames({ source: [g], ctx })).toEqual([]);
    expect(displayCurrency()).toBe('USD');
    expect(ctx.displayCurrency).toBe('USD');
  });

  it.each(['resolve', 'reject'])('discards an in-flight response (%s) after disconnect', async (outcome) => {
    const pending = deferred();
    apiClient.dataFetch.mockImplementation(async () => {
      await pending.promise;
      return { ok: true, json: async () => fixture };
    });
    const loading = loadItadPrices();
    disconnect();
    await syncItadDealSurfaces({ rerender: false });
    if (outcome === 'resolve') pending.resolve();
    else pending.reject(new Error('network'));
    await loading;
    expect(state.itadByKey).toEqual({});
    expect(state.libraryMeta.itad).toBeNull();
    expect(localStorage.getItem(itadSnapshotStorageKey())).toBeNull();
  });

  it('discards an old response after disconnect and reconnect', async () => {
    const pending = deferred();
    const old = { fetched_at: '2026-01-01T00:00:00Z', by_key: { 'wishlist:101': { price: 1, cut: 90 } } };
    apiClient.dataFetch.mockImplementationOnce(async () => {
      await pending.promise;
      return { ok: true, json: async () => old };
    });
    const loading = loadItadPrices();
    disconnect();
    await syncItadDealSurfaces({ rerender: false });
    connect();
    await syncItadDealSurfaces({ rerender: false });
    expect(state.itadByKey['wishlist:101'].price).toBe(9.99);
    pending.resolve();
    await loading;
    expect(state.itadByKey['wishlist:101'].price).toBe(9.99);
  });

  it('invalidates and rerenders the table on disconnect and connect', async () => {
    await syncItadDealSurfaces({ rerender: false });
    await renderTable({ force: true });
    expect(state._visibleList).toHaveLength(1);

    let version = window._dataVersion || 0;
    disconnect();
    await syncItadDealSurfaces();
    expect(window._dataVersion || 0).toBeGreaterThan(version);
    await vi.waitFor(() => expect(state._visibleList).toEqual([]));
    expect(document.getElementById('tbody').textContent).not.toContain('Alpha Quest');

    version = window._dataVersion || 0;
    const pending = deferred();
    apiClient.dataFetch.mockImplementation(async () => {
      await pending.promise;
      return { ok: true, json: async () => fixture };
    });
    connect();
    const syncing = syncItadDealSurfaces();
    expect(window._dataVersion || 0).toBeGreaterThan(version);
    await new Promise(r => setTimeout(r, 20));
    pending.resolve();
    await syncing;
    await vi.waitFor(() => expect(state._visibleList).toHaveLength(1));
    expect(document.getElementById('tbody').textContent).toContain('Alpha Quest');
  });

  it('does not reuse query results cached before a connection change', async () => {
    await syncItadDealSurfaces({ rerender: false });
    await renderTable({ force: true });
    const before = tableFingerprint();
    expect(isViewCached('wishlist', before)).toBe(true);
    disconnect();
    await syncItadDealSurfaces({ rerender: false });
    expect(isViewCached('wishlist', tableFingerprint())).toBe(false);
    await renderTable();
    expect(state._visibleList).toEqual([]);
  });
});

describe('deal render signatures', () => {
  const changes = [
    ['currency', () => { state.libraryMeta.itad = { ...state.libraryMeta.itad, currency: 'EUR' }; }],
    ['regular price', () => { state.itadByKey['wishlist:101'].regular = 29.99; }],
    ['price drop badge', () => { state.itadPriceDroppedKeys = new Set(['wishlist:101']); }],
    ['historical low kind', () => {
      Object.assign(state.itadByKey['wishlist:101'], { is_historical_low: false, is_historical_low_year: true });
    }],
    ['owned badge', () => { state.ownedNormNames = new Set(['alpha quest']); }],
  ];

  it.each(changes)('dashboard refreshes when %s changes', (_name, change) => {
    const before = dashboardFingerprint();
    change();
    expect(dashboardFingerprint()).not.toBe(before);
  });

  it.each(changes)('picks refresh when %s changes', (_name, change) => {
    renderPicks();
    const grid = document.getElementById('picksGrid');
    const before = grid.querySelector('.pick-card');
    expect(before).toBeTruthy();
    change();
    renderPicks();
    expect(grid.querySelector('.pick-card')).not.toBe(before);
  });

  it('dashboard refreshes when the selected discount changes independently', () => {
    state.wishlistGames[0] = { ...game(), price: '$15.00', discount_percent: 90 };
    state.itadByKey['wishlist:101'] = { price: 15, regular: 40, cut: 90, shop: 'Steam' };
    const before = dashboardFingerprint();
    // The maximum discount stays 90%, while the displayed discount changes.
    state.itadByKey['wishlist:101'].cut = 80;
    expect(dashboardFingerprint()).not.toBe(before);
  });

  it('checks deal signatures when a sponsor is dismissed', () => {
    __setSponsorsForTest({
      version: 2,
      ads: {
        'ad-test': {
          kind: 'sponsor', title: 'Rustbloom', tagline: 'On sale', cta: 'Grab it',
          url: 'https://example.com/deal', enabled: true, discount: 50, price_sale: 9.99, price_base: 19.99,
        },
      },
      locations: { 'wish-pick': ['ad-test'] },
    });
    state.wishlistGames = Array.from({ length: 20 }, (_, i) => ({
      store: 'wishlist', id: String(200 + i), name: `Quest ${String.fromCharCode(65 + i)}`, wishlist_store: 'steam',
    }));
    state.itadByKey = Object.fromEntries(state.wishlistGames.map((g, i) => [
      `wishlist:${g.id}`, { price: 10 + i, regular: 40, cut: 50, shop: 'GOG' },
    ]));
    renderPicks();
    const grid = document.getElementById('picksGrid');
    expect(grid.querySelector('.sponsored-pick-card')).toBeTruthy();

    state.itadByKey['wishlist:200'].price = 9.5;
    dismissSponsoredDeal('ad-test');
    renderPicks();
    expect(grid.querySelector('.sponsored-pick-card')).toBeNull();
    expect(grid.querySelector('[data-game-key="wishlist:200"]').textContent).toContain('$9.50');
  });
});
