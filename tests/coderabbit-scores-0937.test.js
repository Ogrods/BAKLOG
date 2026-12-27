import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { state } from '../js/state.js';
import { setAuthStatusSnapshot } from '../js/connections-status.js';
import * as deals from '../js/deals.js';
import * as query from '../js/table-query.js';
import { recomputeCrossStoreHidden, staleBadgeHtml } from '../js/game-core.js';
import { wishlistGamesBase } from '../js/personal-storage.js';
import { formatPrice } from '../js/table-ui.js';
import { buildMarqueeItems } from '../js/dashboard-insights.js';
import { getLibrarySnapshot, invalidateLibrarySnapshot } from '../js/sabermetrics.js';
import { clickHintFor, coverageTooltipLine } from '../js/fetcher/source-meta.js';
import { renderPicks } from '../js/picks-ui.js';
import { __setSponsorsForTest } from '../js/sponsored-deals.js';

const wish = (id, store, extra = {}) => ({
  store: 'wishlist', id, name: 'Alpha Quest', wishlist_store: store, ...extra,
});

function ctx() {
  return query.buildQueryContext(state, query.collectTableParams(state.sessionPrefs));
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
  state.libraryMeta = { ...state.libraryMeta, itad: null, steamReviews: {} };
  state.prefs = {
    picksTab: 'wishlistDeals',
    dealOnSaleOnly: false,
    dealMaxPrice: 100,
    viewPicksLimits: { wishlist: 16 },
    quickWinMaxHours: 15,
    metricsDisabled: [],
  };
  state.sessionPrefs = { crossStoreDedup: true, search: '' };
  window._dataVersion = (window._dataVersion || 0) + 1;
  invalidateLibrarySnapshot();
  document.body.innerHTML = '';
  __setSponsorsForTest({ version: 2, ads: {}, locations: {} });
  recomputeCrossStoreHidden();
});

afterEach(() => {
  document.body.innerHTML = '';
  state.allGames = [];
  state.wishlistGames = [];
});

describe('retained wishlist prices', () => {
  const sale = { price: '$12.00', price_initial: '$24.00', currency: 'USD', discount_percent: 50 };

  it('labels unverified prices and excludes them from sales until verified', () => {
    const g = wish('1', 'gog', { ...sale, price_unverified_since: new Date().toISOString() });
    state.wishlistGames = [g];
    let c = ctx();
    expect(deals.isWishlistOnSale(g)).toBe(false);
    expect(query.isWishlistOnSale(c.itadByKey, g)).toBe(false);
    expect(deals.getDealInfo(g)?.cut || 0).toBe(0);
    expect(query.getDealInfo(c.itadByKey, g, c.displayCurrency)?.cut || 0).toBe(0);
    expect(formatPrice(g, { wishlist: true })).toContain('(unverified)');

    delete g.price_unverified_since;
    c = ctx();
    expect(deals.isWishlistOnSale(g)).toBe(true);
    expect(query.isWishlistOnSale(c.itadByKey, g)).toBe(true);
    expect(formatPrice(g, { wishlist: true })).not.toContain('(unverified)');
    expect(formatPrice(g, { wishlist: true })).toContain('-50%');
  });

  it('uses a verified cross-store offer instead of an unverified one', () => {
    state.wishlistGames = [
      wish('1', 'steam', { price: '$15.00', price_initial: '$20.00', currency: 'USD', discount_percent: 25 }),
      wish('gog-1', 'gog', { ...sale, price_unverified_since: new Date().toISOString() }),
    ];
    recomputeCrossStoreHidden();
    const [base] = wishlistGamesBase();
    expect(deals.getDealInfo(base)).toMatchObject({ price: 15, cut: 25 });
    const c = ctx();
    expect(query.getDealInfo(c.itadByKey, base, c.displayCurrency)).toMatchObject({ price: 15, cut: 25 });
  });

  it('still uses an independent IsThereAnyDeal sale', () => {
    setAuthStatusSnapshot([{ key: 'itad', status: 'connected' }]);
    const g = wish('1', 'steam', { ...sale, price_unverified_since: new Date().toISOString() });
    state.itadByKey = { 'wishlist:1': { price: 10, regular: 20, cut: 50, shop: 'GOG' } };
    const c = ctx();
    expect(deals.getDealInfo(g)).toMatchObject({ price: 10, cut: 50 });
    expect(query.getDealInfo(c.itadByKey, g, c.displayCurrency)).toMatchObject({ price: 10, cut: 50 });
  });
});

