import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { hydrateIndexDocument } from './a11y/hydrate-index.js';

let state, storage, store, core, server, puts, runs, putHandler;

const steam = { store: 'steam', id: '10', appid: 10, name: 'Shared Adventure', stale: true };
const gog = { store: 'gog', id: '20', name: 'Shared Adventure' };
const other = { store: 'gog', id: '30', name: 'Other Adventure', stale: true };

async function load() {
  vi.resetModules();
  ({ state } = await import('../js/state.js'));
  storage = await import('../js/personal-storage.js');
  ({ personalStore: store } = await import('../js/personal-store.js'));
  core = await import('../js/game-core.js');
  state.allGames = [{ ...steam }, { ...gog }, { ...other }];
  state.wishlistGames = [];
  state.itchGames = [];
  state.selectedKeys = new Set();
  state.crossStoreHiddenKeys = new Set();
  state.sessionPrefs.crossStoreDedup = true;
  core.rebuildGameKeyIndex();
  state.personal = storage.loadPersonal();
}

beforeEach(async () => {
  localStorage.clear();
  sessionStorage.clear();
  vi.useFakeTimers();
  hydrateIndexDocument();
  vi.stubGlobal('confirm', vi.fn(() => true));
  vi.stubGlobal('EventSource', class {
    addEventListener() {}
    close() {}
  });
  server = {
    personal: { 'gog:20': { status: 'playing' } },
    prefs: {}, manual: [], libraryFirstSeen: {},
  };
  puts = [];
  runs = [];
  putHandler = null;
  const fetchMock = vi.fn(async (url, init) => {
    const u = String(url);
    const method = (init?.method || 'GET').toUpperCase();
    if (u === '/api/personal' && method === 'GET') {
      return { ok: true, json: async () => structuredClone(server) };
    }
    if (u === '/api/personal' && method === 'PUT') {
      const body = JSON.parse(init.body);
      puts.push(body);
      if (putHandler) {
        const result = await putHandler(body, init);
        if (result) return result;
      }
      server = body;
      return { ok: true, json: async () => structuredClone(body) };
    }
    if (u.includes('/api/fetchers')) {
      return {
        ok: true,
        json: async () => ({
          fetchers: [{ key: 'steamCovers', label: 'Covers', metaKey: 'steamCovers', group: 'enrich', available: true, cmd: 'x.py' }],
        }),
      };
    }
    if (u.includes('/api/runs') && method === 'GET') {
      return { ok: true, status: 200, json: async () => ({ active: null, queue: [], history: [] }) };
    }
    if (u.includes('/api/run/steamCovers') && method === 'POST') {
      runs.push(u);
      return { ok: true, status: 202, json: async () => ({ run_id: 'r1' }) };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  });
  vi.stubGlobal('fetch', fetchMock);
  global.fetch = fetchMock;
  await load();
});

afterEach(() => {
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function boot(local) {
  if (local !== undefined) {
    state.personal = structuredClone(local);
    localStorage.setItem(storage.personalStorageKey(), JSON.stringify(local));
  }
  return store.init();
}

async function reload() {
  await load();
  return store.init();
}

const failed = () => ({ ok: false, status: 500, text: async () => 'failed' });

async function runner() {
  const { fetcherRunner, loadFetcherSources } = await import('../js/fetcher-health.js');
  await fetcherRunner.probeApi(true);
  await loadFetcherSources(true);
  return fetcherRunner;
}

describe('personal save timeout', () => {
  it.each(['request', 'body'])('aborts a hung %s and allows a later retry', async (phase) => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    await boot(server.personal);
    let signal;
    putHandler = (_body, init) => {
      signal = init.signal;
      if (phase === 'request') return new Promise(() => {});
      return { ok: true, json: () => new Promise(() => {}) };
    };
    storage.setPersonal(other, 'notes', 'unsaved');
    const r = await runner();
    const running = r.run('steamCovers', { auto: true });
    await vi.advanceTimersByTimeAsync(30_000);
    expect(await running).toBe(false);
    expect(signal.aborted).toBe(true);
    expect(runs).toHaveLength(0);

    putHandler = null;
    expect(await r.run('steamCovers', { auto: true })).toBe(true);
    expect(runs).toHaveLength(1);
    expect(server.personal['gog:30'].notes).toBe('unsaved');
  });
});

describe('cancellation during refresh submission', () => {
  it('does not submit after a cancellation that finished during the save', async () => {
    await boot(server.personal);
    let release;
    putHandler = () => new Promise((resolve) => { release = resolve; });
    storage.setPersonal(other, 'notes', 'pending');
    const r = await runner();
    const running = r.run('steamCovers', { auto: true });
    await vi.advanceTimersByTimeAsync(10);
    expect(release).toBeTypeOf('function');
    await r.cancelInFlightRuns();
    putHandler = null;
    release();
    expect(await running).toBe(false);
    expect(runs).toHaveLength(0);

    expect(await r.run('steamCovers', { auto: true })).toBe(true);
    expect(runs).toHaveLength(1);
  });
});

describe('visibility metadata deleted on the server', () => {
  it.each([
    '__nintendo_dropped_ids_v1',
    '__hidden_title_norms_v1',
    '__hidden_title_norms_wishlist_v1',
  ])('honors deletion of %s when the local copy is unchanged', async (key) => {
    server.personal[key] = ['one'];
    await boot(server.personal);
    delete server.personal[key];
    puts = [];
    await reload();
    await vi.advanceTimersByTimeAsync(1000);
    expect(state.personal).not.toHaveProperty(key);
    expect(server.personal).not.toHaveProperty(key);
  });

  it('keeps unsaved local additions while honoring other server changes', async () => {
    const key = '__nintendo_dropped_ids_v1';
    server.personal[key] = ['one'];
    await boot(server.personal);
    state.personal[key] = ['one', 'two'];
    localStorage.setItem(storage.personalStorageKey(), JSON.stringify(state.personal));
    delete server.personal[key];
    await reload();
    await vi.advanceTimersByTimeAsync(1000);
    expect(state.personal[key]).toEqual(['two']);
    expect(server.personal[key]).toEqual(['two']);
  });
});

describe('ownership and bulk visibility', () => {
  it('collects Steam app IDs from cross-store hidden copies', async () => {
    await boot(server.personal);
    storage.markGameClearedMissing(state.allGames[0], { silent: true });
    core.recomputeCrossStoreHidden();
    expect(state.crossStoreHiddenKeys.has(core.gameKey(state.allGames[0]))).toBe(true);
    const deals = await import('../js/deals.js');
    deals.buildOwnedNormNames();
    expect(state.ownedSteamAppids.has('10')).toBe(true);
    expect(state.crossStoreHiddenKeys.has(core.gameKey(state.allGames[0]))).toBe(true);
  });

  it('notifies once for bulk Clear and Restore all, and immediately for one row', async () => {
    await boot(server.personal);
    const bulk = await import('../js/table-ui.js');
    const panel = await import('../js/hidden-panel.js');
    const changes = [];
    const watch = () => storage.configureVisibilityChangeHandler(() => {
      changes.push(Object.values(state.personal).filter((v) => v && v.hidden === true).length);
    });
    watch();

    bulk.clearMissingFromSync();
    // Every notification happens after all selected rows have changed.
    expect(changes.length).toBeGreaterThan(0);
    expect(changes.length).toBeLessThanOrEqual(2);
    expect(changes.every((n) => n === 2)).toBe(true);

    changes.length = 0;
    panel.bindHiddenPanelUI();
    panel.openHiddenPanel();
    watch();
    document.querySelector('#hiddenPanelRestoreAll').click();
    expect(changes).toEqual([0]);

    changes.length = 0;
    watch();
    storage.markGameClearedMissing(state.allGames[2], { silent: true });
    expect(changes).toEqual([1]);
    bulk.hideUndoToast();
  });

  it('restores notifications if a bulk action throws', () => {
    const handler = vi.fn();
    storage.configureVisibilityChangeHandler(handler);
    expect(() => storage.batchVisibilityChanges(() => {
      storage.markGameClearedMissing(state.allGames[2], { silent: true });
      throw new Error('stop');
    })).toThrow('stop');
    expect(handler).toHaveBeenCalledTimes(1);
    storage.markGameClearedMissing(state.allGames[0], { silent: true });
    expect(handler).toHaveBeenCalledTimes(2);
  });
});

describe('refresh before personal data is uploaded', () => {
  it('blocks refresh while browser-only data awaits upload and resumes after upload', async () => {
    server = { personal: {}, prefs: {}, manual: [], libraryFirstSeen: {} };
    const info = await boot({ 'gog:30': { notes: 'browser only' } });
    expect(info.pendingMigration).toBeTruthy();
    const r = await runner();
    expect(await r.run('steamCovers', { auto: true })).toBe(false);
    expect(runs).toHaveLength(0);
    expect(puts).toHaveLength(0);

    expect(await store.uploadLocalToServer()).toBe(true);
    expect(await r.run('steamCovers', { auto: true })).toBe(true);
    expect(server.personal['gog:30'].notes).toBe('browser only');
  });

  it('retries a failed migration upload before refreshing', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    server = { personal: {}, prefs: {}, manual: [], libraryFirstSeen: {} };
    await boot({ 'gog:30': { notes: 'browser only' } });
    putHandler = failed;
    expect(await store.uploadLocalToServer()).toBe(false);
    expect(await store.flushBeforeFetch()).toBe(false);
    putHandler = null;
    expect(await store.flushBeforeFetch()).toBe(true);
    expect(server.personal['gog:30'].notes).toBe('browser only');
  });

  it('allows refresh after dismissing migration, when offline, and normally', async () => {
    server = { personal: {}, prefs: {}, manual: [], libraryFirstSeen: {} };
    await boot({ 'gog:30': { notes: 'browser only' } });
    store.dismissMigration();
    expect(await store.flushBeforeFetch()).toBe(true);

    await load();
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 503 })));
    await store.init();
    expect(await store.flushBeforeFetch()).toBe(true);
  });

  it('blocks refresh during a profile switch and allows it if the switch fails', async () => {
    await boot(server.personal);
    expect(await store.flushBeforeFetch()).toBe(true);
    await store.prepareForProfileSwitch();
    expect(await store.flushBeforeFetch()).toBe(false);
    store.abortProfileSwitchSaveBlock();
    expect(await store.flushBeforeFetch()).toBe(true);
  });
});

