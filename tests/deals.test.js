/**
 * Tests for js/deals.js — ITAD/Steam deal resolution, filters, scoring, badges.
 */

import { describe, expect, it, beforeEach } from 'vitest';
import { state } from '../js/state.js';
import { AFFILIATE_CREDENTIALS } from '../js/affiliate.js';
import { buildWishlistStatsHtml } from '../js/dashboard-cards.js';
import { setAuthStatusSnapshot } from '../js/connections-status.js';
import {
  parsePriceLike,
  getDealInfo,
  getNativeDealInfo,
  isWishlistOnSale,
  cutBucketClass,
  dealScore,
  computeWishlistWoba,
  passesDealFilters,
  effectiveDiscountPercent,
  effectiveSortPrice,
  isStealDeal,
  dealStealsCardHtml,
  dealShopShort,
  shopSlug,
  dealLowBadgeHtml,
  priceLowStarHtml,
  dealHeroCardHtml,
  applyItadPriceSnapshot,
  slimItadSnapshot,
  buildOwnedNormNames,
  isOwnedByTitle,
} from '../js/deals.js';

const baseGame = {
  store: 'wishlist',
  id: 'wl-1',
  name: 'Deal Game',
  steam_review_percent: 85,
  steam_review_count: 200,
};

function resetState() {
  state.itadByKey = {};
  state.itadPriceDroppedKeys = new Set();
  state.ownedNormNames = new Set();
  state.allGames = [];
  state.wishlistGames = [];
  state.personal = {};
  state.crossStoreHiddenKeys = new Set();
  state.wishlistCrossStoreHiddenKeys = new Set();
  if (typeof window !== 'undefined') window._dataVersion = (window._dataVersion || 0) + 1;
  state.activeView = 'wishlist';
  state.prefs = {
    dealOnSaleOnly: false,
    dealHistoricalLowOnly: false,
    dealHideOwned: false,
    dealStealsOnly: false,
    dealMinDiscount: 0,
    dealMaxPrice: 100,
  };
}

beforeEach(() => {
  resetState();
  setAuthStatusSnapshot([{ key: 'itad', status: 'connected' }]);
});

describe('parsePriceLike', () => {
  it('passes through numbers', () => {
    expect(parsePriceLike(12.5)).toBe(12.5);
  });
  it('parses currency strings', () => {
    expect(parsePriceLike('$12.34')).toBe(12.34);
  });
  it('parses grouped thousands', () => {
    expect(parsePriceLike('¥9,000')).toBe(9000);
    expect(parsePriceLike('$1,234.56')).toBe(1234.56);
  });
  it('returns null for empty or unparseable', () => {
    expect(parsePriceLike(null)).toBeNull();
    expect(parsePriceLike('nope')).toBeNull();
  });
});

