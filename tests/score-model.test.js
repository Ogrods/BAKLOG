import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { isHiddenGem, MIN_REVIEW_COUNT, ratingValue, reviewScoreCellHtml, reviewScoreTitle, shownRatingValue, steamRatingValue } from '../js/game-core.js';
import {
  computeMcOffset,
  mcOffsetFor,
  parseSteamMatchInput,
  scoreInfo,
  steamMatchOverridable,
  steamScore,
} from '../js/score.js';
import { criticPlayerGap } from '../js/sabermetrics.js';
import { MIN_REVIEW_COUNT as SABER_MIN_REVIEW_COUNT } from '../js/sabermetrics.js';
import { state } from '../js/state.js';
import { isReviewStale, pendingForEnrich, reviewAppId } from '../js/fetcher/source-meta.js';

let savedPersonal;
let savedPlaytime;

beforeEach(() => {
  savedPersonal = state.personal;
  savedPlaytime = state.crossStorePlaytimeByKey;
  window._dataVersion = (window._dataVersion || 0) + 1;
});

afterEach(() => {
  state.personal = savedPersonal;
  state.crossStorePlaytimeByKey = savedPlaytime;
  window._dataVersion = (window._dataVersion || 0) + 1;
});

describe('MIN_REVIEW_COUNT', () => {
  it('has a single source of truth shared with sabermetrics', () => {
    expect(SABER_MIN_REVIEW_COUNT).toBe(MIN_REVIEW_COUNT);
  });
});

describe('review freshness in the enrichment coverage view', () => {
  it('counts stale scores on non-Steam library and wishlist rows', () => {
    const now = Date.parse('2026-12-24T00:00:00Z');
    const fresh = new Date(now - 2 * 86400000).toISOString();
    const old = new Date(now - 60 * 86400000).toISOString();
    expect(isReviewStale({ steam_reviews_fetched_at: fresh }, now)).toBe(false);
    expect(isReviewStale({ steam_reviews_fetched_at: old }, now)).toBe(true);
    expect(isReviewStale({}, now)).toBe(true);

    const saved = { allGames: state.allGames, wishlistGames: state.wishlistGames, itchGames: state.itchGames, meta: state.libraryMeta };
    try {
      state.allGames = [
        { store: 'gog', id: '1', steam_appid: 10, steam_review_percent: 90 },
        { store: 'gog', id: '2', steam_appid: 11, steam_review_percent: 80, steam_reviews_fetched_at: new Date().toISOString() },
        { store: 'steam', id: 3, steam_review_percent: 70 },
      ];
      state.wishlistGames = [
        { store: 'wishlist', wishlist_store: 'psn', id: 'psn-1', steam_appid: 12, steam_review_percent: 85 },
        { store: 'wishlist', wishlist_store: 'nintendo', id: 'nin-1' },
        { store: 'wishlist', id: 99, steam_review_percent: 95 },
      ];
      state.itchGames = [];
      state.libraryMeta = { ...state.libraryMeta, steamReviews: {} };
      const pending = pendingForEnrich('steamReviews');
      expect(pending.stale).toBe(2);
      expect(pending.unchecked).toBe(1);
    } finally {
      state.allGames = saved.allGames;
      state.wishlistGames = saved.wishlistGames;
      state.itchGames = saved.itchGames;
      state.libraryMeta = saved.meta;
    }
  });
});

