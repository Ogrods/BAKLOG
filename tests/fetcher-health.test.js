import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { ingestAuthStatusProviders } from '../js/connections.js';
import {
  fetcherFreshness,
  humanizeAge,
  diffItadDeals,
  maybeAutoRefreshItad,
  itadAutoRefreshIntervalMs,
  ITAD_AUTO_REFRESH_INTERVAL_MS,
  claimsAutoRefreshIntervalMs,
  CLAIMS_AUTO_REFRESH_INTERVAL_MS,
  formatRefreshIntervalLabel,
  maybeAutoRefreshClaims,
  clearClaimsLastAutoRun,
  noteClaimsAutoRunFailed,
  noteItadAutoRunFailed,
  noteFetcherAutoRefreshSubmitted,
  noteFetcherAutoRefreshFailed,
  clearFetcherAutoRefreshCycle,
  armPendingAutoRunBanner,
  CLAIMS_AUTO_FAIL_BACKOFF_MS,
  ITAD_AUTO_FAIL_BACKOFF_MS,
  claimsLastAutoRunKey,
  itadLastAutoRunKey,
  serverChipState,
  fetchWithTimeout,
  markReconnectRequired,
  clearReconnectRequired,
  dismissReconnectRequired,
  isProviderReconnectRequired,
  reconnectRequiredForFetcherKey,
  syncReconnectFromAuthStatus,
  processAuthStatusTransitions,
  noteAuthCooldownStrike,
  clearAuthCooldown,
  authCooldownRemainingMs,
  authCooldownDurationMs,
  refreshChipAgesInPlace,
  ensureAgeTicker,
  stopAgeTicker,
  startFastAgeTick,
  stopFastAgeTick,
  isFastAgeTickActive,
  isFetcherDisconnected,
  isFetcherReconnectRequired,
  reconnectProviderForFetcher,
  fetcherCredentialsSatisfied,
  connectProviderForFetcher,
  connectionsNavigateProvider,
  fetcherRunner,
  renderDashboardFetcherHealth,
  tryPatchFetcherHealthDashboard,
  buildFetcherHealthRows,
  filterFetcherHealthRows,
  isFetcherAuthHealthy,
  coverableRows,
  primaryFailureNavigateTarget,
  dismissStickyFailedState,
  resetAuthStatusTransitionsForTest,
} from '../js/fetcher-health.js';
import { lastRunFailedByKey, lastRunErrorByKey } from '../js/fetcher-health-shared.js';
import { state } from '../js/state.js';

const connMock = vi.hoisted(() => ({
  statuses: {},
  loaded: true,
}));

vi.mock('../js/connections.js', () => ({
  FETCHER_AUTH_PROVIDER: {
    gog: 'gog',
    wishlistGog: 'gog',
    psn: 'psn',
    itad: 'itad',
    steam: 'steam',
    amazon: 'amazon',
    xbox: 'xbox',
    wishlistXbox: 'xbox_wishlist',
  },
  isProviderConnected: vi.fn(() => false),
  noteFetcherAuthFailure: vi.fn(() => false),
  showReconnectBanner: vi.fn(),
  clearReconnectBanner: vi.fn(),
  authStatusLoaded: () => connMock.loaded,
  providerStatus: (p) => connMock.statuses[p] ?? null,
  ingestAuthStatusProviders: vi.fn(),
  groupRepFor: (key) => (key === 'gog_galaxy' ? 'gog' : key === 'amazon' ? 'amazon_web' : key === 'itch_local' ? 'itch' : key),
  reconnectProvider: vi.fn(() => Promise.resolve()),
}));

import { isProviderConnected, showReconnectBanner, reconnectProvider } from '../js/connections.js';
import { bindFetcherHealthEvents, handleGlobalStatusClick } from '../js/bind-events-fetcher.js';

describe('isFetcherDisconnected', () => {
  beforeEach(() => {
    connMock.loaded = true;
    connMock.statuses = {};
  });

  it('fails open when auth status not loaded', () => {
    connMock.loaded = false;
    connMock.statuses.gog = 'disconnected';
    expect(isFetcherDisconnected('gog')).toBe(false);
  });

  it('returns true for disconnected provider', () => {
    connMock.statuses.gog = 'disconnected';
    expect(isFetcherDisconnected('gog')).toBe(true);
  });

  it('returns false for connected or unverified', () => {
    connMock.statuses.gog = 'connected';
    expect(isFetcherDisconnected('gog')).toBe(false);
    connMock.statuses.gog = 'unverified';
    expect(isFetcherDisconnected('gog')).toBe(false);
  });

  it('returns false for enrichers without auth provider', () => {
    connMock.statuses.steam = 'disconnected';
    expect(isFetcherDisconnected('hltb')).toBe(false);
  });

  it('amazon requires both launcher and web disconnected', () => {
    connMock.statuses.amazon = 'disconnected';
    connMock.statuses.amazon_web = 'disconnected';
    expect(isFetcherDisconnected('amazon')).toBe(true);
    connMock.statuses.amazon = 'connected';
    expect(isFetcherDisconnected('amazon')).toBe(false);
  });

  it('connectProviderForFetcher picks amazon_web when disconnected', () => {
    connMock.statuses.amazon_web = 'disconnected';
    expect(connectProviderForFetcher('amazon')).toBe('amazon_web');
  });

  it('gog not disconnected when gog_galaxy is connected', () => {
    connMock.statuses.gog = 'disconnected';
    connMock.statuses.gog_galaxy = 'connected';
    expect(isFetcherDisconnected('gog')).toBe(false);
    expect(fetcherCredentialsSatisfied('gog')).toBe(true);
  });

  it('gog reconnect suppressed when gog_galaxy is connected', () => {
    connMock.statuses.gog = 'expired';
    connMock.statuses.gog_galaxy = 'connected';
    markReconnectRequired('gog');
    expect(isFetcherReconnectRequired('gog')).toBe(false);
    expect(reconnectProviderForFetcher('gog')).toBe(null);
  });

  it('gog reconnect required when web session bad and no healthy sibling', () => {
    connMock.statuses.gog = 'connected';
    connMock.statuses.gog_galaxy = 'disconnected';
    markReconnectRequired('gog');
    expect(isFetcherReconnectRequired('gog')).toBe(true);
    expect(connectionsNavigateProvider('gog')).toBe('gog');
  });

  it('sticky failure on a connected store does not route to Connections', () => {
    connMock.statuses.steam = 'connected';
    lastRunFailedByKey.set('steam', Date.now());
    expect(connectionsNavigateProvider('steam')).toBe(null);
    lastRunFailedByKey.delete('steam');
  });

  it('auth cooldown still routes to Connections', () => {
    connMock.statuses.steam = 'connected';
    noteAuthCooldownStrike('steam');
    expect(connectionsNavigateProvider('steam')).toBe('steam');
    clearAuthCooldown('steam');
  });

  it('itch not disconnected when itch_local is connected', () => {
    connMock.statuses.itch = 'disconnected';
    connMock.statuses.itch_local = 'connected';
    expect(isFetcherDisconnected('itch')).toBe(false);
    expect(fetcherCredentialsSatisfied('itch')).toBe(true);
  });
});

describe('humanizeAge', () => {
  it('formats seconds and minutes', () => {
    expect(humanizeAge(30_000)).toBe('30s');
    expect(humanizeAge(120_000)).toBe('2m');
  });
});

describe('fetcherFreshness', () => {
  it('marks missing when no fetched_at', () => {
    state.libraryMeta = { steam: { game_count: 10 } };
    const result = fetcherFreshness({ metaKey: 'steam', countFn: null });
    expect(result.status).toBe('missing');
  });

  it('defers missing for enrich/ITAD until dashboardDataReady', () => {
    state.dashboardDataReady = false;
    state.libraryMeta = { hltb: null, itad: null };
    expect(fetcherFreshness({ key: 'hltb', metaKey: 'hltb', countFn: null }).status).toBe('pending');
    expect(fetcherFreshness({ key: 'itad', metaKey: 'itad', countFn: null }).status).toBe('pending');
    state.dashboardDataReady = true;
    expect(fetcherFreshness({ key: 'hltb', metaKey: 'hltb', countFn: null }).status).toBe('missing');
  });

  it('marks fresh for recent fetch', () => {
    state.libraryMeta = {
      steam: { game_count: 10, fetched_at: new Date().toISOString() },
    };
    const result = fetcherFreshness({ metaKey: 'steam', countFn: null });
    expect(result.status).toBe('fresh');
  });

  it('uses generated_at when fetched_at is absent (bundled claims feed)', () => {
    const iso = new Date().toISOString();
    state.libraryMeta = {
      claims: { generated_at: iso, items: [{ id: 'a' }] },
    };
    const result = fetcherFreshness({
      key: 'claims',
      metaKey: 'claims',
      countFn: m => (m?.items || []).length,
    });
    expect(result.status).toBe('fresh');
    expect(result.ageLabel).not.toBe('?');
    expect(result.iso).toBe(iso);
  });

  it('uses tighter thresholds for ITAD', () => {
    const thirtyMinAgo = new Date(Date.now() - 30 * 60_000).toISOString();
    state.libraryMeta = {
      itad: { fetched_at: thirtyMinAgo, by_key: { 'wishlist:1': {} } },
    };
    expect(fetcherFreshness({ metaKey: 'itad', countFn: null }).status).toBe('fresh');

    const twoHoursAgo = new Date(Date.now() - 2 * 60 * 60_000).toISOString();
    state.libraryMeta.itad.fetched_at = twoHoursAgo;
    expect(fetcherFreshness({ metaKey: 'itad', countFn: null }).status).toBe('recent');

    const sevenHoursAgo = new Date(Date.now() - 7 * 60 * 60_000).toISOString();
    state.libraryMeta.itad.fetched_at = sevenHoursAgo;
    expect(fetcherFreshness({ metaKey: 'itad', countFn: null }).status).toBe('stale');
  });
});

describe('diffItadDeals', () => {
  it('counts new sales and historical lows', () => {
    const prev = {
      'wishlist:1': { cut: 0, is_historical_low: false },
      'wishlist:2': { cut: 20, is_historical_low: false },
    };
    const next = {
      'wishlist:1': { cut: 25, is_historical_low: true },
      'wishlist:2': { cut: 20, is_historical_low: true },
      'wishlist:3': { cut: 10, is_historical_low: false },
    };
    expect(diffItadDeals(prev, next)).toEqual({ newSales: 2, newHistoricalLows: 2 });
  });

  it('returns zero when nothing changed', () => {
    const data = { 'wishlist:1': { cut: 10, is_historical_low: true } };
    expect(diffItadDeals(data, data)).toEqual({ newSales: 0, newHistoricalLows: 0 });
  });
});

describe('maybeAutoRefreshItad', () => {
  beforeEach(() => {
    connMock.statuses = {};
    state.prefs = {};
    state.libraryMeta = {
      itad: {
        fetched_at: new Date(Date.now() - 2 * ITAD_AUTO_REFRESH_INTERVAL_MS).toISOString(),
        by_key: { 'wishlist:1': {} },
      },
    };
  });

  it('returns early before 7am local', async () => {
    const runFn = vi.fn();
    const ok = await maybeAutoRefreshItad({
      getHour: () => 6,
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    });
    expect(ok).toBe(false);
    expect(runFn).not.toHaveBeenCalled();
  });

  it('returns early if last auto-run was less than the refresh interval ago', async () => {
    const runFn = vi.fn();
    const now = Date.now();
    const ok = await maybeAutoRefreshItad({
      getHour: () => 10,
      now,
      getLastRun: () => now - ITAD_AUTO_REFRESH_INTERVAL_MS / 2,
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    });
    expect(ok).toBe(false);
    expect(runFn).not.toHaveBeenCalled();
  });

  it('queues itad when stale and gates pass', async () => {
    const runFn = vi.fn().mockResolvedValue(true);
    const ok = await maybeAutoRefreshItad({
      getHour: () => 10,
      now: 4_000_000_000,
      getLastRun: () => 0,
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    });
    expect(ok).toBe(true);
    expect(runFn).toHaveBeenCalledWith('itad', { auto: true });
  });

  it('does not queue when submit returns false', async () => {
    const runFn = vi.fn().mockResolvedValue(false);
    const ok = await maybeAutoRefreshItad({
      getHour: () => 10,
      now: 4_000_000_000,
      getLastRun: () => 0,
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    });
    expect(ok).toBe(false);
    expect(runFn).toHaveBeenCalledWith('itad', { auto: true });
  });

  it('respects itadAutoRefreshDisabled pref', async () => {
    state.prefs.itadAutoRefreshDisabled = true;
    const runFn = vi.fn();
    expect(await maybeAutoRefreshItad({
      getHour: () => 10,
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    })).toBe(false);
    expect(runFn).not.toHaveBeenCalled();
  });

  it('returns early when ITAD provider is disconnected', async () => {
    connMock.statuses.itad = 'disconnected';
    const runFn = vi.fn();
    expect(await maybeAutoRefreshItad({
      getHour: () => 10,
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    })).toBe(false);
    expect(runFn).not.toHaveBeenCalled();
  });

  it('honors itadAutoRefreshIntervalMin pref for data-age and last-run gates', async () => {
    state.prefs.itadAutoRefreshIntervalMin = 60;
    const intervalMs = itadAutoRefreshIntervalMs();
    expect(intervalMs).toBe(60 * 60_000);
    const runFn = vi.fn().mockResolvedValue(true);
    const now = Date.now();
    state.libraryMeta.itad.fetched_at = new Date(now - 30 * 60_000).toISOString();
    expect(await maybeAutoRefreshItad({
      getHour: () => 10,
      now,
      getLastRun: () => 0,
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    })).toBe(false);
    state.libraryMeta.itad.fetched_at = new Date(now - 65 * 60_000).toISOString();
    expect(await maybeAutoRefreshItad({
      getHour: () => 10,
      now,
      getLastRun: () => 0,
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    })).toBe(true);
  });
});

describe('formatRefreshIntervalLabel', () => {
  it('formats minutes, whole hours, and mixed durations', () => {
    expect(formatRefreshIntervalLabel(30)).toBe('30m');
    expect(formatRefreshIntervalLabel(45)).toBe('45m');
    expect(formatRefreshIntervalLabel(60)).toBe('1h');
    expect(formatRefreshIntervalLabel(120)).toBe('2h');
    expect(formatRefreshIntervalLabel(90)).toBe('1h 30m');
    expect(formatRefreshIntervalLabel('nope')).toBe('');
  });
});

