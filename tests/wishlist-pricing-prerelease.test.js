import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { state } from '../js/state.js';
import { setAuthStatusSnapshot } from '../js/connections-status.js';
import * as deals from '../js/deals.js';
import * as query from '../js/table-query.js';
import { recomputeCrossStoreHidden } from '../js/game-core.js';
import { wishlistGamesBase } from '../js/personal-storage.js';
import { displayCurrency, formatMoney } from '../js/currency.js';
import { dealCardHtml } from '../js/picks-ui.js';
import { formatRowCountText, renderRowCountEl, formatPrice } from '../js/table-ui.js';
import { initAuthGate } from '../js/auth-gate.js';

const wish = (id, store, extra = {}) => ({
  store: 'wishlist', id, name: 'Alpha Quest', wishlist_store: store, ...extra,
});

function ctx() {
  return query.buildQueryContext(state, query.collectTableParams(state.sessionPrefs));
}

function both(g) {
  const c = ctx();
  return [deals.getDealInfo(g), query.getDealInfo(c.itadByKey, g, c.displayCurrency)];
}

beforeEach(() => {
  setAuthStatusSnapshot([]);
  state.activeView = 'wishlist';
  state.allGames = [];
  state.itchGames = [];
  state.wishlistGames = [];
  state.personal = {};
  state.itadByKey = {};
  state.itadPriceDroppedKeys = new Set();
  state.ownedNormNames = new Set();
  state.libraryMeta = { ...state.libraryMeta, itad: null };
  state.prefs = { dealOnSaleOnly: false, dealMaxPrice: 100, viewPicksLimits: { wishlist: 16 } };
  state.sessionPrefs = { crossStoreDedup: true, search: '' };
  state.sortKey = 'name';
  state.sortDir = 1;
  state.cleanupModeActive = false;
  state.playedTitleNorms = new Set();
  window._dataVersion = (window._dataVersion || 0) + 1;
  document.body.innerHTML = '';
  recomputeCrossStoreHidden();
});

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('free games', () => {
  it('treats Free as zero in both parsers', () => {
    for (const value of ['Free', 'free', ' FREE ']) {
      expect(deals.parsePriceLike(value)).toBe(0);
      const g = wish('1', 'steam', { price: value });
      expect(deals.gameComparablePrice(g, 'USD')).toBe(0);
      expect(query.comparableStorePrice(g, 'USD')).toBe(0);
      for (const d of both(g)) expect(d?.price).toBe(0);
    }
    expect(deals.parsePriceLike('Freedom')).toBeNull();
    expect(query.comparableStorePrice(wish('2', 'steam', { price: 'Freedom' }), 'USD')).toBeNull();
  });
});

describe('deal selection', () => {
  it('surfaces a sale from another store hidden by default deduplication', () => {
    const steam = wish('1', 'steam', { price: '$40.00', currency: 'USD', discount_percent: 0 });
    const gog = wish('gog-1', 'gog', { price: '$12.00', price_initial: '$24.00', currency: 'USD', discount_percent: 50 });
    state.wishlistGames = [steam, gog];
    recomputeCrossStoreHidden();

    const base = wishlistGamesBase();
    expect(base).toHaveLength(1);
    expect(deals.getDealInfo(base[0])).toMatchObject({ price: 12, cut: 50, shop: 'GOG' });
    expect(deals.isWishlistOnSale(base[0])).toBe(true);

    state.prefs.dealOnSaleOnly = true;
    const c = ctx();
    const rows = query.queryGames({ source: state.wishlistGames, ctx: c });
    expect(rows).toHaveLength(1);
    expect(query.getDealInfo(c.itadByKey, rows[0], c.displayCurrency)).toMatchObject({ price: 12, cut: 50 });
    expect(query.effectiveSortPrice(c, rows[0])).toBe(12);
    expect(formatPrice(rows[0], { wishlist: true })).toContain('12');
  });

  it('keeps store-specific rows limited to their own store', () => {
    const steam = wish('1', 'steam', { price: '$40.00', currency: 'USD', discount_percent: 0 });
    const gog = wish('gog-1', 'gog', { price: '$12.00', currency: 'USD', discount_percent: 50 });
    state.wishlistGames = [steam, gog];
    recomputeCrossStoreHidden();
    state.prefs.wishlistStoreFilter = 'steam';
    state.prefs.dealOnSaleOnly = true;
    expect(query.queryGames({ source: state.wishlistGames, ctx: ctx() })).toEqual([]);
  });

  it('prefers the lowest comparable price among active sales', () => {
    setAuthStatusSnapshot([{ key: 'itad', status: 'connected' }]);
    const g = wish('1', 'steam', { price: '$15.00', currency: 'USD', discount_percent: 75 });
    state.itadByKey = { 'wishlist:1': { price: 10, regular: 20, cut: 50, shop: 'GOG' } };
    for (const d of both(g)) expect(d).toMatchObject({ price: 10, cut: 50 });

    state.itadByKey = { 'wishlist:1': { price: 18, regular: 90, cut: 80, shop: 'GOG' } };
    for (const d of both(g)) expect(d).toMatchObject({ price: 15, cut: 75 });
  });

  it('prefers an active sale over a cheaper non-sale price', () => {
    setAuthStatusSnapshot([{ key: 'itad', status: 'connected' }]);
    const g = wish('1', 'steam', { price: '$15.00', currency: 'USD', discount_percent: 25 });
    state.itadByKey = { 'wishlist:1': { price: 12, regular: 12, cut: 0, shop: 'GOG' } };
    for (const d of both(g)) expect(d).toMatchObject({ price: 15, cut: 25 });
  });

  it('copies historical-low flags only when the displayed price qualifies', () => {
    setAuthStatusSnapshot([{ key: 'itad', status: 'connected' }]);
    const g = wish('1', 'steam', { price: '$12.00', currency: 'USD', discount_percent: 80 });
    state.itadByKey = {
      'wishlist:1': {
        price: 8, cut: 60, shop: 'GOG', is_historical_low: true,
        history_low_all: 8, history_low_year: 10,
      },
    };
    // A non-sale ITAD price can still be a historical low; the native sale is displayed.
    state.itadByKey['wishlist:1'].cut = 0;
    for (const d of both(g)) {
      expect(d.price).toBe(12);
      expect(d.isHistoricalLow).toBe(false);
    }

    const yearly = { ...g, price: '$10.00' };
    const [d, q] = both(yearly);
    expect(d).toMatchObject({ price: 10, isHistoricalLow: true, lowKind: 'year' });
    expect(q.isHistoricalLow).toBe(true);

    const cheaper = { ...g, price: '$7.00' };
    for (const deal of both(cheaper)) expect(deal.isHistoricalLow).toBe(true);
    expect(deals.getDealInfo(cheaper).lowKind).toBe('all');
  });
});

