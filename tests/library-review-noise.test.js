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


async function reload(local) {
  state.personal = structuredClone(local ?? state.personal);
  localStorage.setItem(storage.personalStorageKey(), JSON.stringify(state.personal));
  const next = structuredClone(state.personal);
  vi.resetModules();
  ({ state } = await import('../js/state.js'));
  storage = await import('../js/personal-storage.js');
  ({ personalStore: store } = await import('../js/personal-store.js'));
  bulk = await import('../js/table-ui.js');
  state.personal = next;
  await store.init();
}

describe('restoring noise across stores', () => {
  it('marks every restored copy that matches a noise rule', () => {
    const steam = { store: 'steam', id: '1', name: 'The Quiet Valley' };
    const gog = { store: 'gog', id: '2', name: 'The Quiet Valley', tags: ['noise'] };
    const epic = { store: 'epic', id: '3', name: 'The Quiet Valley', tags: ['noise'] };
    state.allGames = [steam, gog, epic];
    core.rebuildGameKeyIndex();
    state.personal = {
      'steam:1': { hidden: true },
      'gog:2': { hidden: true },
      'epic:3': { hidden: false },
    };
    storage.setGameHidden(steam, false, { silent: true });
    expect(state.personal['gog:2'].noise_restore).toBe(true);
    expect(state.personal['epic:3'].noise_restore).toBe(true);
    expect(state.personal['steam:1'].noise_restore).toBeFalsy();
    storage.seedNoiseAutoHidden(state.allGames);
    expect(state.personal['gog:2'].hidden).toBe(false);
    expect(state.personal['epic:3'].hidden).toBe(false);
  });
});

describe('startup merge of visibility state', () => {
  it('keeps local restore and clear records', async () => {
    server.personal = {
      'gog:other': { status: 'playing' },
      'gog:1': { hidden: true, hidden_scope: 'store' },
      __dropped_ids_v1: {},
    };
    await reload({
      'gog:1': { hidden: false, noise_restore: true },
      'gog:2': { hidden: true, cleared_missing: true },
      'epic:3': { hidden: true, hidden_scope: 'store' },
      __dropped_ids_v1: { gog: ['2'] },
    });
    expect(state.personal['gog:1']).toMatchObject({ hidden: false, noise_restore: true });
    expect(state.personal['gog:2']).toMatchObject({ hidden: true, cleared_missing: true });
    expect(state.personal['epic:3']).toMatchObject({ hidden: true, hidden_scope: 'store' });
    expect(state.personal.__dropped_ids_v1).toEqual({ gog: ['2'] });
    await store.flush();
    expect(server.personal['gog:1']).toMatchObject({ hidden: false, noise_restore: true });
    expect(server.personal.__dropped_ids_v1).toEqual({ gog: ['2'] });
  });

  it('applies unsynced local restores without reviving removals expired by the server', async () => {
    server.personal = {
      'gog:other': { status: 'playing' },
      'gog:1': { hidden: true, cleared_missing: true },
      'gog:2': { hidden: true, cleared_missing: true },
      __dropped_ids_v1: { gog: ['1', '2'] },
    };
    await reload(server.personal);

    const local = structuredClone(state.personal);
    local['gog:1'] = { hidden: false };
    local.__dropped_ids_v1 = { gog: ['2'] };

    // The server expired another removal while the browser was closed.
    server.personal['gog:2'] = { hidden: false };
    server.personal.__dropped_ids_v1 = {};

    await reload(local);
    expect(state.personal['gog:1'].hidden).toBe(false);
    expect(state.personal['gog:1'].cleared_missing).toBeFalsy();
    expect(state.personal['gog:2'].hidden).toBe(false);
    expect(state.personal.__dropped_ids_v1 || {}).toEqual({});
  });
});