describe('maybeAutoRefreshClaims', () => {
  beforeEach(() => {
    connMock.statuses = {};
    state.prefs = {};
    state.libraryMeta = {
      claims: {
        fetched_at: new Date(Date.now() - 2 * CLAIMS_AUTO_REFRESH_INTERVAL_MS).toISOString(),
      },
    };
  });

  it('falls back to the default interval without a pref', () => {
    expect(claimsAutoRefreshIntervalMs()).toBe(CLAIMS_AUTO_REFRESH_INTERVAL_MS);
  });

  it('honors claimsAutoRefreshIntervalMin pref (clamped 30-360 min)', () => {
    state.prefs.claimsAutoRefreshIntervalMin = 90;
    expect(claimsAutoRefreshIntervalMs()).toBe(90 * 60_000);
    state.prefs.claimsAutoRefreshIntervalMin = 5;
    expect(claimsAutoRefreshIntervalMs()).toBe(30 * 60_000);
    state.prefs.claimsAutoRefreshIntervalMin = 9999;
    expect(claimsAutoRefreshIntervalMs()).toBe(360 * 60_000);
  });

  it('respects claimsAutoRefreshDisabled pref', async () => {
    state.prefs.claimsAutoRefreshDisabled = true;
    const runFn = vi.fn();
    expect(await maybeAutoRefreshClaims({
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    })).toBe(false);
    expect(runFn).not.toHaveBeenCalled();
  });

  it('queues claims when stale and gates pass', async () => {
    const runFn = vi.fn().mockResolvedValue(true);
    const ok = await maybeAutoRefreshClaims({
      now: 4_000_000_000,
      getLastRun: () => 0,
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    });
    expect(ok).toBe(true);
    expect(runFn).toHaveBeenCalledWith('claims', { auto: true });
  });

  it('does not queue when submit returns false', async () => {
    const runFn = vi.fn().mockResolvedValue(false);
    const ok = await maybeAutoRefreshClaims({
      now: 4_000_000_000,
      getLastRun: () => 0,
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    });
    expect(ok).toBe(false);
    expect(runFn).toHaveBeenCalledWith('claims', { auto: true });
  });

  it('returns early when last auto-run is within the interval', async () => {
    const runFn = vi.fn();
    const now = Date.now();
    expect(await maybeAutoRefreshClaims({
      now,
      getLastRun: () => now - CLAIMS_AUTO_REFRESH_INTERVAL_MS / 2,
      isApiAvailable: () => true,
      stateFor: () => null,
      runFn,
    })).toBe(false);
    expect(runFn).not.toHaveBeenCalled();
  });
});

describe('clearClaimsLastAutoRun', () => {
  it('invokes clearLastRun dep', () => {
    const clearLastRun = vi.fn();
    clearClaimsLastAutoRun({ clearLastRun });
    expect(clearLastRun).toHaveBeenCalledTimes(1);
  });
});

describe('noteFetcherAutoRefreshSubmitted', () => {
  it('stamps claims and ITAD success cooldown at POST accept', () => {
    const setClaims = vi.fn();
    const setItad = vi.fn();
    const now = 4_000_000_000;
    noteFetcherAutoRefreshSubmitted('claims', { now, setLastRun: setClaims });
    noteFetcherAutoRefreshSubmitted('itad', { now, setLastRun: setItad });
    expect(setClaims).toHaveBeenCalledWith(now);
    expect(setItad).toHaveBeenCalledWith(now);
  });

  it('ignores unrelated fetcher keys', () => {
    const setLastRun = vi.fn();
    noteFetcherAutoRefreshSubmitted('steam', { setLastRun });
    expect(setLastRun).not.toHaveBeenCalled();
  });

  it('fail backoff can overwrite a prior success stamp (no post-return race)', () => {
    const setLastRun = vi.fn();
    const now = 4_000_000_000;
    noteFetcherAutoRefreshSubmitted('claims', { now, setLastRun });
    noteFetcherAutoRefreshFailed('claims', {
      now: now + 2_000,
      intervalMs: CLAIMS_AUTO_REFRESH_INTERVAL_MS,
      backoffMs: CLAIMS_AUTO_FAIL_BACKOFF_MS,
      setLastRun,
    });
    expect(setLastRun).toHaveBeenLastCalledWith(
      now + 2_000 - CLAIMS_AUTO_REFRESH_INTERVAL_MS + CLAIMS_AUTO_FAIL_BACKOFF_MS,
    );
  });

  it('fail backoff uses the cycle latch, not the banner pending flag', () => {
    const setLastRun = vi.fn();
    const now = 4_000_000_000;
    // Submitted arms the latch; banner pending is intentionally left unset.
    noteFetcherAutoRefreshSubmitted('claims', { now, setLastRun });
    noteFetcherAutoRefreshFailed('claims', {
      now: now + 2_000,
      intervalMs: CLAIMS_AUTO_REFRESH_INTERVAL_MS,
      backoffMs: CLAIMS_AUTO_FAIL_BACKOFF_MS,
      setLastRun,
    });
    expect(setLastRun).toHaveBeenLastCalledWith(
      now + 2_000 - CLAIMS_AUTO_REFRESH_INTERVAL_MS + CLAIMS_AUTO_FAIL_BACKOFF_MS,
    );
  });

  it('does not rewrite cooldown for manual (non-auto) fails', () => {
    const setLastRun = vi.fn();
    noteFetcherAutoRefreshFailed('claims', { setLastRun });
    expect(setLastRun).not.toHaveBeenCalled();
  });

  it('does not rewrite cooldown after a successful cycle clear', () => {
    const setLastRun = vi.fn();
    const now = 4_000_000_000;
    noteFetcherAutoRefreshSubmitted('claims', { now, setLastRun });
    clearFetcherAutoRefreshCycle('claims');
    noteFetcherAutoRefreshFailed('claims', { setLastRun });
    expect(setLastRun).toHaveBeenCalledTimes(1);
    expect(setLastRun).toHaveBeenCalledWith(now);
  });
});

describe('noteClaimsAutoRunFailed / noteItadAutoRunFailed', () => {
  it('schedules claims retry after fail backoff, not a full interval', () => {
    const setLastRun = vi.fn();
    const now = 4_000_000_000;
    const interval = CLAIMS_AUTO_REFRESH_INTERVAL_MS;
    noteClaimsAutoRunFailed({
      now,
      intervalMs: interval,
      backoffMs: CLAIMS_AUTO_FAIL_BACKOFF_MS,
      setLastRun,
    });
    expect(setLastRun).toHaveBeenCalledWith(now - interval + CLAIMS_AUTO_FAIL_BACKOFF_MS);
  });

  it('schedules ITAD retry after fail backoff', () => {
    const setLastRun = vi.fn();
    const now = 4_000_000_000;
    const interval = ITAD_AUTO_REFRESH_INTERVAL_MS;
    noteItadAutoRunFailed({
      now,
      intervalMs: interval,
      backoffMs: ITAD_AUTO_FAIL_BACKOFF_MS,
      setLastRun,
    });
    expect(setLastRun).toHaveBeenCalledWith(now - interval + ITAD_AUTO_FAIL_BACKOFF_MS);
  });

  it('markRunFailed applies claims fail backoff instead of clearing cooldown', () => {
    const key = claimsLastAutoRunKey();
    document.body.innerHTML = '<div id="fetcherRunLog"></div><div id="dashboardFetcherHealth"></div>';
    const t0 = Date.now();
    noteFetcherAutoRefreshSubmitted('claims', { now: t0 });
    armPendingAutoRunBanner('claims');
    fetcherRunner.markRunFailedForTest('claims', 'exit 3 refuse');
    const stamped = Number(localStorage.getItem(key));
    expect(stamped).toBeGreaterThan(t0 - CLAIMS_AUTO_REFRESH_INTERVAL_MS);
    expect(stamped).toBeLessThanOrEqual(t0 - CLAIMS_AUTO_REFRESH_INTERVAL_MS + CLAIMS_AUTO_FAIL_BACKOFF_MS + 250);
    fetcherRunner.clearRunFailedForTest('claims');
  });

  it('markRunFailed applies ITAD fail backoff', () => {
    const key = itadLastAutoRunKey();
    document.body.innerHTML = '<div id="fetcherRunLog"></div><div id="dashboardFetcherHealth"></div>';
    const t0 = Date.now();
    noteFetcherAutoRefreshSubmitted('itad', { now: t0 });
    armPendingAutoRunBanner('itad');
    fetcherRunner.markRunFailedForTest('itad', 'exit 1');
    const stamped = Number(localStorage.getItem(key));
    expect(stamped).toBeGreaterThan(t0 - ITAD_AUTO_REFRESH_INTERVAL_MS);
    expect(stamped).toBeLessThanOrEqual(t0 - ITAD_AUTO_REFRESH_INTERVAL_MS + ITAD_AUTO_FAIL_BACKOFF_MS + 50);
    fetcherRunner.clearRunFailedForTest('itad');
  });

  it('markRunFailed does not touch claims cooldown for other fetchers', () => {
    const key = claimsLastAutoRunKey();
    const prior = String(Date.now() - 999_999);
    localStorage.setItem(key, prior);
    document.body.innerHTML = '<div id="fetcherRunLog"></div><div id="dashboardFetcherHealth"></div>';
    fetcherRunner.markRunFailedForTest('steam', 'exit 1');
    expect(localStorage.getItem(key)).toBe(prior);
    fetcherRunner.clearRunFailedForTest('steam');
  });
});

describe('fetcherRunner.run disconnected wall', () => {
  beforeEach(() => {
    connMock.loaded = true;
    connMock.statuses = { gog: 'disconnected' };
    document.body.innerHTML = '<div id="fetcherRunLog"></div><div id="dashboardFetcherHealth"></div>';
    showReconnectBanner.mockClear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
  });

  it('does not POST when provider is disconnected', async () => {
    let runPosted = false;
    vi.stubGlobal('fetch', vi.fn(async (url, opts = {}) => {
      const u = String(url);
      if (u.includes('/api/runs') && !opts.method) {
        return { ok: true, json: async () => ({ active: null, queue: [], history: [] }) };
      }
      if (u.includes('/api/fetchers')) {
        return {
          ok: true,
          json: async () => ({
            fetchers: [{
              key: 'gog',
              label: 'GOG',
              metaKey: 'gog',
              group: 'library',
              color: '#9d4edd',
              cmd: 'fetch_gog.py',
              available: true,
            }],
          }),
        };
      }
      if (u.includes('/api/run/') && opts.method === 'POST') {
        runPosted = true;
        return { ok: true, json: async () => ({ run_id: 'r1' }) };
      }
      return { ok: false };
    }));
    await fetcherRunner.probeApi(true);
    await fetcherRunner.run('gog');
    fetcherRunner.flushLinesNow();
    expect(runPosted).toBe(false);
    expect(showReconnectBanner).toHaveBeenCalledWith(['gog']);
    const log = document.querySelector('.fh-log-line');
    expect(log?.textContent).toMatch(/not connected/i);
  });
});

describe('serverChipState', () => {
  it('maps launching and cancelling to running chip state', () => {
    expect(serverChipState('launching')).toBe('running');
    expect(serverChipState('cancelling')).toBe('running');
    expect(serverChipState('running')).toBe('running');
    expect(serverChipState('queued')).toBe('queued');
    expect(serverChipState('done')).toBeNull();
  });
});

describe('fetchWithTimeout', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('resolves when fetch completes before timeout', async () => {
    const fetchMock = vi.fn(() => Promise.resolve({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);
    const p = fetchWithTimeout('/api/runs', {}, 1000);
    await expect(p).resolves.toEqual({ ok: true });
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/runs',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
  });

  it('rejects with server not responding when fetch hangs', async () => {
    vi.useRealTimers();
    vi.stubGlobal('fetch', (_url, opts) => new Promise((_, reject) => {
      opts.signal.addEventListener('abort', () => {
        reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }));
      });
    }));
    await expect(fetchWithTimeout('/api/runs', {}, 30)).rejects.toThrow('server not responding');
  });
});

function mountFetcherHealthSlot(steamAgeText = '5m') {
  document.body.innerHTML = `
    <div id="dashboardFetcherHealth">
      <button type="button" class="fh-chip" data-fetcher-key="steam">
        <span class="fh-chip-age">${steamAgeText}</span>
      </button>
      <button type="button" class="fh-chip" data-fetcher-key="gog">
        <span class="fh-chip-age">running</span>
      </button>
    </div>
  `;
}

describe('refreshChipAgesInPlace', () => {
  beforeEach(() => {
    stopAgeTicker();
    stopFastAgeTick();
    document.body.innerHTML = '';
    state.libraryMeta = {};
  });

  afterEach(() => {
    stopAgeTicker();
    stopFastAgeTick();
    document.body.innerHTML = '';
  });

  it('updates plain-age chip from logged fetched_at', () => {
    const fetchedAt = new Date(Date.now() - 3 * 60_000).toISOString();
    state.libraryMeta = { steam: { game_count: 10, fetched_at: fetchedAt } };
    mountFetcherHealthSlot('stale');
    const sources = [{ key: 'steam', metaKey: 'steam', countFn: null }];
    expect(refreshChipAgesInPlace({ sources, stateFor: () => null })).toBe(true);
    const age = document.querySelector('[data-fetcher-key="steam"] .fh-chip-age');
    expect(age.textContent).toBe('3m');
  });

  it('leaves running chip untouched', () => {
    const fetchedAt = new Date(Date.now() - 3 * 60_000).toISOString();
    state.libraryMeta = {
      steam: { game_count: 10, fetched_at: fetchedAt },
      gog: { game_count: 5, fetched_at: fetchedAt },
    };
    mountFetcherHealthSlot('3m');
    const sources = [
      { key: 'steam', metaKey: 'steam', countFn: null },
      { key: 'gog', metaKey: 'gog', countFn: null },
    ];
    refreshChipAgesInPlace({ sources, stateFor: (k) => (k === 'gog' ? 'running' : null) });
    expect(document.querySelector('[data-fetcher-key="gog"] .fh-chip-age').textContent).toBe('running');
  });

  it('clamps future fetched_at to 0s', () => {
    const future = new Date(Date.now() + 5_000).toISOString();
    state.libraryMeta = { steam: { game_count: 1, fetched_at: future } };
    mountFetcherHealthSlot('—');
    const sources = [{ key: 'steam', metaKey: 'steam', countFn: null }];
    refreshChipAgesInPlace({ sources, stateFor: () => null });
    expect(document.querySelector('[data-fetcher-key="steam"] .fh-chip-age').textContent).toBe('0s');
  });

  it('skips DOM writes when document is hidden', () => {
    const fetchedAt = new Date(Date.now() - 90_000).toISOString();
    state.libraryMeta = { steam: { game_count: 10, fetched_at: fetchedAt } };
    mountFetcherHealthSlot('old');
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    const sources = [{ key: 'steam', metaKey: 'steam', countFn: null }];
    expect(refreshChipAgesInPlace({ sources, stateFor: () => null })).toBe(true);
    expect(document.querySelector('[data-fetcher-key="steam"] .fh-chip-age').textContent).toBe('old');
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  });

  it('returns false when panel is missing', () => {
    document.body.innerHTML = '';
    expect(refreshChipAgesInPlace({ sources: [], stateFor: () => null })).toBe(false);
  });
});