describe('scoreInfo Metacritic fallback', () => {
  const library = Array.from({ length: 20 }, (_, i) => ({
    store: 'steam',
    id: i + 1,
    steam_review_percent: 90,
    steam_review_count: 200,
    metacritic_score: 82,
  }));

  beforeEach(() => {
    state.allGames = library;
    state.prefs = { ...(state.prefs || {}), mcScoreFallback: true };
  });

  it('uses Steam when present and Metacritic only when Steam is missing', () => {
    expect(scoreInfo({ steam_review_percent: 88, steam_review_count: 80, metacritic_score: 70 }).source).toBe('steam');
    const mc = scoreInfo({ metacritic_score: 85 }, { mcFallback: true, mcOffset: 8 });
    expect(mc).toMatchObject({ source: 'mc', raw: 85, value: 93, credible: true });
    expect(scoreInfo({ metacritic_score: 85 }, { mcFallback: false }).source).toBeNull();
  });

  it('calibrates the offset from games that have both scores', () => {
    expect(computeMcOffset(library)).toBe(8);
    expect(computeMcOffset(library.slice(0, 5))).toBe(0);
  });

  it('sorts and labels the fallback without treating it as a Steam score', () => {
    const g = { store: 'gog', id: 'mc-1', metacritic_score: 85 };
    expect(ratingValue(g)).toBe(93);
    expect(shownRatingValue(g)).toBe(85);
    expect(steamRatingValue(g)).toBe(0);
    expect(reviewScoreCellHtml(g)).toContain('MC');
    expect(reviewScoreTitle(g)).toContain('Metacritic 85 (no Steam score)');
    expect(criticPlayerGap({ metacritic_score: 85 })).toBeNull();
    expect(isHiddenGem({ ...g, name: 'Port', playtime_minutes: 0 })).toBe(false);
  });

  it('marks thin Steam samples as not credible', () => {
    expect(scoreInfo({ steam_review_percent: 100, steam_review_count: 3 }).credible).toBe(false);
    expect(scoreInfo({ steam_review_percent: 100, steam_review_count: 50 }).credible).toBe(true);
  });
});