describe('getDealInfo', () => {
  it('prefers ITAD with all-time low kind', () => {
    state.itadByKey['wishlist:wl-1'] = {
      price: 9.99,
      regular: 39.99,
      cut: 75,
      is_historical_low: true,
      is_historical_low_year: false,
      shop: 'Steam',
      url: 'https://store.steampowered.com/app/1',
    };
    const d = getDealInfo(baseGame);
    expect(d?.source).toBe('itad');
    expect(d?.lowKind).toBe('all');
    expect(d?.isHistoricalLow).toBe(true);
  });

  it('passes ITAD historical low amounts through', () => {
    state.itadByKey['wishlist:wl-1'] = {
      price: 9.99,
      regular: 39.99,
      cut: 75,
      is_historical_low: true,
      history_low_all: 7.49,
      history_low_year: 8.99,
      shop: 'Steam',
    };
    const d = getDealInfo(baseGame);
    expect(d?.historyLowAll).toBe(7.49);
    expect(d?.historyLowYear).toBe(8.99);
  });

  it('uses year low when only is_historical_low_year', () => {
    state.itadByKey['wishlist:wl-1'] = {
      price: 14,
      regular: 20,
      cut: 30,
      is_historical_low: false,
      is_historical_low_year: true,
      shop: 'GOG',
    };
    expect(getDealInfo(baseGame)?.lowKind).toBe('year');
  });

  it('falls back to Steam price and discount on wishlist row', () => {
    const g = { ...baseGame, price: '$19.99', price_initial: '$39.99', discount_percent: 50 };
    const d = getDealInfo(g);
    expect(d?.source).toBe('native');
    expect(d?.cut).toBe(50);
    expect(d?.shop).toBe('Steam');
  });

  it('labels a PlayStation native sale with the store shop', () => {
    const g = {
      ...baseGame,
      id: 'psn-1',
      wishlist_store: 'psn',
      price: '$19.99',
      discount_percent: 50,
    };
    const native = getNativeDealInfo(g);
    expect(native?.shop).toBe('PlayStation');
    expect(native?.cut).toBe(50);
    expect(getDealInfo(g)?.shop).toBe('PlayStation');
  });

  it('treats a native sale as on sale even when ITAD cut is 0', () => {
    const g = {
      ...baseGame,
      id: 'psn-1',
      wishlist_store: 'psn',
      price: '$12.00',
      discount_percent: 60,
    };
    state.itadByKey['wishlist:psn-1'] = { price: 18, cut: 10, shop: 'Steam' };
    expect(getDealInfo(g)?.source).toBe('native');
    expect(getDealInfo(g)?.cut).toBe(60);
    expect(getDealInfo(g)?.shop).toBe('PlayStation');
    expect(isWishlistOnSale(g)).toBe(true);
    expect(effectiveDiscountPercent(g)).toBe(60);
    expect(effectiveSortPrice(g)).toBe(12);
    state.prefs.dealOnSaleOnly = true;
    state.prefs.dealMinDiscount = 50;
    expect(passesDealFilters(g)).toBe(true);
    state.prefs.dealMaxPrice = 15;
    expect(passesDealFilters(g)).toBe(true);
  });

  it('treats a deep native cut as a steal even when ITAD is only 10% off', () => {
    const g = {
      ...baseGame,
      id: 'psn-1',
      wishlist_store: 'psn',
      price: '$12.00',
      discount_percent: 60,
    };
    state.itadByKey['wishlist:psn-1'] = { price: 18, cut: 10, shop: 'Steam' };
    expect(isStealDeal(g)).toBe(true);
    expect(dealScore(g)).toBeGreaterThan(0);
  });

  it('keeps cheaper ITAD when grouped yen prices tie on discount', () => {
    const prevMeta = state.libraryMeta;
    state.libraryMeta = { ...(state.libraryMeta || {}), itad: { currency: 'JPY' } };
    try {
      const g = {
        ...baseGame,
        price: '¥9,000',
        currency: 'JPY',
        discount_percent: 50,
      };
      state.itadByKey['wishlist:wl-1'] = { price: 8000, cut: 50, shop: 'Steam' };
      expect(getNativeDealInfo(g)?.price).toBe(9000);
      expect(getDealInfo(g)?.source).toBe('itad');
      expect(getDealInfo(g)?.price).toBe(8000);
      expect(effectiveSortPrice(g)).toBe(8000);
    } finally {
      state.libraryMeta = prevMeta;
    }
  });

  it('keeps a cheaper ITAD price under the max-price filter', () => {
    const g = {
      ...baseGame,
      id: 'psn-2',
      wishlist_store: 'psn',
      price: '$40.00',
      discount_percent: 20,
    };
    state.itadByKey['wishlist:psn-2'] = { price: 10, cut: 50, shop: 'Steam' };
    expect(effectiveSortPrice(g)).toBe(10);
    state.prefs.dealMaxPrice = 20;
    expect(passesDealFilters(g)).toBe(true);
  });

  it('returns null when no pricing', () => {
    expect(getDealInfo({ ...baseGame, price: null, discount_percent: 0 })).toBeNull();
  });

  it('tags itch.io fallback store_url when affiliate is live', () => {
    const prev = AFFILIATE_CREDENTIALS.itch;
    AFFILIATE_CREDENTIALS.itch = 'eob7ZQcpthHDp';
    try {
      const g = {
        ...baseGame,
        price: '$4.99',
        discount_percent: 20,
        store_url: 'https://dev.itch.io/sale-game',
      };
      const d = getDealInfo(g);
      expect(d?.url).toContain('ac=eob7ZQcpthHDp');
    } finally {
      AFFILIATE_CREDENTIALS.itch = prev;
    }
  });
});

describe('cutBucketClass', () => {
  it('maps cut depth to CSS classes', () => {
    expect(cutBucketClass(0)).toBe('');
    expect(cutBucketClass(25)).toBe('');
    expect(cutBucketClass(50)).toBe('deal-cut-big');
    expect(cutBucketClass(75)).toBe('deal-cut-huge');
  });
});