describe('Steam match override persistence', () => {
  it('preserves an explicit server reset over an old cached app ID', async () => {
    server.personal['gog:20'] = { status: 'playing', steam_match_override: null };
    await boot({ 'gog:20': { status: 'playing', steam_match_override: 123 } });
    expect(state.personal['gog:20'].steam_match_override).toBeNull();
    store.notify();
    await store.flush();
    expect(server.personal['gog:20'].steam_match_override).toBeNull();
  });

  it('uploads a local-only override when the server record has no override field', async () => {
    server.personal['gog:20'] = { status: 'playing' };
    await boot({ 'gog:20': { status: 'playing', steam_match_override: 123 } });
    expect(state.personal['gog:20'].steam_match_override).toBe(123);
    await vi.advanceTimersByTimeAsync(1000);
    expect(server.personal['gog:20'].steam_match_override).toBe(123);
  });

  it.each([
    [123, 456],
    [123, null],
    [null, 456],
    [123, 'none'],
  ])('retains an unsaved change from %s to %s across reload', async (before, after) => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    server.personal['gog:20'] = { status: 'playing', steam_match_override: before };
    await boot(server.personal);
    putHandler = failed;
    storage.setPersonal(gog, 'steam_match_override', after);
    storage.flushSavePersonal();
    await store.flush();
    expect(server.personal['gog:20'].steam_match_override).toBe(before);

    vi.clearAllTimers();
    putHandler = null;
    await reload();
    expect(state.personal['gog:20'].steam_match_override).toBe(after);
    await vi.advanceTimersByTimeAsync(1000);
    expect(server.personal['gog:20'].steam_match_override).toBe(after);

    // Once acknowledged, a later reset from another browser is authoritative.
    server.personal['gog:20'] = { ...server.personal['gog:20'], steam_match_override: null };
    await reload();
    expect(state.personal['gog:20'].steam_match_override).toBeNull();
  });

  it('retries a failed override save automatically', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    await boot(server.personal);
    putHandler = failed;
    storage.setPersonal(gog, 'steam_match_override', 789);
    storage.flushSavePersonal();
    await store.flush();
    putHandler = null;
    await vi.advanceTimersByTimeAsync(2000);
    expect(server.personal['gog:20'].steam_match_override).toBe(789);
  });

  it('does not clear a newer edit when an earlier save completes', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    server.personal['gog:20'] = { status: 'playing', steam_match_override: null };
    await boot(server.personal);
    let release;
    putHandler = () => new Promise((resolve) => { release = resolve; });
    storage.setPersonal(gog, 'steam_match_override', 111);
    storage.flushSavePersonal();
    const first = store.flush();
    await vi.advanceTimersByTimeAsync(0);
    storage.setPersonal(gog, 'steam_match_override', 222);
    storage.flushSavePersonal();
    putHandler = failed;
    release();
    await first;
    await store.flush();

    vi.clearAllTimers();
    putHandler = null;
    await reload();
    expect(state.personal['gog:20'].steam_match_override).toBe(222);
    await vi.advanceTimersByTimeAsync(1000);
    expect(server.personal['gog:20'].steam_match_override).toBe(222);
  });

  it('keeps pending overrides separate between profiles', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    const profiles = await import('../js/profiles.js');
    await boot(server.personal);
    putHandler = failed;
    storage.setPersonal(gog, 'steam_match_override', 555);
    storage.flushSavePersonal();
    await store.flush();
    vi.clearAllTimers();

    localStorage.setItem(profiles.ACTIVE_PROFILE_LS, 'second');
    putHandler = null;
    await reload();
    expect(state.personal['gog:20'].steam_match_override ?? null).toBeNull();

    localStorage.removeItem(profiles.ACTIVE_PROFILE_LS);
    await reload();
    expect(state.personal['gog:20'].steam_match_override).toBe(555);
  });
});