describe('currency', () => {
  it('loads the backend display currency when ITAD is disconnected', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({
      ok: true, json: async () => ({ authRequired: false, display_currency: 'EUR' }),
    })));
    try {
      await initAuthGate();
      expect(displayCurrency()).toBe('EUR');
      expect(ctx().displayCurrency).toBe('EUR');
      const g = wish('1', 'gog', { price: '€12.00', currency: 'EUR', discount_percent: 20 });
      expect(deals.getDealInfo(g)?.price).toBe(12);
    } finally {
      vi.stubGlobal('fetch', vi.fn(async () => ({
        ok: true, json: async () => ({ authRequired: false, display_currency: 'USD' }),
      })));
      await initAuthGate();
      vi.unstubAllGlobals();
    }
  });

  it('shows the original currency when conversion is unavailable', () => {
    const g = wish('jpy-1', 'psn', {
      price: '¥1,980', price_initial: '¥3,960', currency: 'JPY', discount_percent: 50,
    });
    const yen = formatMoney(1980, 'JPY');
    expect(deals.dealHeroCardHtml(g)).toContain(yen);
    expect(deals.dealHeroCardHtml(g)).toContain(formatMoney(3960, 'JPY'));
    expect(deals.dealStealsCardHtml([g])).toContain(yen);
    expect(dealCardHtml(g)).toContain(yen);
    // Unconverted amounts remain excluded from comparisons in the display currency.
    expect(deals.wishlistFilterPrice(g)).toBeNull();
    expect(query.wishlistFilterPrice({}, g, 'USD')).toBeNull();
  });

  it('formats picks prices with formatMoney', () => {
    setAuthStatusSnapshot([{ key: 'itad', status: 'connected' }]);
    state.libraryMeta.itad = { currency: 'EUR' };
    const g = wish('1', 'steam');
    state.itadByKey = { 'wishlist:1': { price: 12, cut: 40, shop: 'GOG', currency: 'EUR' } };
    const html = dealCardHtml(g);
    expect(html).toContain(formatMoney(12, 'EUR'));
    expect(html).not.toContain('$12.00');
  });
});

describe('store-filtered row counts', () => {
  it('counts the same wishlist rows that a store filter displays', () => {
    const steam = wish('1', 'steam');
    const gog = wish('gog-1', 'gog');
    const gog2 = wish('gog-2', 'gog', { name: 'Beta Quest' });
    const hidden = wish('gog-3', 'gog', { name: 'Gamma Quest' });
    state.wishlistGames = [steam, gog, gog2, hidden, wish('other', 'steam', { name: 'Delta Quest' })];
    state.personal = { 'wishlist:gog-3': { hidden: true } };
    recomputeCrossStoreHidden();
    state.prefs.wishlistStoreFilter = 'gog';

    const rows = query.queryGames({ source: state.wishlistGames, ctx: ctx() });
    expect(rows).toHaveLength(2);
    expect(formatRowCountText('wishlist', rows)).toContain('Wishlist: 2 of 2');
    const el = document.createElement('div');
    renderRowCountEl(el, 'wishlist', rows);
    expect(el.textContent).toContain('Wishlist: 2 of 2');

    state.sessionPrefs.search = 'beta';
    const searched = query.queryGames({ source: state.wishlistGames, ctx: ctx() });
    expect(formatRowCountText('wishlist', searched)).toContain('Wishlist: 1 of 2');
  });

  it('counts the same library rows that a store filter displays', () => {
    state.activeView = 'library';
    state.allGames = [
      { store: 'steam', id: '1', name: 'Alpha Quest' },
      { store: 'gog', id: '2', name: 'Alpha Quest' },
      { store: 'gog', id: '3', name: 'Beta Quest' },
      { store: 'gog', id: '4', name: 'Hidden Quest' },
      { store: 'steam', id: '5', name: 'Delta Quest' },
    ];
    state.personal = { 'gog:4': { hidden: true } };
    recomputeCrossStoreHidden();
    state.prefs.storeFilter = 'gog';

    const rows = query.queryGames({ source: state.allGames, ctx: ctx() });
    expect(rows).toHaveLength(2);
    expect(formatRowCountText('library', rows)).toBe('Showing 2 of 2 games');
    const el = document.createElement('div');
    renderRowCountEl(el, 'library', rows);
    expect(el.textContent).toBe('Showing 2 of 2 games');
  });
});