describe('age tickers', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: false });
    stopAgeTicker();
    stopFastAgeTick();
    document.body.innerHTML = '';
    state.libraryMeta = {};
  });

  afterEach(() => {
    stopAgeTicker();
    stopFastAgeTick();
    vi.useRealTimers();
    document.body.innerHTML = '';
  });

  it('ensureAgeTicker is idempotent', () => {
    const spy = vi.spyOn(globalThis, 'setInterval');
    ensureAgeTicker();
    expect(spy).toHaveBeenCalledTimes(1);
    ensureAgeTicker();
    expect(spy).toHaveBeenCalledTimes(1);
    stopAgeTicker();
    spy.mockRestore();
  });

  it('fast tick self-stops after 60 interval fires', () => {
    startFastAgeTick();
    expect(isFastAgeTickActive()).toBe(true);
    vi.advanceTimersByTime(60_000);
    expect(isFastAgeTickActive()).toBe(false);
  });
});

describe('reconnect-required state', () => {
  beforeEach(() => {
    localStorage.clear();
    clearReconnectRequired('gog');
    clearReconnectRequired('psn');
    clearReconnectRequired('xbox_wishlist');
    resetAuthStatusTransitionsForTest();
    fetcherRunner.resetPillAggregatesForTest();
    isProviderConnected.mockReturnValue(false);
  });

  afterEach(() => {
    fetcherRunner.resetPillAggregatesForTest();
    clearReconnectRequired('xbox_wishlist');
    resetAuthStatusTransitionsForTest();
  });

  it('marks provider reconnect-required and maps to fetcher key', () => {
    markReconnectRequired('gog');
    expect(isProviderReconnectRequired('gog')).toBe(true);
    expect(reconnectRequiredForFetcherKey('gog')).toBe(true);
    expect(reconnectRequiredForFetcherKey('steam')).toBe(false);
  });

  it('dismiss hides reconnect-required until cleared', () => {
    markReconnectRequired('psn');
    dismissReconnectRequired('psn');
    expect(isProviderReconnectRequired('psn')).toBe(false);
    expect(localStorage.getItem('baklog-reconnect-dismissed')).toContain('psn');
  });

  it('stays reconnect-required while server status is still connected', () => {
    markReconnectRequired('gog');
    ingestAuthStatusProviders([{ key: 'gog', status: 'connected' }]);
    expect(isProviderReconnectRequired('gog')).toBe(true);
  });

  it('clearReconnectRequired drops reconnect flag after user reconnects', () => {
    markReconnectRequired('gog');
    clearReconnectRequired('gog');
    expect(isProviderReconnectRequired('gog')).toBe(false);
  });

  it('syncReconnectFromAuthStatus marks expired providers', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({
      ok: true,
      json: () => Promise.resolve({
        providers: [
          { key: 'gog', status: 'expired' },
          { key: 'psn', status: 'connected' },
        ],
      }),
    })));
    await syncReconnectFromAuthStatus();
    expect(isProviderReconnectRequired('gog')).toBe(true);
    expect(isProviderReconnectRequired('psn')).toBe(false);
  });

  it('max auth cooldown strike marks reconnect-required', () => {
    const maxStrikes = 3;
    for (let i = 0; i < maxStrikes - 1; i++) noteAuthCooldownStrike('gog');
    expect(isProviderReconnectRequired('gog')).toBe(false);
    noteAuthCooldownStrike('gog');
    expect(isProviderReconnectRequired('gog')).toBe(true);
    expect(authCooldownDurationMs(maxStrikes)).toBe(60 * 60_000);
  });

  it('clearReconnectRequired removes state and dismiss flag', () => {
    markReconnectRequired('gog');
    dismissReconnectRequired('gog');
    clearReconnectRequired('gog');
    markReconnectRequired('gog');
    expect(isProviderReconnectRequired('gog')).toBe(true);
  });

  it('does not clear sticky fail on reconnect-required flag alone while still connected', () => {
    processAuthStatusTransitions([{ key: 'xbox_wishlist', status: 'connected' }]);
    fetcherRunner.markRunFailedForTest('wishlistXbox');
    markReconnectRequired('xbox_wishlist');
    expect(fetcherRunner.isRunFailedForTest('wishlistXbox')).toBe(true);
    document.dispatchEvent(new CustomEvent('baklog:auth-status', {
      detail: { providers: [{ key: 'xbox_wishlist', status: 'connected' }] },
    }));
    // mark_invalid can leave status=connected while reconnect-required is set;
    // clearing sticky here caused chips to flap during Connect.
    expect(fetcherRunner.isRunFailedForTest('wishlistXbox')).toBe(true);
    expect(isProviderReconnectRequired('xbox_wishlist')).toBe(false);
  });

  it('connected event clears failed chip when provider transitions from expired', () => {
    processAuthStatusTransitions([{ key: 'xbox_wishlist', status: 'expired' }]);
    fetcherRunner.markRunFailedForTest('wishlistXbox');
    document.dispatchEvent(new CustomEvent('baklog:auth-status', {
      detail: { providers: [{ key: 'xbox_wishlist', status: 'connected' }] },
    }));
    expect(fetcherRunner.isRunFailedForTest('wishlistXbox')).toBe(false);
  });

  it('connected event clears failed chip when provider transitions from disconnected', () => {
    processAuthStatusTransitions([{ key: 'xbox_wishlist', status: 'disconnected' }]);
    fetcherRunner.markRunFailedForTest('wishlistXbox');
    document.dispatchEvent(new CustomEvent('baklog:auth-status', {
      detail: { providers: [{ key: 'xbox_wishlist', status: 'connected' }] },
    }));
    expect(fetcherRunner.isRunFailedForTest('wishlistXbox')).toBe(false);
  });

  it('connected event does not clear failed chip on repeat poll when already connected', () => {
    processAuthStatusTransitions([{ key: 'xbox_wishlist', status: 'connected' }]);
    fetcherRunner.markRunFailedForTest('wishlistXbox');
    document.dispatchEvent(new CustomEvent('baklog:auth-status', {
      detail: { providers: [{ key: 'xbox_wishlist', status: 'connected' }] },
    }));
    expect(fetcherRunner.isRunFailedForTest('wishlistXbox')).toBe(true);
  });

  it('markRunFailed keeps sticky after the flash timer clears', () => {
    vi.useFakeTimers();
    try {
      fetcherRunner.markRunFailedForTest('steam', 'stream give-up');
      expect(fetcherRunner.stateFor('steam')).toBe('failed');
      expect(fetcherRunner.isRunFailedForTest('steam')).toBe(true);
      vi.advanceTimersByTime(15_000);
      expect(fetcherRunner.stateFor('steam')).toBe(null);
      expect(fetcherRunner.isRunFailedForTest('steam')).toBe(true);
    } finally {
      fetcherRunner.clearRunFailedForTest('steam');
      vi.useRealTimers();
    }
  });

  it('dismissStickyFailedState clears sticky failed for dual-source amazon_web', () => {
    fetcherRunner.markRunFailedForTest('amazon');
    dismissStickyFailedState({ provider: 'amazon_web' });
    expect(fetcherRunner.isRunFailedForTest('amazon')).toBe(false);
  });
});

describe('syncLogPanelChrome', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <div id="fetcherRunLog" class="fh-log open">
        <span class="fh-log-title" data-role="title">Fetcher log</span>
        <span class="fh-log-status queued" data-role="status">queued</span>
        <div class="fh-log-body" data-role="body"></div>
      </div>`;
  });

  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('maps launching to Launching title and launching badge', () => {
    fetcherRunner.syncLogPanelChrome({ label: 'Covers', key: 'steamCovers' }, 'launching');
    const title = document.querySelector('[data-role="title"]');
    const status = document.querySelector('[data-role="status"]');
    expect(title?.textContent).toBe('Launching: Covers');
    expect(status?.textContent).toBe('launching');
    expect(status?.classList.contains('launching')).toBe(true);
    expect(document.querySelector('.fh-log-body')?.getAttribute('data-running')).toBe('1');
  });

  it('keeps the full status text in a tooltip for long progress summaries', () => {
    const extra = '[3/10] (30%) PSN library capture (title stats, trophies, entitlements)';
    fetcherRunner.syncLogPanelChrome({ label: 'PSN', key: 'psn' }, 'running', extra);
    const status = document.querySelector('[data-role="status"]');
    expect(status?.textContent).toBe(`running · ${extra}`);
    expect(status?.getAttribute('title')).toBe(`running · ${extra}`);
  });

  it('maps queued with extra to Queued title and queue position badge', () => {
    fetcherRunner.syncLogPanelChrome(
      { label: 'Cross-store', key: 'crossStore' },
      'queued',
      '2 of 2 — waiting for Covers',
    );
    expect(document.querySelector('[data-role="title"]')?.textContent).toBe(
      'Queued: Cross-store',
    );
    expect(document.querySelector('[data-role="status"]')?.textContent).toBe(
      'queued · 2 of 2 — waiting for Covers',
    );
  });

  it('maps running to Running title and running badge', () => {
    fetcherRunner.syncLogPanelChrome({ label: 'HLTB', key: 'hltb' }, 'running', '12.3s');
    expect(document.querySelector('[data-role="title"]')?.textContent).toBe('Running: HLTB');
    expect(document.querySelector('[data-role="status"]')?.textContent).toBe('running · 12.3s');
    expect(document.querySelector('[data-role="status"]')?.classList.contains('running')).toBe(true);
  });

  it('maps cancelling to Running title with cancelling extra', () => {
    fetcherRunner.syncLogPanelChrome({ label: 'Nintendo', key: 'nintendo' }, 'cancelling');
    expect(document.querySelector('[data-role="title"]')?.textContent).toBe('Running: Nintendo');
    expect(document.querySelector('[data-role="status"]')?.textContent).toBe('running · cancelling');
  });

  it('maps done to done badge', () => {
    fetcherRunner.syncLogPanelChrome({ label: 'Steam', key: 'steam' }, 'done', '4.2s');
    expect(document.querySelector('[data-role="status"]')?.textContent).toBe('done · 4.2s');
    expect(document.querySelector('[data-role="status"]')?.classList.contains('done')).toBe(true);
  });
});

describe('SSE stream resume cursor', () => {
  it('streamUrl includes ?since after lines are recorded', () => {
    const runId = 'test-run-seq';
    fetcherRunner.recordLineSeqForTest(runId, 12);
    expect(fetcherRunner.streamUrlForTest(runId)).toBe('/api/stream/test-run-seq?since=12');
    expect(fetcherRunner.streamUrlForTest('fresh-run')).toBe('/api/stream/fresh-run');
  });
});

describe('log line caps and rAF batching', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <div id="fetcherRow" class="fh-row is-expanded">
        <div id="dashboardFetcherHealth"></div>
        <div id="fetcherRunLog" class="fh-log"></div>
      </div>`;
    fetcherRunner.reopenLogPanel();
  });

  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  it('appendLine schedules a single rAF for a burst of lines', () => {
    const rafSpy = vi.spyOn(globalThis, 'requestAnimationFrame').mockImplementation(() => 42);
    fetcherRunner.appendLineForTest('a');
    fetcherRunner.appendLineForTest('b');
    fetcherRunner.appendLineForTest('c');
    expect(rafSpy).toHaveBeenCalledTimes(1);
    fetcherRunner.flushLinesNow();
    const text = document.querySelector('[data-role="body"]')?.textContent || '';
    expect(text).toContain('a');
    expect(text).toContain('b');
    expect(text).toContain('c');
  });

  it('evicts oldest DOM lines past LOG_DOM_CAP', () => {
    for (let i = 0; i < 4010; i++) {
      fetcherRunner.appendLineForTest(`line ${i}`);
    }
    fetcherRunner.flushLinesNow();
    const body = document.querySelector('[data-role="body"]');
    expect(body?.children.length).toBeLessThanOrEqual(4000);
    expect(body?.firstChild?.textContent).toContain('line 10');
  });

  it('logLevelKindForTest maps semantic levels to log line classes', () => {
    expect(fetcherRunner.logLevelKindForTest()).toEqual({
      cmd: 'cmd',
      output: 'stdout',
      info: 'meta',
      warn: 'warn',
      error: 'stderr',
    });
  });

  it.each([
    ['info', 'meta'],
    ['warn', 'warn'],
    ['error', 'stderr'],
    ['cmd', 'cmd'],
    ['output', 'stdout'],
  ])('logEventForTest(%s) renders fh-log-line %s', (level, kind) => {
    fetcherRunner.logEventForTest(level, `level-${level}`);
    fetcherRunner.flushLinesNow();
    const line = document.querySelector(`[data-role="body"] .fh-log-line.${kind}`);
    expect(line?.textContent).toBe(`level-${level}`);
  });
});

describe('reconcileRunStateFromSnapshot', () => {
  it('clears stale running chip when run finished in history', () => {
    fetcherRunner.markChipStateForTest('hltb', 'running', 'run-hltb-1');
    expect(fetcherRunner.stateFor('hltb')).toBe('running');
    fetcherRunner.reconcileRunStateFromSnapshot({
      active: null,
      queue: [],
      history: [
        {
          id: 'done1',
          key: 'hltb',
          status: 'done',
          exit_code: 0,
          ended_at: Date.now() / 1000,
        },
      ],
    });
    expect(fetcherRunner.stateFor('hltb')).toBeNull();
  });

  it('clears zombie EventSource when history shows finished (missed done)', () => {
    fetcherRunner.markChipStateForTest('claims', 'running', '732655ccd4fc');
    fetcherRunner.attachStreamForTest('732655ccd4fc', 'claims', {
      readyState: 0, // EventSource.CONNECTING
      close() {},
      onerror: null,
    });
    expect(fetcherRunner.hasStreamForTest('732655ccd4fc')).toBe(true);
    fetcherRunner.reconcileRunStateFromSnapshot({
      active: null,
      queue: [],
      history: [
        {
          id: '732655ccd4fc',
          key: 'claims',
          status: 'done',
          exit_code: 0,
          ended_at: Date.now() / 1000,
        },
      ],
    });
    expect(fetcherRunner.stateFor('claims')).toBeNull();
    expect(fetcherRunner.hasStreamForTest('732655ccd4fc')).toBe(false);
  });

  it('CONNECTING transport errors wait under streak max then go hard', () => {
    const runId = 'connect-streak-1';
    const max = fetcherRunner.CONNECTING_ERROR_STREAK_MAX;
    const es = { readyState: 0 }; // EventSource.CONNECTING
    fetcherRunner.clearConnectingStreakForTest(runId);
    for (let i = 1; i < max; i += 1) {
      expect(fetcherRunner.noteConnectingTransportErrorForTest(runId, es)).toBe('wait');
      expect(fetcherRunner.getConnectingStreakForTest(runId)).toBe(i);
    }
    expect(fetcherRunner.noteConnectingTransportErrorForTest(runId, es)).toBe('hard');
    expect(fetcherRunner.getConnectingStreakForTest(runId)).toBe(0);
    expect(
      fetcherRunner.noteConnectingTransportErrorForTest(runId, { readyState: 2 }),
    ).toBe('hard');
  });

  it('tracks enrich lane runs in inFlightKeys', () => {
    fetcherRunner.markChipStateForTest('hltb', 'running', 'run-hltb-1');
    fetcherRunner.reconcileRunStateFromSnapshot({
      active: null,
      queue: [],
      enrich_active: { key: 'hltb', id: 'run-hltb-1', status: 'running' },
      enrich_queue: [],
      history: [],
    });
    expect(fetcherRunner.stateFor('hltb')).toBe('running');
    fetcherRunner.markChipStateForTest('hltb', null);
  });
});