describe('dealScore and isOwnedByTitle', () => {
  it('ranks historical low + high rating above plain cut', () => {
    state.itadByKey['wishlist:wl-1'] = {
      price: 10,
      cut: 40,
      is_historical_low: true,
      shop: 'Steam',
    };
    const plain = { ...baseGame, id: 'wl-2', name: 'Plain', steam_review_percent: 50 };
    state.itadByKey['wishlist:wl-2'] = { price: 10, cut: 60, shop: 'Steam' };
    expect(dealScore(baseGame)).toBeGreaterThan(dealScore(plain));
  });

  it('penalizes titles already in library', () => {
    state.itadByKey['wishlist:wl-1'] = { price: 10, cut: 80, shop: 'Steam' };
    state.allGames = [{ store: 'steam', id: 1, appid: 1, name: 'Deal Game' }];
    buildOwnedNormNames();
    expect(isOwnedByTitle('Deal Game')).toBe(true);
    expect(dealScore(baseGame)).toBeLessThan(0);
  });

  it('matches computeWishlistWoba minus owned penalty', () => {
    state.itadByKey['wishlist:wl-1'] = {
      price: 12,
      cut: 55,
      is_historical_low: true,
      shop: 'Steam',
    };
    const woba = computeWishlistWoba(baseGame);
    expect(dealScore(baseGame)).toBe(woba);
  });
});

describe('passesDealFilters', () => {
  beforeEach(() => {
    state.itadByKey['wishlist:wl-1'] = { price: 15, cut: 50, shop: 'Steam' };
  });

  it('dealOnSaleOnly rejects zero-cut rows', () => {
    state.prefs.dealOnSaleOnly = true;
    state.itadByKey['wishlist:wl-1'] = { price: 15, cut: 0, shop: 'Steam' };
    expect(passesDealFilters(baseGame)).toBe(false);
  });

  it('dealHistoricalLowOnly requires historical low', () => {
    state.prefs.dealHistoricalLowOnly = true;
    expect(passesDealFilters(baseGame)).toBe(false);
    state.itadByKey['wishlist:wl-1'].is_historical_low = true;
    expect(passesDealFilters(baseGame)).toBe(true);
  });

  it('dealMinDiscount enforces floor', () => {
    state.prefs.dealMinDiscount = 60;
    expect(passesDealFilters(baseGame)).toBe(false);
    state.itadByKey['wishlist:wl-1'].cut = 65;
    expect(passesDealFilters(baseGame)).toBe(true);
  });

  it('dealMaxPrice blocks expensive deals', () => {
    state.prefs.dealMaxPrice = 10;
    expect(passesDealFilters(baseGame)).toBe(false);
  });

  it('manual wishlist with discount but no price passes max-price when on sale', () => {
    state.prefs.dealOnSaleOnly = true;
    state.prefs.dealMaxPrice = 5;
    const manual = {
      ...baseGame,
      manual: true,
      price: null,
      discount_percent: 25,
    };
    delete state.itadByKey['wishlist:wl-1'];
    expect(passesDealFilters(manual)).toBe(true);
  });

  it('dealHideOwned skips library matches', () => {
    state.prefs.dealHideOwned = true;
    state.allGames = [{ store: 'steam', id: 1, appid: 1, name: 'Deal Game' }];
    buildOwnedNormNames();
    expect(passesDealFilters(baseGame)).toBe(false);
  });

  it('dealStealsOnly matches isStealDeal (rejects unrated 50%+ cuts)', () => {
    state.prefs.dealStealsOnly = true;
    state.itadByKey['wishlist:wl-1'] = { price: 10, cut: 55, shop: 'Steam' };
    expect(isStealDeal(baseGame)).toBe(true);
    expect(passesDealFilters(baseGame)).toBe(true);
    const unrated = { ...baseGame, steam_review_percent: 0 };
    expect(isStealDeal(unrated)).toBe(false);
    expect(passesDealFilters(unrated)).toBe(false);
  });

  it('dealStealsOnly keeps rated historical lows under 50% cut', () => {
    state.prefs.dealStealsOnly = true;
    state.itadByKey['wishlist:wl-1'] = {
      price: 10,
      cut: 30,
      shop: 'Steam',
      is_historical_low: true,
    };
    expect(isStealDeal(baseGame)).toBe(true);
    expect(passesDealFilters(baseGame)).toBe(true);
  });
});

