import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { isHiddenGem, MIN_REVIEW_COUNT, ratingValue, reviewScoreCellHtml, reviewScoreTitle, steamRatingValue } from '../js/game-core.js';
import { computeMcOffset, scoreInfo } from '../js/score.js';
import { criticPlayerGap } from '../js/sabermetrics.js';
import { MIN_REVIEW_COUNT as SABER_MIN_REVIEW_COUNT } from '../js/sabermetrics.js';
import { state } from '../js/state.js';
import { isReviewStale, pendingForEnrich } from '../js/fetcher/source-meta.js';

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