describe('lane-aware queue slots', () => {
  const stubFetchers = () => {
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      const u = String(url);
      if (u.includes('/api/runs')) {
        return { ok: true, json: async () => ({ active: null, queue: [], history: [] }) };
      }
      if (u.includes('/api/fetchers')) {
        return {
          ok: true,
          json: async () => ({
            fetchers: [
              { key: 'steam', label: 'Steam', group: 'library', metaKey: 'steam', available: true },
              { key: 'hltb', label: 'HLTB', group: 'enrich', metaKey: 'hltb', available: true },
            ],
          }),
        };
      }
      return { ok: false };
    }));
  };

  beforeEach(async () => {
    stubFetchers();
    fetcherRunner.invalidateApiProbe();
    await fetcherRunner.probeApi(true);
    fetcherRunner.applyServerSnapshotInFlight({});
    fetcherRunner.markChipStateForTest('steam', null);
    fetcherRunner.markChipStateForTest('hltb', null);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    fetcherRunner.applyServerSnapshotInFlight({});
    fetcherRunner.markChipStateForTest('steam', null);
    fetcherRunner.markChipStateForTest('hltb', null);
  });

  it('fetcher lane busy blocks library keys only', () => {
    fetcherRunner.applyServerSnapshotInFlight({
      active: { key: 'steam', id: 'r1', status: 'running' },
    });
    expect(fetcherRunner.isQueueFullForKey('steam')).toBe(true);
    expect(fetcherRunner.isQueueFullForKey('hltb')).toBe(false);
    expect(fetcherRunner.getLastServerInFlight()).toBe(true);
    expect(fetcherRunner.queueOwnerLabelForKey('amazon')).toMatch(/Steam/i);
    expect(fetcherRunner.queueFullMessageForKey('amazon')).toMatch(/Steam/i);
  });

  it('enrich lane busy blocks enrich keys only', () => {
    fetcherRunner.applyServerSnapshotInFlight({
      enrich_active: { key: 'hltb', id: 'r2', status: 'running' },
    });
    expect(fetcherRunner.isQueueFullForKey('hltb')).toBe(true);
    expect(fetcherRunner.isQueueFullForKey('steam')).toBe(false);
    expect(fetcherRunner.queueOwnerLabelForKey('hltb')).toBe('HLTB');
    expect(fetcherRunner.queueFullMessageForKey('hltb')).toMatch(/HLTB is running/);
  });

  it('both lanes busy block both key types', () => {
    fetcherRunner.applyServerSnapshotInFlight({
      active: { key: 'steam', id: 'r1', status: 'running' },
      enrich_active: { key: 'hltb', id: 'r2', status: 'running' },
    });
    expect(fetcherRunner.isQueueFullForKey('steam')).toBe(true);
    expect(fetcherRunner.isQueueFullForKey('hltb')).toBe(true);
  });

  it('client-side running state is lane-scoped', () => {
    fetcherRunner.markChipStateForTest('steam', 'running', 'run-steam-1');
    expect(fetcherRunner.isQueueFullForKey('steam')).toBe(true);
    expect(fetcherRunner.isQueueFullForKey('hltb')).toBe(false);
    fetcherRunner.markChipStateForTest('steam', null);
    fetcherRunner.markChipStateForTest('hltb', 'running', 'run-hltb-1');
    expect(fetcherRunner.isQueueFullForKey('hltb')).toBe(true);
    expect(fetcherRunner.isQueueFullForKey('steam')).toBe(false);
    fetcherRunner.markChipStateForTest('hltb', null);
  });
});

describe('queue-full chips stay clickable', () => {
  const stubFetchers = () => {
    vi.stubGlobal('fetch', vi.fn(async (url, init) => {
      const u = String(url);
      if (u.includes('/api/runs') && !(init?.method || 'GET').toUpperCase().includes('POST')) {
        return { ok: true, json: async () => ({ active: null, queue: [], history: [] }) };
      }
      if (u.includes('/api/fetchers')) {
        return {
          ok: true,
          json: async () => ({
            fetchers: [
              { key: 'steam', label: 'Steam', group: 'library', metaKey: 'steam', color: '#1b2838', cmd: 'fetch_steam.py', available: true },
              { key: 'humble', label: 'Humble', group: 'library', metaKey: 'humble', color: '#cc2929', cmd: 'fetch_humble.py', available: true },
              { key: 'hltb', label: 'HLTB', group: 'enrich', metaKey: 'hltb', color: '#5a9', cmd: 'enrich_hltb.py', available: true },
              { key: 'steamReviews', label: 'Reviews', group: 'enrich', metaKey: 'steam_reviews', color: '#66c', cmd: 'enrich_steam_reviews.py', available: true },
            ],
          }),
        };
      }
      if (u.includes('/api/run/')) {
        return { ok: false, status: 500, text: async () => 'should not submit' };
      }
      return { ok: false };
    }));
  };

  beforeEach(async () => {
    stubFetchers();
    document.body.innerHTML = `
      <div id="dashboardFetcherHealth"></div>
      <div id="fetcherRunLog">
        <div class="fh-log-body" data-role="body"></div>
      </div>
      <div id="fetcherPopover" class="hidden"></div>
      <div id="fetcherPopoverBackdrop" class="hidden"></div>
    `;
    connMock.loaded = true;
    connMock.statuses = { steam: 'connected', humble: 'connected' };
    isProviderConnected.mockImplementation(() => true);
    fetcherRunner.invalidateApiProbe();
    await fetcherRunner.probeApi(true);
    fetcherRunner.applyServerSnapshotInFlight({});
    fetcherRunner.markChipStateForTest('steam', null);
    fetcherRunner.markChipStateForTest('humble', null);
    fetcherRunner.markChipStateForTest('hltb', null);
    fetcherRunner.markChipStateForTest('steamReviews', null);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    isProviderConnected.mockImplementation(() => false);
    fetcherRunner.markChipStateForTest('steam', null);
    fetcherRunner.markChipStateForTest('humble', null);
    fetcherRunner.markChipStateForTest('hltb', null);
    fetcherRunner.markChipStateForTest('steamReviews', null);
    fetcherRunner.applyServerSnapshotInFlight({});
    document.body.innerHTML = '';
  });

  it('fetcher-lane busy: other library chip enabled + queue-blocked; run() logs owner', async () => {
    // Client-side running state (lane-scoped) — survives /api/runs idle polls.
    fetcherRunner.markChipStateForTest('steam', 'running', 'r1');
    renderDashboardFetcherHealth();
    const chip = document.querySelector('.fh-chip[data-fetcher-key="humble"]');
    expect(chip).not.toBeNull();
    expect(chip.disabled).toBe(false);
    expect(chip.classList.contains('fh-chip-queue-blocked')).toBe(true);
    expect(chip.title).toMatch(/Queue full/i);

    const ok = await fetcherRunner.run('humble');
    expect(ok).toBe(false);
    fetcherRunner.flushLinesNow();
    const logText = document.querySelector('[data-role="body"]')?.textContent
      || document.querySelector('.fh-log-body')?.textContent
      || '';
    expect(logText).toMatch(/Queue full/i);
    expect(logText).toMatch(/Steam/i);
  });

  it('enrich-lane busy: other enrich chip enabled + queue-blocked; run() logs owner', async () => {
    fetcherRunner.markChipStateForTest('hltb', 'running', 'r2');
    renderDashboardFetcherHealth();
    const chip = document.querySelector('.fh-chip[data-fetcher-key="steamReviews"]');
    expect(chip).not.toBeNull();
    expect(chip.disabled).toBe(false);
    expect(chip.classList.contains('fh-chip-queue-blocked')).toBe(true);

    const ok = await fetcherRunner.run('steamReviews');
    expect(ok).toBe(false);
    fetcherRunner.flushLinesNow();
    const logText = document.querySelector('[data-role="body"]')?.textContent
      || document.querySelector('.fh-log-body')?.textContent
      || '';
    expect(logText).toMatch(/Queue full/i);
    expect(logText).toMatch(/HLTB/i);
  });

  it('click on queue-blocked chip reaches run()', async () => {
    const { bindFetcherHealthEvents } = await import('../js/bind-events-fetcher.js');
    fetcherRunner.markChipStateForTest('steam', 'running', 'r1');
    renderDashboardFetcherHealth();
    bindFetcherHealthEvents();
    const runSpy = vi.spyOn(fetcherRunner, 'run').mockResolvedValue(false);
    document.querySelector('.fh-chip[data-fetcher-key="humble"]').click();
    expect(runSpy).toHaveBeenCalledWith('humble', expect.objectContaining({ refresh: false }));
  });
});

describe('cancel enrich lane', () => {
  beforeEach(async () => {
    vi.stubGlobal('fetch', vi.fn(async (url, opts = {}) => {
      const u = String(url);
      if (u.includes('/api/runs') && !u.includes('/cancel')) {
        return {
          ok: true,
          json: async () => ({
            active: null,
            queue: [],
            enrich_active: { id: 'enrich-1', key: 'hltb', status: 'running' },
            enrich_queue: [],
            history: [],
          }),
        };
      }
      if (u.includes('/api/runs/cancel')) {
        return { ok: true, json: async () => ({ cancelled: [{ id: 'enrich-1' }] }) };
      }
      if (u.includes('/api/fetchers') || u.includes('manifest.json')) {
        return { ok: true, json: async () => ({ fetchers: [] }) };
      }
      return { ok: true, json: async () => ({}) };
    }));
    fetcherRunner.invalidateApiProbe();
    fetcherRunner.setCancelInFlightForTest(false);
    await fetcherRunner.probeApi(true);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    fetcherRunner.applyServerSnapshotInFlight({});
  });

  it('posts cancel for fetcher and enrich lanes', async () => {
    await fetcherRunner.cancelInFlightRuns();
    const fetchMock = /** @type {import('vitest').Mock} */ (globalThis.fetch);
    await vi.waitFor(() => {
      const cancelUrls = fetchMock.mock.calls
        .map(([url]) => String(url))
        .filter(u => u.includes('/api/runs/cancel'));
      expect(cancelUrls.some(u => u.includes('lane=fetcher'))).toBe(true);
      expect(cancelUrls.some(u => u.includes('lane=enrich'))).toBe(true);
    });
  });
});

describe('syncLogHeightToCard', () => {
  let matchMediaDesktop = true;

  beforeEach(() => {
    matchMediaDesktop = true;
    document.body.innerHTML = `
      <div id="fetcherRow" class="fh-row is-expanded">
        <div id="dashboardFetcherHealth" class="dash-card dash-fetcher-health">
          <div class="fh-chips"></div>
        </div>
        <div id="fetcherRunLog" class="fh-log open">
          <div class="fh-log-head"></div>
          <div class="fh-log-body" data-role="body"></div>
        </div>
      </div>`;
    const card = document.getElementById('dashboardFetcherHealth');
    Object.defineProperty(card, 'offsetHeight', { configurable: true, value: 120 });
    vi.stubGlobal('matchMedia', (query) => ({
      matches: query.includes('1024px') ? matchMediaDesktop : false,
      media: query,
    }));
  });

  afterEach(() => {
    document.body.innerHTML = '';
    vi.unstubAllGlobals();
  });

  it('sets log max-height to match the health card on desktop', () => {
    const log = document.getElementById('fetcherRunLog');
    fetcherRunner.syncLogHeightToCard();
    expect(log.style.maxHeight).toBe('120px');
    expect(log.style.height).toBe('120px');
  });

  it('clears inline height when matchMedia is mobile', () => {
    matchMediaDesktop = false;
    const log = document.getElementById('fetcherRunLog');
    log.style.maxHeight = '200px';
    log.style.height = '200px';
    fetcherRunner.syncLogHeightToCard();
    expect(log.style.maxHeight).toBe('');
    expect(log.style.height).toBe('');
  });

  it('does not set height when fetcher row is collapsed', () => {
    const row = document.getElementById('fetcherRow');
    row.classList.remove('is-expanded');
    row.classList.add('is-collapsed');
    const log = document.getElementById('fetcherRunLog');
    fetcherRunner.syncLogHeightToCard();
    expect(log.style.maxHeight).toBe('');
    expect(log.style.height).toBe('');
  });
});