describe('effectiveDiscountPercent, effectiveSortPrice, isStealDeal', () => {
  it('reads cut from deal info', () => {
    state.itadByKey['wishlist:wl-1'] = { price: 10, cut: 55, shop: 'Steam' };
    expect(effectiveDiscountPercent(baseGame)).toBe(55);
    expect(effectiveSortPrice(baseGame)).toBe(10);
  });

  it('isStealDeal requires rating, cut or historical low', () => {
    state.itadByKey['wishlist:wl-1'] = { price: 10, cut: 55, shop: 'Steam' };
    expect(isStealDeal(baseGame)).toBe(true);
    const weak = { ...baseGame, steam_review_percent: 50 };
    state.itadByKey['wishlist:wl-1'] = { price: 10, cut: 30, shop: 'Steam' };
    expect(isStealDeal(weak)).toBe(false);
  });

  it('isStealDeal uses Metacritic when that is the shown score', () => {
    state.itadByKey['wishlist:wl-1'] = { price: 10, cut: 55, shop: 'Steam' };
    const mcOnly = {
      store: 'wishlist',
      id: 'wl-1',
      name: 'Deal Game',
      metacritic_score: 84,
    };
    expect(isStealDeal(mcOnly)).toBe(true);
    const shownBelow = { ...mcOnly, metacritic_score: 72 };
    expect(isStealDeal(shownBelow)).toBe(false);
    const thinSteam = {
      ...baseGame,
      steam_review_percent: 95,
      steam_review_count: 8,
      metacritic_score: 70,
    };
    expect(isStealDeal(thinSteam)).toBe(false);
  });

});

describe('dealShopShort and shopSlug', () => {
  it('maps known shops and truncates long names', () => {
    expect(dealShopShort('Steam')).toBe('Steam');
    expect(dealShopShort('Green Man Gaming')).toBe('GMG');
    expect(dealShopShort('Some Very Long Store Name Here')).toMatch(/…$/);
    expect(shopSlug('Epic Games Store')).toBe('epic');
  });
});

describe('dealLowBadgeHtml and priceLowStarHtml', () => {
  it('includes historical low amount in tooltip', () => {
    const html = dealLowBadgeHtml({ lowKind: 'all', historyLowAll: 4.99 });
    expect(html).toContain('4.99');
    const star = priceLowStarHtml({ lowKind: 'year', historyLowYear: 12.5 });
    expect(star).toContain('12.5');
  });

  it('renders all-time, year, generic low, and empty', () => {
    expect(dealLowBadgeHtml({ lowKind: 'all' })).toContain('all-time');
    expect(dealLowBadgeHtml({ lowKind: 'year' })).toContain('1yr');
    expect(dealLowBadgeHtml({ isHistoricalLow: true })).toContain('low');
    expect(dealLowBadgeHtml(null)).toBe('');
    expect(priceLowStarHtml({ lowKind: 'all' })).toContain('★');
    expect(priceLowStarHtml(null)).toBe('');
  });
});

describe('dealHeroCardHtml', () => {
  it('omits HLTB stat when missing or zero', () => {
    state.itadByKey['wishlist:wl-1'] = { price: 8.99, regular: 14.99, cut: 40, shop: 'Steam' };
    const noHltb = dealHeroCardHtml({ ...baseGame, hltb_main_hours: null });
    expect(noHltb).not.toContain('deal-hero-stat-dot-hltb');
    const zeroHltb = dealHeroCardHtml({ ...baseGame, hltb_main_hours: 0 });
    expect(zeroHltb).not.toContain('deal-hero-stat-dot-hltb');
  });

  it('shows HLTB stat when hours are positive', () => {
    state.itadByKey['wishlist:wl-1'] = { price: 8.99, regular: 14.99, cut: 40, shop: 'Steam' };
    const html = dealHeroCardHtml({ ...baseGame, hltb_main_hours: 12 });
    expect(html).toContain('deal-hero-stat-dot-hltb');
    expect(html).toContain('12h');
  });

  it('shows Metacritic on the hero card when that is the prevailing score', () => {
    state.itadByKey['wishlist:wl-1'] = { price: 8.99, regular: 14.99, cut: 40, shop: 'Steam' };
    const html = dealHeroCardHtml({
      store: 'wishlist',
      id: 'wl-1',
      name: 'Deal Game',
      metacritic_score: 84,
    });
    expect(html).toContain('84');
    expect(html).toContain('score-src-mc');
    expect(html).toContain('Metacritic 84');
    expect(html).not.toContain('Steam review score');
  });
});