describe('score model edge cases', () => {
  it('lets Metacritic replace a thin Steam sample, and keeps Steam when the fallback is off', () => {
    const g = { steam_review_percent: 100, steam_review_count: 3, metacritic_score: 85 };
    const on = scoreInfo(g, { mcFallback: true, mcOffset: 8 });
    expect(on).toMatchObject({ source: 'mc', raw: 85, shown: 85, value: 93, credible: true });
    expect(on.thinSteam).toEqual({ percent: 100, count: 3 });
    const off = scoreInfo(g, { mcFallback: false });
    expect(off).toMatchObject({ source: 'steam', credible: false });
    // A thin Steam score with no Metacritic to lean on is still shown.
    expect(scoreInfo({ steam_review_percent: 100, steam_review_count: 3 }, { mcFallback: true }).source).toBe('steam');
  });

  it('keeps a real 0% Steam score but not an empty one', () => {
    expect(scoreInfo({ steam_review_percent: 0, steam_review_count: 120 }).source).toBe('steam');
    expect(scoreInfo({ steam_review_percent: 0, steam_review_count: 120 }).value).toBe(0);
    expect(scoreInfo({ steam_review_percent: 0 }).source).toBeNull();
    expect(steamScore({ steam_review_percent: 0, steam_review_count: 0 })).toBeNull();
  });

  it('only calibrates the offset from Steam scores with enough reviews', () => {
    const thin = Array.from({ length: 30 }, () => ({ steam_review_percent: 100, steam_review_count: 2, metacritic_score: 50 }));
    expect(computeMcOffset(thin)).toBe(0);
  });

  it('recomputes the memoized offset when the data version changes', () => {
    const games = Array.from({ length: 20 }, () => ({ steam_review_percent: 90, steam_review_count: 100, metacritic_score: 80 }));
    expect(mcOffsetFor(games, 1)).toBe(10);
    for (const g of games) g.metacritic_score = 70;
    expect(mcOffsetFor(games, 1)).toBe(10);
    expect(mcOffsetFor(games, 2)).toBe(20);
  });

  it('compares threshold filters and steal deals against the shown score', () => {
    const opts = { mcFallback: true, mcOffset: 8 };
    const row = { metacritic_score: 72 };
    expect(scoreInfo(row, opts).value).toBe(80);
    expect(scoreInfo(row, opts).shown).toBe(72);
  });

  it('parses Steam match input', () => {
    expect(parseSteamMatchInput('')).toEqual({ ok: true, value: null });
    expect(parseSteamMatchInput(' None ')).toEqual({ ok: true, value: 'none' });
    expect(parseSteamMatchInput('0')).toEqual({ ok: true, value: 'none' });
    expect(parseSteamMatchInput('1875580')).toEqual({ ok: true, value: 1875580 });
    expect(parseSteamMatchInput('https://store.steampowered.com/app/1875580/Mina_the_Hollower/')).toEqual({
      ok: true,
      value: 1875580,
    });
    expect(parseSteamMatchInput('mina the hollower')).toEqual({ ok: false });
    expect(parseSteamMatchInput('-5')).toEqual({ ok: false });
    expect(parseSteamMatchInput('12.5')).toEqual({ ok: false });
  });

  it('offers the Steam match override only where the enricher can use it', () => {
    expect(steamMatchOverridable({ store: 'gog', id: 1 })).toBe(true);
    expect(steamMatchOverridable({ store: 'itch', id: 1 })).toBe(true);
    expect(steamMatchOverridable({ store: 'wishlist', wishlist_store: 'psn', id: 'psn-1' })).toBe(true);
    expect(steamMatchOverridable({ store: 'steam', id: 1 })).toBe(false);
    expect(steamMatchOverridable({ store: 'wishlist', id: 1 })).toBe(false);
    expect(steamMatchOverridable({ store: 'wishlist', wishlist_store: 'steam', id: 1 })).toBe(false);
    expect(steamMatchOverridable({ store: 'manual', manual: true, id: 1 })).toBe(false);
  });

  it('retries a failed review refresh only after the retry window', () => {
    const now = Date.parse('2026-12-24T00:00:00Z');
    const old = new Date(now - 90 * 86400000).toISOString();
    const recent = new Date(now - 86400000).toISOString();
    const row = { steam_appid: 5, steam_reviews_fetched_at: old };
    expect(isReviewStale(row, now)).toBe(true);
    expect(isReviewStale({ ...row, steam_reviews_checked_at: recent }, now)).toBe(false);
    expect(isReviewStale({ ...row, steam_reviews_checked_at: old }, now)).toBe(true);
  });

  it('resolves the refresh app id like the enricher', () => {
    expect(reviewAppId({ steam_appid: 7, humble_steam_app_id: 9 })).toBe(7);
    expect(reviewAppId({ humble_steam_app_id: 9 })).toBe(9);
    expect(reviewAppId({ steam_appid: 7 }, 20)).toBe(20);
    expect(reviewAppId({})).toBeNull();
  });

  it('counts a GOG wishlist row as checked under the dashboard key', () => {
    const saved = { allGames: state.allGames, wishlistGames: state.wishlistGames, itchGames: state.itchGames, meta: state.libraryMeta };
    try {
      state.allGames = [];
      state.itchGames = [];
      state.wishlistGames = [{ store: 'wishlist', wishlist_store: 'gog', id: 'gog-1413488655' }];
      state.libraryMeta = { ...state.libraryMeta, steamReviews: { 'wishlist:gog-1413488655': 1875580 } };
      expect(pendingForEnrich('steamReviews')).toMatchObject({ unchecked: 0, retry: 1 });
    } finally {
      state.allGames = saved.allGames;
      state.wishlistGames = saved.wishlistGames;
      state.itchGames = saved.itchGames;
      state.libraryMeta = saved.meta;
    }
  });
});

describe('isHiddenGem', () => {
  it('is false when the game was played on another store', () => {
    const g = { store: 'steam', id: 'gem-1', name: 'Gem', steam_review_percent: 95, playtime_minutes: 0 };
    state.personal = { 'steam:gem-1': { status: 'backlog' } };
    state.crossStorePlaytimeByKey = new Map([['steam:gem-1', { total: 300 }]]);
    expect(isHiddenGem(g)).toBe(false);
  });

  it('is true for a highly rated, unplayed backlog game', () => {
    const g = { store: 'steam', id: 'gem-2', name: 'Gem 2', steam_review_percent: 95, playtime_minutes: 0 };
    state.personal = { 'steam:gem-2': { status: 'backlog' } };
    state.crossStorePlaytimeByKey = new Map();
    expect(isHiddenGem(g)).toBe(true);
  });
});