describe('fetcher bar collapse', () => {
  beforeEach(() => {
    state.prefs.fetcherCollapsed = true;
    document.body.innerHTML = `
      <div id="fetcherRow" class="fh-row">
        <div id="dashboardFetcherHealth">
          <div class="fh-bar" data-role="fetcher-bar">
            <span data-role="bar-status"></span>
            <span data-role="bar-tail"></span>
            <button type="button" data-role="bar-toggle"></button>
          </div>
        </div>
        <div id="fetcherRunLog" class="fh-log"></div>
      </div>`;
    fetcherRunner.applyFetcherRowLayout();
  });

  afterEach(() => {
    document.body.innerHTML = '';
    state.prefs.fetcherCollapsed = true;
  });

  it('defaults to collapsed when fetcherCollapsed pref is true', () => {
    const row = document.getElementById('fetcherRow');
    expect(row.classList.contains('is-collapsed')).toBe(true);
    expect(row.classList.contains('is-expanded')).toBe(false);
    expect(document.getElementById('fetcherRunLog').classList.contains('open')).toBe(false);
  });

  it('expandPanel manual clears fetcherCollapsed pref', () => {
    fetcherRunner.expandPanel({ manual: true });
    expect(state.prefs.fetcherCollapsed).toBe(false);
    expect(document.getElementById('fetcherRow').classList.contains('is-expanded')).toBe(true);
  });

  it('collapsePanel manual sets fetcherCollapsed pref', () => {
    fetcherRunner.expandPanel({ manual: true });
    fetcherRunner.collapsePanel({ manual: true });
    expect(state.prefs.fetcherCollapsed).toBe(true);
    expect(document.getElementById('fetcherRow').classList.contains('is-collapsed')).toBe(true);
  });

  it('appendLine updates bar tail while collapsed', () => {
    fetcherRunner.appendLineForTest('hello from fetcher');
    fetcherRunner.flushLinesNow();
    const tail = document.querySelector('[data-role="bar-tail"]');
    expect(tail?.textContent).toBe('hello from fetcher');
    expect(tail?.title).toBe('hello from fetcher');
  });

  it('force expand without manual keeps pref collapsed for revert', () => {
    fetcherRunner.expandPanel({ manual: false });
    expect(document.getElementById('fetcherRow').classList.contains('is-expanded')).toBe(true);
    expect(state.prefs.fetcherCollapsed).toBe(true);
    fetcherRunner.revertFetcherLayoutIfIdle();
    expect(document.getElementById('fetcherRow').classList.contains('is-collapsed')).toBe(true);
  });

  it('manual collapse mid-run suppresses auto-reopen from polling', () => {
    fetcherRunner.applyServerSnapshotInFlight({ active: { key: 'steam' } });
    fetcherRunner.expandPanel({ manual: false });
    expect(document.getElementById('fetcherRow').classList.contains('is-expanded')).toBe(true);

    fetcherRunner.collapsePanel({ manual: true });
    expect(document.getElementById('fetcherRow').classList.contains('is-collapsed')).toBe(true);

    fetcherRunner.expandPanel({ manual: false });
    expect(document.getElementById('fetcherRow').classList.contains('is-collapsed')).toBe(true);

    fetcherRunner.applyServerSnapshotInFlight({});
  });

  it('clears auto-expand suppression once the fetcher goes idle', () => {
    fetcherRunner.applyServerSnapshotInFlight({ active: { key: 'steam' } });
    fetcherRunner.collapsePanel({ manual: true });
    fetcherRunner.expandPanel({ manual: false });
    expect(document.getElementById('fetcherRow').classList.contains('is-collapsed')).toBe(true);

    fetcherRunner.applyServerSnapshotInFlight({});
    fetcherRunner.revertFetcherLayoutIfIdle();
    fetcherRunner.expandPanel({ manual: false });
    expect(document.getElementById('fetcherRow').classList.contains('is-expanded')).toBe(true);

    fetcherRunner.revertFetcherLayoutIfIdle();
  });

  it('bar toggle is the sole focusable control with aria-expanded', () => {
    const bar = document.querySelector('[data-role="fetcher-bar"]');
    const toggle = document.querySelector('[data-role="bar-toggle"]');
    expect(bar?.getAttribute('role')).toBeNull();
    expect(bar?.getAttribute('tabindex')).toBeNull();
    expect(toggle?.getAttribute('aria-expanded')).toBe('false');
  });

  it('bar toggle gains is-open class when expanded', () => {
    const toggle = document.querySelector('[data-role="bar-toggle"]');
    expect(toggle?.classList.contains('is-open')).toBe(false);
    fetcherRunner.expandPanel({ manual: true });
    fetcherRunner.updateFetcherBar();
    expect(toggle?.classList.contains('is-open')).toBe(true);
    fetcherRunner.collapsePanel({ manual: true });
    fetcherRunner.updateFetcherBar();
    expect(toggle?.classList.contains('is-open')).toBe(false);
  });

  it('toggleFetcherPanel from expanded collapses the row', () => {
    fetcherRunner.expandPanel({ manual: true });
    expect(document.getElementById('fetcherRow').classList.contains('is-expanded')).toBe(true);
    fetcherRunner.toggleFetcherPanel({ manual: true });
    expect(document.getElementById('fetcherRow').classList.contains('is-collapsed')).toBe(true);
    expect(state.prefs.fetcherCollapsed).toBe(true);
  });
});