const signalis = {
  store: 'wishlist',
  id: '1262350',
  name: 'SIGNALIS',
  steam_review_percent: 96,
  steam_review_count: 20000,
};
const otherDeal = {
  store: 'wishlist',
  id: 'other',
  name: 'Other Deal',
  steam_review_percent: 82,
};

function seedWishlistRadarDeals() {
  setAuthStatusSnapshot([{ key: 'itad', status: 'connected' }]);
  state.wishlistGames = [signalis, otherDeal];
  state.itadByKey = {
    'wishlist:1262350': {
      price: 4.99,
      regular: 19.99,
      cut: 75,
      is_historical_low: true,
      shop: 'Steam',
    },
    'wishlist:other': { price: 14.99, regular: 19.99, cut: 25, shop: 'Steam' },
  };
}

describe('buildWishlistStatsHtml native sales without ITAD', () => {
  it('shows top deal and steals from a native store sale', () => {
    setAuthStatusSnapshot([{ key: 'itad', status: 'disconnected' }]);
    const nativeSteal = {
      store: 'wishlist',
      id: 'psn-steal',
      name: 'Console Steal',
      wishlist_store: 'psn',
      price: '$9.99',
      discount_percent: 60,
      steam_review_percent: 88,
      steam_review_count: 500,
    };
    state.wishlistGames = [nativeSteal];
    state.itadByKey = {};
    const html = buildWishlistStatsHtml();
    expect(html).toContain('Console Steal');
    expect(html).toContain('Today&apos;s top deal');
    expect(html).toContain('Steals waiting');
    expect(html).toContain('-60%');
  });
});

describe('buildWishlistStatsHtml visible wishlist', () => {
  it('does not feature a user-hidden wishlist game as Top Deal or Steal', () => {
    seedWishlistRadarDeals();
    state.personal = { 'wishlist:1262350': { hidden: true } };
    const html = buildWishlistStatsHtml();
    expect(html).not.toContain('SIGNALIS');
    expect(html).toContain('Other Deal');
  });

  it('still features the same game when it is not hidden', () => {
    seedWishlistRadarDeals();
    const html = buildWishlistStatsHtml();
    expect(html).toContain('SIGNALIS');
    expect(html).toContain('Today&apos;s top deal');
    expect(html).toContain('Steals waiting');
  });

  it('lists a Metacritic-only steal with the MC marker', () => {
    setAuthStatusSnapshot([{ key: 'itad', status: 'connected' }]);
    const mcSteal = {
      store: 'wishlist',
      id: 'mc-steal',
      name: 'Critic Pick',
      metacritic_score: 86,
    };
    state.wishlistGames = [mcSteal];
    state.itadByKey = {
      'wishlist:mc-steal': { price: 9.99, regular: 29.99, cut: 66, shop: 'GOG' },
    };
    expect(isStealDeal(mcSteal)).toBe(true);
    const html = dealStealsCardHtml([mcSteal]);
    expect(html).toContain('Critic Pick');
    expect(html).toContain('score-src-mc');
    expect(html).toContain('86');
  });

  it('does not feature a cross-store-hidden wishlist game as Top Deal or Steal', () => {
    seedWishlistRadarDeals();
    state.wishlistCrossStoreHiddenKeys = new Set(['wishlist:1262350']);
    const html = buildWishlistStatsHtml();
    expect(html).not.toContain('SIGNALIS');
    expect(html).toContain('Other Deal');
  });
});

describe('applyItadPriceSnapshot and slimItadSnapshot', () => {
  it('marks keys when price drops', () => {
    applyItadPriceSnapshot({ a: { price: 20, cut: 10 } }, { a: { price: 15, cut: 20 } });
    expect(state.itadPriceDroppedKeys.has('a')).toBe(true);
    expect(state.itadPriceDroppedKeys.has('b')).toBe(false);
  });

  it('slimItadSnapshot keeps price and cut only', () => {
    expect(slimItadSnapshot({ x: { price: 9, cut: 40, shop: 'Steam' } })).toEqual({
      x: { price: 9, cut: 40 },
    });
  });
});
