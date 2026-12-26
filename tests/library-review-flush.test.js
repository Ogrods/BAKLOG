import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { hydrateIndexDocument } from './a11y/hydrate-index.js';

let state, storage, store, bulk, core, server, events, failPut, putDelay;

const game = { store: 'gog', id: '5', name: 'Gone GOG', stale: true };

beforeEach(async () => {
  vi.resetModules();
  localStorage.clear();
  sessionStorage.clear();
  vi.useFakeTimers();
  hydrateIndexDocument();
  vi.stubGlobal('confirm', vi.fn(() => true));
  vi.stubGlobal('EventSource', class {
    addEventListener() {}
    close() {}
  });
  server = { personal: { 'gog:other': { status: 'playing' } }, prefs: {}, manual: [], libraryFirstSeen: {} };
  events = [];
  failPut = false;
  putDelay = null;

  const fetchMock = vi.fn(async (url, init) => {
    const u = String(url);
    const method = (init?.method || 'GET').toUpperCase();
    if (u === '/api/personal' && method === 'GET') {
      return { ok: true, json: async () => structuredClone(server) };
    }
    if (u === '/api/personal' && method === 'PUT') {
      if (putDelay) await putDelay;
      if (failPut) return { ok: false, status: 500, text: async () => 'failed' };
      server = JSON.parse(init.body);
      events.push({ type: 'put', personal: structuredClone(server.personal) });
      return { ok: true, json: async () => structuredClone(server) };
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
      return { ok: true, json: async () => ({ active: null, queue: [], history: [] }) };
    }
    if (u.includes('/api/run/steamCovers') && method === 'POST') {
      events.push({ type: 'run', personal: structuredClone(server.personal) });
      return { ok: true, status: 202, json: async () => ({ run_id: 'r1' }) };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  });
  vi.stubGlobal('fetch', fetchMock);
  global.fetch = fetchMock;

  ({ state } = await import('../js/state.js'));
  storage = await import('../js/personal-storage.js');
  ({ personalStore: store } = await import('../js/personal-store.js'));
  bulk = await import('../js/table-ui.js');
  core = await import('../js/game-core.js');
  state.personal = structuredClone(server.personal);
  state.allGames = [game];
  state.wishlistGames = [];
  state.itchGames = [];
  state.selectedKeys = new Set();
  state.crossStoreHiddenKeys = new Set();
  core.rebuildGameKeyIndex();
  await store.init();
});

afterEach(() => {
  bulk?.hideUndoToast();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function startRun() {
  const { fetcherRunner, loadFetcherSources } = await import('../js/fetcher-health.js');
  await fetcherRunner.probeApi(true);
  await loadFetcherSources(true);
  return fetcherRunner.run('steamCovers', { auto: true });
}

describe('personal changes are saved before a fetch starts', () => {
  it.each(['clear', 'restore', 'undo', 'steam'])('%s', async (action) => {
    if (action === 'clear' || action === 'undo') {
      bulk.clearMissingFromSync();
      if (action === 'undo') {
        storage.flushSavePersonal();
        await store.flush();
        bulk.performUndo();
      }
    } else if (action === 'restore') {
      bulk.clearMissingFromSync();
      storage.flushSavePersonal();
      await store.flush();
      const hidden = await import('../js/hidden-panel.js');
      hidden.bindHiddenPanelUI();
      hidden.openHiddenPanel();
      document.querySelector('.hidden-restore-one').click();
    } else {
      const { handleSteamMatchClick } = await import('../js/steam-match-override.js');
      vi.stubGlobal('prompt', vi.fn(() => '1234'));
      const cell = { dataset: { steamMatch: core.gameKey(game) } };
      handleSteamMatchClick({ shiftKey: true, altKey: false, target: { closest: () => cell } });
    }
    const expected = structuredClone(state.personal);
    await startRun();
    const run = events.find((e) => e.type === 'run');
    expect(run).toBeTruthy();
    expect(run.personal).toEqual(expected);
  });

  it('waits for an in-flight save and then saves newer changes', async () => {
    let release;
    putDelay = new Promise((r) => { release = r; });
    store.notify();
    const first = store.flush();
    storage.addDroppedId('gog', '5', { silent: true });
    const running = startRun();
    await vi.advanceTimersByTimeAsync(10);
    expect(events.some((e) => e.type === 'run')).toBe(false);
    putDelay = null;
    release();
    await first;
    await running;
    const run = events.find((e) => e.type === 'run');
    expect(run?.personal.__dropped_ids_v1).toEqual({ gog: ['5'] });
  });

  it('does not start a fetch when pending personal changes cannot be saved', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    failPut = true;
    bulk.clearMissingFromSync();
    await startRun();
    expect(events.some((e) => e.type === 'run')).toBe(false);
  });

  it('sends the last known removal records so the server can merge concurrent edits', async () => {
    storage.addDroppedId('gog', '5', { silent: true });
    storage.flushSavePersonal();
    await store.flush();
    expect(server.base_dropped_ids).toEqual({});
  });
});