describe('log tail follow', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <div id="fetcherRow" class="fh-row is-expanded">
        <div id="dashboardFetcherHealth"></div>
        <div id="fetcherRunLog" class="fh-log"></div>
      </div>`;
    fetcherRunner.reopenLogPanel();
  });

  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('flushLinesNow scrolls when followTail is true even if not near bottom', () => {
    const body = document.querySelector('[data-role="body"]');
    Object.defineProperty(body, 'scrollHeight', { configurable: true, value: 500 });
    Object.defineProperty(body, 'clientHeight', { configurable: true, value: 100 });
    body.scrollTop = 0;
    fetcherRunner.setFollowTailForTest(true);
    fetcherRunner.appendLineForTest('line one');
    fetcherRunner.flushLinesNow();
    expect(body.scrollTop).toBe(500);
  });

  it('flushLinesNow does not scroll when followTail is false', () => {
    const body = document.querySelector('[data-role="body"]');
    Object.defineProperty(body, 'scrollHeight', { configurable: true, value: 500 });
    Object.defineProperty(body, 'clientHeight', { configurable: true, value: 100 });
    body.scrollTop = 50;
    fetcherRunner.setFollowTailForTest(false);
    fetcherRunner.appendLineForTest('line one');
    fetcherRunner.flushLinesNow();
    expect(body.scrollTop).toBe(50);
  });

  it('re-enables followTail after scroll-up idle', () => {
    vi.useFakeTimers();
    const body = document.querySelector('[data-role="body"]');
    Object.defineProperty(body, 'scrollHeight', { configurable: true, value: 500 });
    Object.defineProperty(body, 'clientHeight', { configurable: true, value: 100 });
    body.scrollTop = 0;
    body.dispatchEvent(new Event('scroll'));
    fetcherRunner.appendLineForTest('before idle');
    fetcherRunner.flushLinesNow();
    expect(body.scrollTop).toBe(0);
    vi.advanceTimersByTime(12_000);
    fetcherRunner.appendLineForTest('after idle');
    fetcherRunner.flushLinesNow();
    expect(body.scrollTop).toBe(500);
    vi.useRealTimers();
  });
});

describe('failed chip routes to Connections', () => {
  const stubFetchers = (fetchers) => {
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      const u = String(url);
      if (u.includes('/api/runs')) {
        return { ok: true, json: async () => ({ active: null, queue: [], history: [] }) };
      }
      if (u.includes('/api/fetchers')) {
        return { ok: true, json: async () => ({ fetchers }) };
      }
      if (u.includes('manifest.json')) {
        return { ok: true, json: async () => ({ fetchers: [] }) };
      }
      return { ok: false };
    }));
  };

  beforeEach(() => {
    connMock.loaded = true;
    connMock.statuses = {};
    document.body.innerHTML =
      '<div id="fetcherRunLog"></div><div id="dashboardFetcherHealth"></div>';
  });

  afterEach(() => {
    fetcherRunner.clearRunFailedForTest('wishlistXbox');
    clearReconnectRequired('xbox_wishlist');
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
  });

  it('a freshly-failed auth chip routes clicks to Connections, not a re-run', async () => {
    stubFetchers([{
      key: 'wishlistXbox',
      label: 'WL Xbox',
      metaKey: 'wishlist_xbox',
      group: 'library',
      color: '#107c10',
      cmd: 'fetch_xbox_wishlist.py',
      available: true,
    }]);
    await fetcherRunner.probeApi(true);

    // Simulate the ~10s post-failure window: terminal 'failed' runState plus
    // the auth-failure bookkeeping (sticky failed + provider reconnect-required).
    connMock.statuses.xbox_wishlist = 'expired';
    markReconnectRequired('xbox_wishlist');
    fetcherRunner.markRunFailedForTest('wishlistXbox');
    fetcherRunner.markChipStateForTest('wishlistXbox', 'failed');

    renderDashboardFetcherHealth();

    const chip = document.querySelector('.fh-chip[data-fetcher-key="wishlistXbox"]');
    expect(chip).not.toBeNull();
    // Routes to Connections (data-fetcher-connect) instead of re-running.
    expect(chip.getAttribute('data-fetcher-connect')).toBe('xbox_wishlist');
    expect(chip.disabled).toBe(false);
    // Still visibly failed while the run-state flash lingers.
    expect(chip.classList.contains('fh-chip-failed')).toBe(true);
  });

  it('connected sticky failure chip does not route to Connections and opens the log', async () => {
    stubFetchers([{
      key: 'steam',
      label: 'Steam',
      metaKey: 'steam',
      group: 'library',
      color: '#1b2838',
      cmd: 'fetch_games.py',
      available: true,
    }]);
    await fetcherRunner.probeApi(true);
    connMock.statuses.steam = 'connected';
    fetcherRunner.markRunFailedForTest('steam');
    renderDashboardFetcherHealth();

    const chip = document.querySelector('.fh-chip[data-fetcher-key="steam"]');
    expect(chip).not.toBeNull();
    expect(chip.getAttribute('data-fetcher-connect')).toBeNull();
    expect(chip.getAttribute('title')).toMatch(/Click: Open the fetcher log/);

    const { bindFetcherHealthEvents } = await import('../js/bind-events-fetcher.js');
    bindFetcherHealthEvents();
    const openSpy = vi.spyOn(fetcherRunner, 'openFetcherLog');
    const runSpy = vi.spyOn(fetcherRunner, 'run').mockResolvedValue(false);
    chip.click();
    expect(openSpy).toHaveBeenCalledWith({ focusPanel: false });
    expect(runSpy).not.toHaveBeenCalled();
    expect(reconnectProvider).not.toHaveBeenCalled();
    expect(fetcherRunner.isRunFailedForTest('steam')).toBe(true);
    openSpy.mockRestore();
    runSpy.mockRestore();
    fetcherRunner.clearRunFailedForTest('steam');
  });
});

describe('global failure nav', () => {
  const stubFetchers = (fetchers) => {
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      const u = String(url);
      if (u.includes('/api/runs')) {
        return { ok: true, json: async () => ({ active: null, queue: [], history: [] }) };
      }
      if (u.includes('/api/fetchers')) {
        return { ok: true, json: async () => ({ fetchers }) };
      }
      if (u.includes('manifest.json')) {
        return { ok: true, json: async () => ({ fetchers: [] }) };
      }
      return { ok: false };
    }));
  };

  beforeEach(() => {
    connMock.loaded = true;
    connMock.statuses = {};
    reconnectProvider.mockClear();
    document.body.innerHTML = `
      <div id="fetcherPopoverBackdrop" hidden></div>
      <div id="fetcherPopover" role="dialog" hidden>
        <div class="fetcher-popover-scroll"><div id="dashboardFetcherHealth"></div></div>
      </div>
      <button type="button" id="fetcherGlobalStatus" class="fh-global-status fh-global-status-idle">
        <span id="fetcherGlobalStatusLive"></span>
        <span id="fetcherGlobalStatusText">Fetcher log</span>
        <span id="fetcherGlobalStatusTail"></span>
      </button>
      <div id="fetcherRunLog"></div>`;
  });

  afterEach(() => {
    fetcherRunner.resetPillAggregatesForTest();
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
  });

  it('primaryFailureNavigateTarget returns provider for auth-related sticky failure', () => {
    connMock.statuses.xbox_wishlist = 'expired';
    markReconnectRequired('xbox_wishlist');
    fetcherRunner.markRunFailedForTest('wishlistXbox');
    expect(primaryFailureNavigateTarget()).toEqual({
      fetcherKey: 'wishlistXbox',
      provider: 'xbox_wishlist',
    });
    clearReconnectRequired('xbox_wishlist');
  });

  it('primaryFailureNavigateTarget prefers the most recent sticky failure', () => {
    connMock.statuses.steam = 'expired';
    connMock.statuses.xbox_wishlist = 'expired';
    markReconnectRequired('steam');
    markReconnectRequired('xbox_wishlist');
    fetcherRunner.markRunFailedForTest('steam');
    const older = primaryFailureNavigateTarget();
    expect(older?.fetcherKey).toBe('steam');
    // Ensure a later timestamp wins even if steam was inserted first.
    lastRunFailedByKey.set('wishlistXbox', Date.now() + 5_000);
    expect(primaryFailureNavigateTarget()).toEqual({
      fetcherKey: 'wishlistXbox',
      provider: 'xbox_wishlist',
    });
    clearReconnectRequired('steam');
    clearReconnectRequired('xbox_wishlist');
  });

  it('showFetcherPopover preserves lastRunFailedByKey and chip connect routing', async () => {
    stubFetchers([{
      key: 'wishlistXbox',
      label: 'WL Xbox',
      metaKey: 'wishlist_xbox',
      group: 'library',
      color: '#107c10',
      cmd: 'fetch_xbox_wishlist.py',
      available: true,
    }]);
    await fetcherRunner.probeApi(true);
    connMock.statuses.xbox_wishlist = 'expired';
    markReconnectRequired('xbox_wishlist');
    fetcherRunner.markRunFailedForTest('wishlistXbox');
    fetcherRunner.markChipStateForTest('wishlistXbox', 'failed');
    renderDashboardFetcherHealth();

    fetcherRunner.showFetcherPopover({ focusPanel: false });

    expect(fetcherRunner.isRunFailedForTest('wishlistXbox')).toBe(true);
    const chip = document.querySelector('.fh-chip[data-fetcher-key="wishlistXbox"]');
    expect(chip?.getAttribute('data-fetcher-connect')).toBe('xbox_wishlist');
    expect(chip?.classList.contains('fh-chip-failed')).toBe(true);
    clearReconnectRequired('xbox_wishlist');
  });

  it('pill click routes auth failure to Connections', async () => {
    stubFetchers([{
      key: 'wishlistXbox',
      label: 'WL Xbox',
      metaKey: 'wishlist_xbox',
      group: 'library',
      color: '#107c10',
      cmd: 'fetch_xbox_wishlist.py',
      available: true,
    }]);
    await fetcherRunner.probeApi(true);
    connMock.statuses.xbox_wishlist = 'expired';
    markReconnectRequired('xbox_wishlist');
    fetcherRunner.markRunFailedForTest('wishlistXbox');
    fetcherRunner.refreshGlobalIndicator();

    handleGlobalStatusClick({ shiftKey: false });

    expect(reconnectProvider).toHaveBeenCalledWith('xbox_wishlist', { autoStart: false });
    expect(fetcherRunner.isRunFailedForTest('wishlistXbox')).toBe(false);
    clearReconnectRequired('xbox_wishlist');
  });

  it('pill click keeps sticky failed when already connected', () => {
    const openSpy = vi.spyOn(fetcherRunner, 'openFetcherLog');
    processAuthStatusTransitions([{ key: 'xbox_wishlist', status: 'connected' }]);
    connMock.statuses.xbox_wishlist = 'connected';
    fetcherRunner.markRunFailedForTest('wishlistXbox');
    fetcherRunner.refreshGlobalIndicator();
    const pill = document.getElementById('fetcherGlobalStatus');
    expect(pill?.classList.contains('fh-global-status-failed')).toBe(true);

    handleGlobalStatusClick({ shiftKey: false });

    expect(reconnectProvider).not.toHaveBeenCalled();
    expect(openSpy).toHaveBeenCalledWith({ focusPanel: false });
    expect(fetcherRunner.isRunFailedForTest('wishlistXbox')).toBe(true);
    fetcherRunner.refreshGlobalIndicator();
    expect(pill?.classList.contains('fh-global-status-failed')).toBe(true);
    openSpy.mockRestore();
  });

  it('shift+click pill opens log even when auth failure would route to Connections', async () => {
    const openSpy = vi.spyOn(fetcherRunner, 'openFetcherLog');
    stubFetchers([{
      key: 'wishlistXbox',
      label: 'WL Xbox',
      metaKey: 'wishlist_xbox',
      group: 'library',
      color: '#107c10',
      cmd: 'fetch_xbox_wishlist.py',
      available: true,
    }]);
    await fetcherRunner.probeApi(true);
    connMock.statuses.xbox_wishlist = 'expired';
    markReconnectRequired('xbox_wishlist');
    fetcherRunner.markRunFailedForTest('wishlistXbox');
    fetcherRunner.refreshGlobalIndicator();

    handleGlobalStatusClick({ shiftKey: true });

    expect(openSpy).toHaveBeenCalledWith({ focusPanel: false });
    expect(reconnectProvider).not.toHaveBeenCalled();
    expect(fetcherRunner.isRunFailedForTest('wishlistXbox')).toBe(true);
    openSpy.mockRestore();
    clearReconnectRequired('xbox_wishlist');
  });

  it('pill click opens log when failure has no Connections target', () => {
    const openSpy = vi.spyOn(fetcherRunner, 'openFetcherLog');
    fetcherRunner.markRunFailedForTest('hltb');
    fetcherRunner.refreshGlobalIndicator();
    const pill = document.getElementById('fetcherGlobalStatus');

    handleGlobalStatusClick({ shiftKey: false });

    expect(reconnectProvider).not.toHaveBeenCalled();
    expect(openSpy).toHaveBeenCalledWith({ focusPanel: false });
    expect(fetcherRunner.isRunFailedForTest('hltb')).toBe(true);
    fetcherRunner.refreshGlobalIndicator();
    expect(pill?.classList.contains('fh-global-status-failed')).toBe(true);
    openSpy.mockRestore();
  });

  it('auth pill click clears only that fetcher when another non-auth fail remains', async () => {
    stubFetchers([
      {
        key: 'steam',
        label: 'Steam',
        metaKey: 'steam',
        group: 'library',
        color: '#1b2838',
        cmd: 'fetch_games.py',
        available: true,
      },
      {
        key: 'hltb',
        label: 'HLTB',
        metaKey: 'hltb',
        group: 'enrich',
        color: '#000',
        cmd: 'enrich_hltb.py',
        available: true,
      },
    ]);
    await fetcherRunner.probeApi(true);
    connMock.statuses.steam = 'expired';
    markReconnectRequired('steam');
    fetcherRunner.markRunFailedForTest('steam');
    fetcherRunner.markRunFailedForTest('hltb');
    lastRunFailedByKey.set('hltb', Date.now() + 5_000);
    fetcherRunner.refreshGlobalIndicator();

    handleGlobalStatusClick({ shiftKey: false });

    expect(reconnectProvider).toHaveBeenCalledWith('steam', { autoStart: false });
    expect(fetcherRunner.isRunFailedForTest('steam')).toBe(false);
    expect(fetcherRunner.isRunFailedForTest('hltb')).toBe(true);
    fetcherRunner.refreshGlobalIndicator();
    const pill = document.getElementById('fetcherGlobalStatus');
    expect(pill?.classList.contains('fh-global-status-failed')).toBe(true);
    clearReconnectRequired('steam');
    fetcherRunner.clearRunFailedForTest('hltb');
  });
});

describe('fetcher header popover', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <div id="fetcherPopoverBackdrop" class="fetcher-popover-backdrop" hidden></div>
      <div id="fetcherPopover" class="fetcher-popover" role="dialog" hidden>
        <div class="fetcher-popover-head">
          <span class="fetcher-popover-title">Fetchers</span>
          <button type="button" class="fetcher-stat-layout-toggle" id="fetcherStatLayoutToggle">Layout</button>
          <button type="button" data-fetcher-popover-close aria-label="Close">&times;</button>
        </div>
        <div class="fetcher-popover-scroll">
          <div id="fetcherRow" class="fh-row fh-row--popover is-expanded">
            <div id="dashboardFetcherHealth"></div>
            <div id="fetcherRunLog" class="fh-log"></div>
          </div>
        </div>
      </div>
      <button type="button" id="fetcherGlobalStatus" aria-expanded="false" aria-controls="fetcherPopover"></button>`;
  });

  afterEach(() => {
    document.body.innerHTML = '';
    fetcherRunner.hideFetcherPopover?.();
  });

  it('showFetcherPopover toggles fetcher-popover--sheet on phone viewport', () => {
    const mqList = {
      matches: true,
      media: '(max-width: 639.98px), (max-height: 480px) and (hover: none)',
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
    };
    const mm = vi.spyOn(window, 'matchMedia').mockImplementation((query) => {
      if (String(query).includes('639.98')) return mqList;
      return {
        matches: false,
        media: String(query),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
      };
    });
    fetcherRunner.showFetcherPopover({ focusPanel: false });
    expect(document.getElementById('fetcherPopover').classList.contains('fetcher-popover--sheet')).toBe(true);
    fetcherRunner.hideFetcherPopover();
    expect(document.getElementById('fetcherPopover').classList.contains('fetcher-popover--sheet')).toBe(false);
    mm.mockRestore();
  });

  it('showFetcherPopover skips sheet class on desktop viewport', () => {
    const mm = vi.spyOn(window, 'matchMedia').mockImplementation((query) => ({
      matches: false,
      media: String(query),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
    }));
    fetcherRunner.showFetcherPopover({ focusPanel: false });
    expect(document.getElementById('fetcherPopover').classList.contains('fetcher-popover--sheet')).toBe(false);
    mm.mockRestore();
  });

  it('showFetcherPopover opens dialog without dashboard switch', () => {
    const ok = fetcherRunner.showFetcherPopover();
    expect(ok).toBe(true);
    expect(document.getElementById('fetcherPopover').hidden).toBe(false);
    expect(document.getElementById('fetcherPopoverBackdrop').hidden).toBe(false);
    expect(document.getElementById('fetcherGlobalStatus').getAttribute('aria-expanded')).toBe('true');
    expect(document.getElementById('fetcherRow').classList.contains('is-expanded')).toBe(true);
  });

  it('collapsePanel closes popover instead of collapsing row', () => {
    fetcherRunner.showFetcherPopover({ focusPanel: false });
    fetcherRunner.collapsePanel({ manual: true });
    expect(document.getElementById('fetcherPopover').hidden).toBe(true);
    expect(document.getElementById('fetcherGlobalStatus').getAttribute('aria-expanded')).toBe('false');
  });

  it('syncLogHeightToCard skips height sync when popover is mounted', () => {
    fetcherRunner.showFetcherPopover({ focusPanel: false });
    const log = document.getElementById('fetcherRunLog');
    log.classList.add('open');
    const card = document.getElementById('dashboardFetcherHealth');
    Object.defineProperty(card, 'offsetHeight', { configurable: true, value: 200 });
    log.style.maxHeight = '99px';
    log.style.height = '99px';
    fetcherRunner.syncLogHeightToCard();
    expect(log.style.maxHeight).toBe('');
    expect(log.style.height).toBe('');
  });

  it('toggleFetcherPopover opens then closes', () => {
    fetcherRunner.toggleFetcherPopover();
    expect(fetcherRunner.isFetcherPopoverOpen()).toBe(true);
    fetcherRunner.toggleFetcherPopover();
    expect(fetcherRunner.isFetcherPopoverOpen()).toBe(false);
  });

  it('showFetcherPopover expands log when it starts collapsed', () => {
    const log = document.getElementById('fetcherRunLog');
    log.classList.add('open', 'fh-log--collapsed');
    fetcherRunner.showFetcherPopover({ focusPanel: false });
    expect(log.classList.contains('fh-log--collapsed')).toBe(false);
  });

  it('openFetcherLog opens popover and expands log body', () => {
    const log = document.getElementById('fetcherRunLog');
    log.classList.add('open', 'fh-log--collapsed');
    fetcherRunner.openFetcherLog({ focusPanel: false });
    expect(document.getElementById('fetcherPopover').hidden).toBe(false);
    expect(log.classList.contains('fh-log--collapsed')).toBe(false);
  });

  it('openFetcherLog keeps popover open when already visible', () => {
    fetcherRunner.showFetcherPopover({ focusPanel: false });
    fetcherRunner.hideFetcherPopover();
    const log = document.getElementById('fetcherRunLog');
    log.classList.add('fh-log--collapsed');
    fetcherRunner.openFetcherLog({ focusPanel: false });
    expect(document.getElementById('fetcherPopover').hidden).toBe(false);
    expect(log.classList.contains('fh-log--collapsed')).toBe(false);
    fetcherRunner.openFetcherLog({ focusPanel: false });
    expect(document.getElementById('fetcherPopover').hidden).toBe(false);
    expect(log.classList.contains('fh-log--collapsed')).toBe(false);
  });

  it('ensurePanel does not open a closed popover while work is pending', () => {
    const pop = document.getElementById('fetcherPopover');
    const src = { key: 'steam', label: 'Steam' };
    expect(pop.hidden).toBe(true);

    fetcherRunner.applyServerSnapshotInFlight({ active: { key: 'steam', id: 'r1', status: 'running' } });
    fetcherRunner.ensurePanelForTest(src, 'running');
    expect(pop.hidden).toBe(true);
    expect(document.getElementById('fetcherRow').classList.contains('is-expanded')).toBe(true);

    fetcherRunner.showFetcherPopover({ focusPanel: false });
    expect(pop.hidden).toBe(false);

    fetcherRunner.applyServerSnapshotInFlight({});
    fetcherRunner.revertFetcherLayoutIfIdle();
  });

  it('console Collapse toggles only the log body, not the popover', () => {
    fetcherRunner.showFetcherPopover({ focusPanel: false });
    fetcherRunner.reopenLogPanel();
    const pop = document.getElementById('fetcherPopover');
    const log = document.getElementById('fetcherRunLog');
    const closeBtn = log.querySelector('[data-role="close"]');
    expect(pop.hidden).toBe(false);
    expect(log.classList.contains('fh-log--collapsed')).toBe(false);

    closeBtn.click();
    expect(log.classList.contains('fh-log--collapsed')).toBe(true);
    expect(closeBtn.getAttribute('aria-expanded')).toBe('false');
    expect(closeBtn.classList.contains('is-collapsed')).toBe(true);
    expect(pop.hidden).toBe(false);
    expect(document.getElementById('fetcherRow').classList.contains('is-expanded')).toBe(true);

    closeBtn.click();
    expect(log.classList.contains('fh-log--collapsed')).toBe(false);
    expect(closeBtn.getAttribute('aria-expanded')).toBe('true');
    expect(closeBtn.classList.contains('is-collapsed')).toBe(false);
  });
});

describe('header pill ticker', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    fetcherRunner.resetPillAggregatesForTest();
    document.body.innerHTML = `
      <button type="button" id="fetcherGlobalStatus" class="fh-global-status fh-global-status-idle">
        <span id="fetcherGlobalStatusLive" class="sr-only" aria-live="polite"></span>
        <span id="fetcherGlobalStatusText" class="fh-global-status-label">Fetcher log</span>
        <span id="fetcherGlobalStatusTail" class="fh-global-status-tail" aria-hidden="true"></span>
      </button>
      <div id="fetcherRow" class="fh-row is-expanded">
        <div id="dashboardFetcherHealth"></div>
        <div id="fetcherRunLog" class="fh-log"></div>
      </div>`;
    fetcherRunner.reopenLogPanel();
  });

  afterEach(() => {
    vi.runOnlyPendingTimers();
    vi.useRealTimers();
    document.body.innerHTML = '';
    fetcherRunner.markChipStateForTest('steam', null);
    fetcherRunner.resetPillAggregatesForTest();
  });

  it('streams the latest log line into the tail while active', () => {
    const pill = document.getElementById('fetcherGlobalStatus');
    const tail = document.getElementById('fetcherGlobalStatusTail');
    fetcherRunner.markChipStateForTest('steam', 'running');
    expect(pill.classList.contains('fh-global-status-idle')).toBe(false);

    fetcherRunner.appendLineForTest('Fetched 10 games');
    expect(tail.textContent).toBe('Fetched 10 games');
    expect(pill.classList.contains('is-streaming')).toBe(true);
  });

  it('replaces the tail text in place when a new line arrives', () => {
    fetcherRunner.markChipStateForTest('steam', 'running');
    fetcherRunner.appendLineForTest('First line');
    fetcherRunner.appendLineForTest('Second line');
    vi.advanceTimersByTime(200);
    expect(document.getElementById('fetcherGlobalStatusTail').textContent).toBe('Second line');
  });

  it('clears streaming state when the queue goes idle', () => {
    const pill = document.getElementById('fetcherGlobalStatus');
    const tail = document.getElementById('fetcherGlobalStatusTail');
    fetcherRunner.markChipStateForTest('steam', 'running');
    fetcherRunner.appendLineForTest('Working…');
    expect(pill.classList.contains('is-streaming')).toBe(true);

    fetcherRunner.markChipStateForTest('steam', null);
    expect(pill.classList.contains('is-streaming')).toBe(false);
    expect(tail.textContent).toBe('');
    expect(pill.classList.contains('fh-global-status-idle')).toBe(true);
  });

  it('uses the running (blue) state, not idle, while a fetcher runs', () => {
    const pill = document.getElementById('fetcherGlobalStatus');
    fetcherRunner.markChipStateForTest('steam', 'running');
    expect(pill.classList.contains('fh-global-status-running')).toBe(true);
    expect(pill.classList.contains('fh-global-status-idle')).toBe(false);
    expect(pill.classList.contains('fh-global-status-queued')).toBe(false);
  });

  it('uses the queued (amber) state when only queued, nothing running', () => {
    const pill = document.getElementById('fetcherGlobalStatus');
    fetcherRunner.markChipStateForTest('steam', 'queued');
    expect(pill.classList.contains('fh-global-status-queued')).toBe(true);
    expect(pill.classList.contains('fh-global-status-running')).toBe(false);
    expect(pill.classList.contains('fh-global-status-idle')).toBe(false);
  });

  it('shows the failed (red) state after a run fails', () => {
    const pill = document.getElementById('fetcherGlobalStatus');
    try {
      fetcherRunner.markRunFailedForTest('steam');
      fetcherRunner.markChipStateForTest('steam', null);
      expect(pill.classList.contains('fh-global-status-failed')).toBe(true);
      expect(pill.classList.contains('fh-global-status-idle')).toBe(false);
      expect(document.getElementById('fetcherGlobalStatusText').textContent).toMatch(/failed$/);
    } finally {
      fetcherRunner.clearRunFailedForTest('steam');
    }
  });

  it('shows failed (red) during the flash even before sticky alone would paint', () => {
    const pill = document.getElementById('fetcherGlobalStatus');
    fetcherRunner.resetPillAggregatesForTest();
    fetcherRunner.markChipStateForTest('steam', 'failed');
    expect(pill.classList.contains('fh-global-status-failed')).toBe(true);
    expect(pill.classList.contains('fh-global-status-idle')).toBe(false);
    fetcherRunner.markChipStateForTest('steam', null);
  });
});