describe('score display', () => {
  it('uses only Steam reviews for marquee review statistics', () => {
    const games = [
      { store: 'steam', id: '1', name: 'One', steam_review_percent: 90, steam_review_count: 100 },
      { store: 'steam', id: '2', name: 'Two', steam_review_percent: 70, steam_review_count: 100 },
      { store: 'gog', id: '3', name: 'Three', metacritic_score: 30 },
      { store: 'gog', id: '4', name: 'Four', metacritic_score: 40 },
    ];
    state.allGames = games;
    const items = buildMarqueeItems(games, getLibrarySnapshot(games));
    const text = (label) => JSON.stringify(items.find((it) => it.label === label));
    expect(text('avg review score')).toContain('80%');
    expect(text('avg backlog review')).toContain('80%');
    expect(text('of library rated')).toContain('50%');
  });

  it('reports stale Steam scores as work for the next review refresh', () => {
    const old = new Date(Date.now() - 40 * 86400000).toISOString();
    const g = {
      store: 'gog', id: '1', name: 'One', steam_appid: 10,
      steam_review_percent: 80, steam_reviews_fetched_at: old,
    };
    state.allGames = [g];
    const src = { key: 'steamReviews', label: 'Steam reviews' };
    expect(clickHintFor(src)).toContain('Refresh 1 Steam review score');
    expect(coverageTooltipLine('steamReviews')).not.toContain('Nothing pending.');
    expect(coverageTooltipLine('steamReviews')).toContain('over 30 days old');

    state.allGames = [g, { ...g, id: '2' }];
    expect(clickHintFor(src)).toContain('Refresh 2 Steam review scores');

    state.allGames = [{ ...g, steam_reviews_fetched_at: new Date().toISOString() }];
    expect(clickHintFor(src)).toContain('nothing to do');
    expect(coverageTooltipLine('steamReviews')).toContain('Nothing pending.');
  });

  it('rerenders picks when the Metacritic fallback preference changes', () => {
    document.body.innerHTML = `
      <div id="pickMeta"></div>
      <div id="picksGrid"></div>
      <button class="pick-tab active" data-tab="wishlistDeals" data-pick-view="wishlist"></button>
      <div id="quickWinMaxWrap"></div>
      <span id="picksLimitGroup"></span>
    `;
    const g = wish('1', 'steam', {
      price: '$10.00', price_initial: '$20.00', currency: 'USD', discount_percent: 50,
      metacritic_score: 87,
    });
    state.wishlistGames = [g];
    renderPicks();
    const grid = document.getElementById('picksGrid');
    const first = grid.querySelector('.pick-card');
    expect(first).toBeTruthy();
    expect(first.textContent).toContain('87');
    const before = deals.dealRenderSignature(g);

    renderPicks();
    expect(grid.querySelector('.pick-card')).toBe(first);

    state.prefs.mcScoreFallback = false;
    expect(deals.dealRenderSignature(g)).not.toBe(before);
    renderPicks();
    const second = grid.querySelector('.pick-card');
    expect(second).not.toBe(first);
    expect(second.textContent).not.toContain('87');

    state.prefs.mcScoreFallback = true;
    renderPicks();
    expect(grid.querySelector('.pick-card').textContent).toContain('87');
  });
});

describe('labels and feed text', () => {
  it('names the row badge Missing from last sync', () => {
    const el = document.createElement('div');
    el.innerHTML = staleBadgeHtml({ stale: true, stale_since: '2026-01-01' });
    expect(el.textContent).toBe('Missing from last sync');
    expect(staleBadgeHtml({ stale: false })).toBe('');
  });

  it.each(['web/free-claims.json', 'curated/free_claims.fallback.json'])(
    'spells Ishizuchi correctly in %s',
    (file) => {
      const text = fs.readFileSync(path.resolve(process.cwd(), file), 'utf8');
      const items = JSON.parse(text).items;
      for (const item of items) {
        expect(String(item.title || '')).not.toContain('Ishizucki');
      }
      const claim = items.find((item) => item.id === 'itad-f417fb4fd9b0');
      if (claim) {
        expect(claim.title).toContain('Ishizuchi');
      }
    },
  );
});