describe('fetcher stat strip', () => {
  const stubFetchers = (fetchers) => {
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      const u = String(url);
      if (u.includes('/api/runs')) {
        return { ok: true, json: async () => ({ active: null, queue: [], history: [] }) };
      }
      if (u.includes('/api/fetchers')) {
        return { ok: true, json: async () => ({ fetchers }) };
      }
      if (u.includes('manifest.json')) {
        return { ok: true, json: async () => ({ fetchers: [] }) };
      }
      return { ok: false };
    }));
  };

  beforeEach(() => {
    connMock.loaded = true;
    connMock.statuses = {};
    clearReconnectRequired('gog');
    clearReconnectRequired('gog_galaxy');
    document.body.innerHTML = '<div id="dashboardFetcherHealth"></div><div id="fetcherRunLog"></div>';
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
    state.libraryMeta = {};
  });

  it('renders hero slash and per-group connected counts', async () => {
    const now = new Date().toISOString();
    state.libraryMeta = {
      steam: { fetched_at: now, game_count: 100 },
      nintendo: { fetched_at: now, game_count: 12 },
      epic: {},
      wishlistGog: { fetched_at: now },
      hltb: { fetched_at: now },
    };
    stubFetchers([
      { key: 'steam', label: 'Steam', metaKey: 'steam', group: 'library', color: '#1b2838', cmd: 'fetch_steam.py', available: true },
      { key: 'nintendo', label: 'Nintendo', metaKey: 'nintendo', group: 'library', color: '#e60012', cmd: 'fetch_nintendo.py', available: true },
      { key: 'epic', label: 'Epic', metaKey: 'epic', group: 'library', color: '#2f2d2e', cmd: 'fetch_epic.py', available: true },
      { key: 'wishlistGog', label: 'WL GOG', metaKey: 'wishlistGog', group: 'wishlist', color: '#6d28d9', cmd: 'fetch_gog_wishlist.py', available: true },
      { key: 'hltb', label: 'HLTB', metaKey: 'hltb', group: 'enrich', color: '#2d6a4f', cmd: 'fetch_hltb.py', available: true },
    ]);
    fetcherRunner.invalidateApiProbe();
    await fetcherRunner.probeApi(true);
    renderDashboardFetcherHealth();

    expect(document.querySelector('.fh-stat--hero .fh-stat-value')?.textContent).toBe('4/5');

    const byLabel = Object.fromEntries(
      [...document.querySelectorAll('.fh-stats .fh-stat:not(.fh-stat--hero)')].map(tile => [
        tile.querySelector('.fh-stat-label')?.textContent,
        tile.querySelector('.fh-stat-value')?.textContent,
      ]),
    );
    expect(byLabel.Libraries).toBe('2');
    expect(byLabel.Wishlists).toBe('1');
    expect(byLabel.Enrichment).toBe('1');
    expect(byLabel['Last sync']).toMatch(/ago$/);
  });
});

describe('stat layout toggle', () => {
  const STAT_LAYOUT_KEY = 'baklog-fetcher-stat-layout';

  const stubFetchers = (fetchers) => {
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      const u = String(url);
      if (u.includes('/api/runs')) {
        return { ok: true, json: async () => ({ active: null, queue: [], history: [] }) };
      }
      if (u.includes('/api/fetchers')) {
        return { ok: true, json: async () => ({ fetchers }) };
      }
      if (u.includes('manifest.json')) {
        return { ok: true, json: async () => ({ fetchers: [] }) };
      }
      return { ok: false };
    }));
  };

  beforeEach(() => {
    connMock.loaded = true;
    connMock.statuses = {};
    try { localStorage.removeItem(STAT_LAYOUT_KEY); } catch { /* ignore */ }
    document.body.innerHTML = '<div id="dashboardFetcherHealth"></div><div id="fetcherRunLog"></div>';
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    try { localStorage.removeItem(STAT_LAYOUT_KEY); } catch { /* ignore */ }
    document.body.innerHTML = '';
    state.libraryMeta = {};
  });

  it('defaults to compact and cycles to landscape with hero value intact', async () => {
    const now = new Date().toISOString();
    state.libraryMeta = {
      steam: { fetched_at: now, game_count: 100 },
      epic: {},
    };
    stubFetchers([
      { key: 'steam', label: 'Steam', metaKey: 'steam', group: 'library', color: '#1b2838', cmd: 'fetch_steam.py', available: true },
      { key: 'epic', label: 'Epic', metaKey: 'epic', group: 'library', color: '#2f2d2e', cmd: 'fetch_epic.py', available: true },
    ]);
    fetcherRunner.invalidateApiProbe();
    await fetcherRunner.probeApi(true);
    renderDashboardFetcherHealth();

    const slot = document.getElementById('dashboardFetcherHealth');
    expect(slot?.dataset.statLayout).toBe('compact');
    expect(document.querySelector('.fh-stats.fh-stats--compact')).toBeTruthy();
    expect(document.querySelector('.fh-stat--hero .fh-stat-value')?.textContent).toBe('1/2');

    fetcherRunner.cycleStatLayout();
    expect(slot?.dataset.statLayout).toBe('landscape');
    expect(document.querySelector('.fh-stats.fh-stats--rail')).toBeTruthy();
    expect(document.querySelector('.fh-stat--hero .fh-stat-value')?.textContent).toBe('1/2');
  });
});

describe('enrichment chip compact count', () => {
  const stubFetchers = (fetchers) => {
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      const u = String(url);
      if (u.includes('/api/runs')) {
        return { ok: true, json: async () => ({ active: null, queue: [], history: [] }) };
      }
      if (u.includes('/api/fetchers')) {
        return { ok: true, json: async () => ({ fetchers }) };
      }
      if (u.includes('manifest.json')) {
        return { ok: true, json: async () => ({ fetchers: [] }) };
      }
      return { ok: false };
    }));
  };

  beforeEach(() => {
    connMock.loaded = true;
    connMock.statuses = {};
    document.body.innerHTML = '<div id="dashboardFetcherHealth"></div><div id="fetcherRunLog"></div>';
    state.allGames = [
      { store: 'gog', id: '1', name: 'Has HLTB', hltb_main_hours: 12 },
      { store: 'gog', id: '2', name: 'Needs HLTB' },
    ];
    state.itchGames = [];
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
    state.libraryMeta = {};
    state.allGames = [];
    state.itchGames = [];
  });

  it('shows percent and optional pending new on the chip, not covered/total', async () => {
    const now = new Date().toISOString();
    state.libraryMeta = { hltb: { fetched_at: now } };
    stubFetchers([
      { key: 'hltb', label: 'HLTB', metaKey: 'hltb', group: 'enrich', color: '#2d6a4f', cmd: 'fetch_hltb.py', available: true },
    ]);
    fetcherRunner.invalidateApiProbe();
    await fetcherRunner.probeApi(true);
    renderDashboardFetcherHealth();

    const countEl = document.querySelector('.fh-chip[data-fetcher-key="hltb"] .fh-chip-count');
    expect(countEl).not.toBeNull();
    const text = countEl.textContent;
    expect(text).toMatch(/^\d+%( · \d+ new)?$/);
    expect(text).not.toContain('/');
    expect(text).toContain('new');
  });

  it('shows only percent when nothing is pending', async () => {
    state.allGames = [
      { store: 'gog', id: '1', name: 'Done', hltb_main_hours: 5 },
      { store: 'gog', id: '2', name: 'Also done', hltb_main_hours: 8 },
    ];
    state.libraryMeta = {
      hltb: {
        fetched_at: new Date().toISOString(),
        'gog:2': false,
      },
    };
    stubFetchers([
      { key: 'hltb', label: 'HLTB', metaKey: 'hltb', group: 'enrich', color: '#2d6a4f', cmd: 'fetch_hltb.py', available: true },
    ]);
    fetcherRunner.invalidateApiProbe();
    await fetcherRunner.probeApi(true);
    renderDashboardFetcherHealth();

    const text = document.querySelector('.fh-chip[data-fetcher-key="hltb"] .fh-chip-count')?.textContent;
    expect(text).toBe('100%');
    expect(text).not.toContain('new');
    expect(text).not.toContain('/');
  });

  it('drops " tags" from the Co-op chip label when new tags are pending', async () => {
    const now = new Date().toISOString();
    state.allGames = [
      { store: 'gog', id: '1', name: 'Tagged', coop_online: true },
      { store: 'gog', id: '2', name: 'Untagged' },
    ];
    state.libraryMeta = {
      steamTags: { fetched_at: now, rows_updated: 1 },
      steamReviews: { 'gog:1': 80, 'gog:2': 75 },
    };
    stubFetchers([
      { key: 'steamTags', label: 'Co-op tags', metaKey: 'steamTags', group: 'enrich', color: '#ea580c', cmd: 'enrich_steam_tags.py', available: true },
    ]);
    fetcherRunner.invalidateApiProbe();
    await fetcherRunner.probeApi(true);
    renderDashboardFetcherHealth();

    const countText = document.querySelector('.fh-chip[data-fetcher-key="steamTags"] .fh-chip-count')?.textContent;
    expect(countText).toContain('new');
    const labelText = document.querySelector('.fh-chip[data-fetcher-key="steamTags"] .fh-chip-label')?.textContent;
    expect(labelText).toBe('Co-op');
  });

  it('keeps the full Co-op tags label when nothing is pending', async () => {
    const now = new Date().toISOString();
    state.allGames = [
      { store: 'gog', id: '1', name: 'Tagged', coop_online: true },
    ];
    state.libraryMeta = {
      steamTags: { fetched_at: now, rows_updated: 1 },
      steamReviews: { 'gog:1': 80 },
    };
    stubFetchers([
      { key: 'steamTags', label: 'Co-op tags', metaKey: 'steamTags', group: 'enrich', color: '#ea580c', cmd: 'enrich_steam_tags.py', available: true },
    ]);
    fetcherRunner.invalidateApiProbe();
    await fetcherRunner.probeApi(true);
    renderDashboardFetcherHealth();

    const countText = document.querySelector('.fh-chip[data-fetcher-key="steamTags"] .fh-chip-count')?.textContent;
    expect(countText).not.toContain('new');
    const labelText = document.querySelector('.fh-chip[data-fetcher-key="steamTags"] .fh-chip-label')?.textContent;
    expect(labelText).toBe('Co-op tags');
  });
});

describe('filterFetcherHealthRows', () => {
  const row = (key, status) => ({
    src: { key, label: key, group: 'library', metaKey: key, color: '#000', cmd: 'x.py' },
    status,
  });

  beforeEach(() => {
    connMock.loaded = true;
    connMock.statuses = { gog: 'connected', steam: 'disconnected' };
  });

  it('returns all rows when neither filter is checked', () => {
    const rows = [row('gog', 'fresh'), row('steam', 'stale')];
    expect(filterFetcherHealthRows(rows, { showConnected: false, showStaleMissing: false }))
      .toEqual(rows);
  });

  it('connected only includes auth-healthy rows', () => {
    const rows = [row('gog', 'fresh'), row('steam', 'fresh')];
    const out = filterFetcherHealthRows(rows, { showConnected: true, showStaleMissing: false });
    expect(out.map(r => r.src.key)).toEqual(['gog']);
  });

  it('stale/missing only includes stale or missing regardless of auth', () => {
    const rows = [row('gog', 'fresh'), row('steam', 'stale'), row('gog', 'missing')];
    const out = filterFetcherHealthRows(rows, { showConnected: false, showStaleMissing: true });
    expect(out.map(r => r.src.key)).toEqual(['steam', 'gog']);
  });

  it('both checked uses union of connected and stale/missing', () => {
    const rows = [
      row('gog', 'fresh'),
      row('steam', 'fresh'),
      row('steam', 'stale'),
    ];
    const out = filterFetcherHealthRows(rows, { showConnected: true, showStaleMissing: true });
    expect(out.map(r => r.src.key).sort()).toEqual(['gog', 'steam']);
  });

  it('connected filter keeps missing-data rows when auth is healthy', () => {
    const rows = [row('gog', 'missing')];
    expect(isFetcherAuthHealthy('gog')).toBe(true);
    const out = filterFetcherHealthRows(rows, { showConnected: true, showStaleMissing: false });
    expect(out).toHaveLength(1);
  });
});

describe('renderDashboardFetcherHealth filter toggles', () => {
  const stubFetchers = (fetchers) => {
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      const u = String(url);
      if (u.includes('/api/runs')) {
        return { ok: true, json: async () => ({ active: null, queue: [], history: [] }) };
      }
      if (u.includes('/api/fetchers')) {
        return { ok: true, json: async () => ({ fetchers }) };
      }
      if (u.includes('manifest.json')) {
        return { ok: true, json: async () => ({ fetchers: [] }) };
      }
      return { ok: false };
    }));
  };

  beforeEach(() => {
    document.body.innerHTML = '<div id="dashboardFetcherHealth"></div>';
    state.prefs.fetcherHealthShowConnected = true;
    state.prefs.fetcherHealthShowStaleMissing = true;
    delete state.prefs.fetcherHealthStaleOnly;
    connMock.loaded = true;
    connMock.statuses = {};
    stubFetchers([
      { key: 'gog', label: 'GOG', metaKey: 'gog', group: 'library', color: '#000', cmd: 'fetch_gog.py', available: true },
    ]);
    fetcherRunner.invalidateApiProbe();
  });

  it('renders both filter checkbox ids', async () => {
    await fetcherRunner.probeApi(true);
    renderDashboardFetcherHealth();
    expect(document.getElementById('fetcherHealthShowConnected')).toBeTruthy();
    expect(document.getElementById('fetcherHealthShowStaleMissing')).toBeTruthy();
    expect(document.getElementById('fetcherHealthStaleOnly')).toBeNull();
  });
});

describe('coverableRows', () => {
  beforeEach(() => {
    state.allGames = [
      { store: 'steam', id: 1, name: 'Steam Game' },
      { store: 'gog', id: 'g1', name: 'GOG Game' },
    ];
    state.wishlistGames = [
      { store: 'wishlist', id: 'xbox-9NQPJ4M6SMDF', name: 'Armatus', header_image: null },
    ];
    state.itchGames = [
      { store: 'itch', id: '1', name: 'Itch Game', classification: 'game' },
      { store: 'itch', id: '2', name: 'Map Tool', classification: 'tool' },
    ];
  });

  it('includes non-Steam library, wishlist, and itch games but not itch tools', () => {
    const keys = coverableRows().map((g) => `${g.store}:${g.id}`);
    expect(keys).not.toContain('steam:1');
    expect(keys).toContain('gog:g1');
    expect(keys).toContain('wishlist:xbox-9NQPJ4M6SMDF');
    expect(keys).toContain('itch:1');
    expect(keys).not.toContain('itch:2');
  });
});

describe('tryPatchFetcherHealthDashboard', () => {
  it('returns false when dashboard shell is missing', () => {
    document.body.innerHTML = '<div id="dashboardFetcherHealth"></div>';
    expect(tryPatchFetcherHealthDashboard(document.getElementById('dashboardFetcherHealth'), {
      layout: 'landscape',
      showReadonly: false,
      legendTipsOpen: false,
      chipPatches: [],
      staleCount: 0,
      missingCount: 0,
      healthSummary: 'All fresh',
      statTotals: { lib: { connected: 0, total: 0 }, wish: { connected: 0, total: 0 }, enrich: { connected: 0, total: 0 }, lastSyncValue: 'never', connected: 0, total: 0, pct: 0 },
    })).toBe(false);
  });

  it('patches existing chips without replacing the slot root', () => {
    document.body.innerHTML = `
      <div id="dashboardFetcherHealth" data-stat-layout="landscape">
        <div class="fh-bar"></div>
        <div class="fh-chips">
          <button type="button" class="fh-chip fh-chip-ok" data-fetcher-key="steam" data-status="fresh">
            <span class="fh-chip-label">Steam</span>
            <span class="fh-chip-count">10</span>
            <span class="fh-chip-age">1h</span>
          </button>
        </div>
        <span class="fh-count fh-count--fresh" title="">0 missing</span>
        <div class="fh-stat fh-stat--hero"><span class="fh-stat-value">1/1</span></div>
        <div class="fh-stat"><span class="fh-stat-value">never</span></div>
        <div class="fh-stat"><span class="fh-stat-value">1</span></div>
        <div class="fh-stat"><span class="fh-stat-value">0</span></div>
        <div class="fh-stat"><span class="fh-stat-value">0</span></div>
        <span class="fh-stat-bar-fill" style="--pct:100%"></span>
        <div id="fhLegendTips" class="fh-legend-tips"></div>
      </div>`;
    const slot = document.getElementById('dashboardFetcherHealth');
    const chip = slot.querySelector('[data-fetcher-key="steam"]');
    const ok = tryPatchFetcherHealthDashboard(slot, {
      layout: 'landscape',
      showReadonly: false,
      legendTipsOpen: false,
      chipPatches: [{
        key: 'steam',
        displayStatus: 'stale',
        status: 'stale',
        title: 'Steam stale',
        disabled: false,
        connectProvider: '',
        chipLabel: 'Steam',
        countStr: '10',
        ageText: '2d',
        chipAriaLabel: 'Steam, 10, 2d',
        showWarn: false,
        modifiers: {
          'fh-chip-needs-config': false,
          'fh-chip-readonly': false,
          'fh-chip-auth-cooldown': false,
          'fh-chip-reconnect-required': false,
          'fh-chip-disconnected': false,
          'fh-chip-unavailable': false,
          'fh-chip-queue-blocked': false,
        },
      }],
      staleCount: 0,
      missingCount: 0,
      healthSummary: 'All fresh',
      statTotals: {
        lib: { connected: 1, total: 1 },
        wish: { connected: 0, total: 0 },
        enrich: { connected: 0, total: 0 },
        lastSyncValue: '2d ago',
        connected: 1,
        total: 1,
        pct: 100,
      },
    });
    expect(ok).toBe(true);
    expect(chip).toBe(slot.querySelector('[data-fetcher-key="steam"]'));
    expect(chip.classList.contains('fh-chip-stale')).toBe(true);
    expect(chip.querySelector('.fh-chip-age').textContent).toBe('2d');
  });
});


describe('selected fetcher dismissal and failed chip retry', () => {
  const keys = ['gog', 'wishlistGog', 'hltb', 'steam'];
  let savedLibrary;

  const chip = (key) => document.querySelector(`.fh-chip[data-fetcher-key="${key}"]`);
  const click = (key, shiftKey = false) => {
    chip(key).dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, shiftKey }));
  };
  const fail = (key, message = 'network error') => {
    fetcherRunner.markRunFailedForTest(key, message);
    fetcherRunner.clearFailedChipFlash([key]);
  };
  const cleanup = () => {
    for (const key of keys) {
      fetcherRunner.clearRunFailedForTest(key);
      clearAuthCooldown(key);
    }
    for (const p of ['gog', 'gog_galaxy', 'steam']) clearReconnectRequired(p);
  };

  beforeEach(async () => {
    cleanup();
    connMock.loaded = true;
    connMock.statuses = { gog: 'connected', gog_galaxy: 'disconnected', steam: 'connected' };
    isProviderConnected.mockReturnValue(false);
    reconnectProvider.mockClear();
    savedLibrary = {
      libraryMeta: state.libraryMeta,
      allGames: state.allGames,
      steamGames: state.steamGames,
    };
    const fetchers = keys.map(key => ({
      key,
      label: key,
      metaKey: key,
      group: key === 'hltb' ? 'enrich' : 'library',
      color: '#000000',
      cmd: `fetch_${key}.py`,
      available: true,
      supports_refresh: true,
    }));
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      const u = String(url);
      if (u.includes('/api/runs')) {
        return { ok: true, json: async () => ({ active: null, queue: [], history: [] }) };
      }
      if (u.includes('/api/fetchers')) {
        return { ok: true, json: async () => ({ fetchers }) };
      }
      if (u.includes('manifest.json')) {
        return { ok: true, json: async () => ({ fetchers: [] }) };
      }
      return { ok: false };
    }));
    document.body.innerHTML = `
      <div id="dashboardFetcherHealth"></div>
      <button type="button" id="fetcherGlobalStatus" class="fh-global-status fh-global-status-idle"></button>
      <div id="fetcherRunLog"></div>`;
    await fetcherRunner.probeApi(true);
    bindFetcherHealthEvents();
  });

  afterEach(() => {
    cleanup();
    Object.assign(state, savedLibrary);
    document.getElementById('hltbEstimateModal')?.remove();
    vi.restoreAllMocks();
    isProviderConnected.mockReturnValue(false);
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
  });

  it.each([
    ['pill', 'connected'],
    ['pill', 'expired'],
    ['pill', 'disconnected'],
    ['chip', 'connected'],
    ['chip', 'expired'],
    ['chip', 'disconnected'],
  ])('%s auth jump with GOG %s dismisses only the selected fetcher', (surface, status) => {
    fail('wishlistGog', 'network error');
    fetcherRunner.markRunFailedForTest('gog', 'auth failed');
    lastRunFailedByKey.set('gog', Date.now() + 5_000);
    connMock.statuses.gog = status;
    if (status !== 'disconnected') markReconnectRequired('gog');
    noteAuthCooldownStrike('gog');
    renderDashboardFetcherHealth();
    fetcherRunner.refreshGlobalIndicator();

    if (surface === 'pill') handleGlobalStatusClick({ shiftKey: false });
    else click('gog');

    expect(reconnectProvider).toHaveBeenCalledWith('gog', { autoStart: false });
    expect(lastRunFailedByKey.has('gog')).toBe(false);
    expect(lastRunErrorByKey.has('gog')).toBe(false);
    expect(fetcherRunner.stateFor('gog')).toBe(null);
    expect(authCooldownRemainingMs('gog')).toBe(0);
    expect(chip('gog').classList.contains('fh-chip-failed')).toBe(false);

    expect(lastRunFailedByKey.has('wishlistGog')).toBe(true);
    expect(lastRunErrorByKey.get('wishlistGog')?.message).toBe('network error');
    if (status === 'disconnected') {
      expect(chip('wishlistGog').classList.contains('fh-chip-failed')).toBe(true);
    } else {
      // Reconnect styling takes precedence while the shared provider needs auth.
      expect(chip('wishlistGog').classList.contains('fh-chip-reconnect')).toBe(true);
    }
    expect(document.getElementById('fetcherGlobalStatus').classList.contains('fh-global-status-failed')).toBe(true);
  });

  it.each(['pill', 'chip'])('%s auth jump preserves sibling cooldown and failed flash', (surface) => {
    connMock.statuses.gog = 'connected';
    fetcherRunner.markRunFailedForTest('wishlistGog');
    fetcherRunner.markRunFailedForTest('gog');
    lastRunFailedByKey.set('gog', Date.now() + 5_000);
    noteAuthCooldownStrike('gog');
    noteAuthCooldownStrike('wishlistGog');
    renderDashboardFetcherHealth();
    fetcherRunner.refreshGlobalIndicator();

    if (surface === 'pill') handleGlobalStatusClick({ shiftKey: false });
    else click('gog');

    expect(lastRunFailedByKey.has('gog')).toBe(false);
    expect(authCooldownRemainingMs('gog')).toBe(0);
    expect(lastRunFailedByKey.has('wishlistGog')).toBe(true);
    expect(authCooldownRemainingMs('wishlistGog')).toBeGreaterThan(0);
    expect(fetcherRunner.stateFor('wishlistGog')).toBe('failed');
  });

  it('dismissing a selected fetcher takes precedence over its provider', () => {
    fail('gog');
    fail('wishlistGog');
    dismissStickyFailedState({ fetcherKey: 'gog', provider: 'gog' });
    expect(lastRunFailedByKey.has('gog')).toBe(false);
    expect(lastRunFailedByKey.has('wishlistGog')).toBe(true);
  });

  it('keeps Retry failed for a non-auth sibling after the red pill auth jump', () => {
    fail('gog', 'auth failed');
    fail('wishlistGog', 'network error');
    lastRunFailedByKey.set('gog', Date.now() + 5_000);
    markReconnectRequired('gog');
    renderDashboardFetcherHealth();
    fetcherRunner.refreshGlobalIndicator();

    handleGlobalStatusClick({ shiftKey: false });
    // Once the provider is usable again, the preserved sibling can be retried.
    clearReconnectRequired('gog');
    renderDashboardFetcherHealth();
    const retry = document.querySelector('.fh-run-failed');
    expect(retry?.textContent).toBe('Retry failed (1)');
    expect(retry?.disabled).toBe(false);
  });

  it.each(['steam', 'hltb'])('Shift+click force-refreshes only the failed %s chip', (key) => {
    state.libraryMeta = {};
    fail(key);
    fail('wishlistGog');
    renderDashboardFetcherHealth();
    const openSpy = vi.spyOn(fetcherRunner, 'openFetcherLog');
    const runSpy = vi.spyOn(fetcherRunner, 'run').mockResolvedValue(true);

    expect(chip(key).getAttribute('title')).toMatch(/Click: Open the fetcher log/);
    expect(chip(key).getAttribute('title')).toMatch(/Shift\+click: (?!not supported)/);
    click(key);
    expect(openSpy).toHaveBeenCalledTimes(1);
    expect(runSpy).not.toHaveBeenCalled();
    expect(lastRunFailedByKey.has(key)).toBe(true);

    openSpy.mockClear();
    click(key, true);
    expect(runSpy).toHaveBeenCalledTimes(1);
    expect(runSpy).toHaveBeenCalledWith(key, { refresh: true });
    expect(openSpy).not.toHaveBeenCalled();
    expect(lastRunFailedByKey.has('wishlistGog')).toBe(true);
  });

  it('Shift+click on a failed HLTB chip keeps the large-run confirmation', async () => {
    state.allGames = Array.from({ length: 60 }, (_, i) => ({ id: String(i + 1), store: 'steam' }));
    state.steamGames = state.allGames;
    state.libraryMeta = {
      hltb: Object.fromEntries(state.allGames.map(g => [`steam:${g.id}`, false])),
    };
    const { pendingForEnrich } = await import('../js/fetcher/source-meta.js');
    expect(pendingForEnrich('hltb').noMatch).toBeGreaterThanOrEqual(50);
    fail('hltb');
    renderDashboardFetcherHealth();
    const runSpy = vi.spyOn(fetcherRunner, 'run').mockResolvedValue(true);

    click('hltb', true);
    const modal = document.getElementById('hltbEstimateModal');
    expect(modal).not.toBeNull();
    expect(runSpy).not.toHaveBeenCalled();
    modal.querySelector('.hltb-estimate-cancel').click();
    await Promise.resolve();
    expect(runSpy).not.toHaveBeenCalled();
    expect(lastRunFailedByKey.has('hltb')).toBe(true);

    click('hltb', true);
    document.querySelector('#hltbEstimateModal .hltb-estimate-run').click();
    await Promise.resolve();
    expect(runSpy).toHaveBeenCalledWith('hltb', { refresh: true });
  });

  it('Shift+click keeps auth chips on Connections and disabled chips inactive', () => {
    fail('gog');
    markReconnectRequired('gog');
    fail('steam');
    renderDashboardFetcherHealth();
    const runSpy = vi.spyOn(fetcherRunner, 'run').mockResolvedValue(true);
    const openSpy = vi.spyOn(fetcherRunner, 'openFetcherLog');

    click('gog', true);
    expect(reconnectProvider).toHaveBeenCalledWith('gog', { autoStart: false });
    chip('steam').disabled = true;
    click('steam', true);
    expect(runSpy).not.toHaveBeenCalled();
    expect(openSpy).not.toHaveBeenCalled();
  });

  it('Shift+click on the red pill opens the log without dismissing failures', () => {
    fail('gog');
    fail('wishlistGog');
    markReconnectRequired('gog');
    fetcherRunner.refreshGlobalIndicator();
    const runSpy = vi.spyOn(fetcherRunner, 'run').mockResolvedValue(true);
    const openSpy = vi.spyOn(fetcherRunner, 'openFetcherLog');

    document.getElementById('fetcherGlobalStatus').dispatchEvent(
      new MouseEvent('click', { bubbles: true, cancelable: true, shiftKey: true }),
    );
    expect(openSpy).toHaveBeenCalledWith({ focusPanel: false });
    expect(runSpy).not.toHaveBeenCalled();
    expect(reconnectProvider).not.toHaveBeenCalled();
    expect(lastRunFailedByKey.has('gog')).toBe(true);
    expect(lastRunFailedByKey.has('wishlistGog')).toBe(true);
  });
});
