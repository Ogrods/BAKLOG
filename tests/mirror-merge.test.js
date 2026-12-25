import { describe, expect, it } from 'vitest';
import {
  catalogArtifactPaths,
  filterMirrorRows,
  formatItadPriceLabel,
  mergeItadPrices,
  mergeMirrorLibrary,
  mirrorCoverFallbackUrlFor,
  mirrorCoverUrlFor,
  sanitizeMirrorCoverUrl,
  sortMirrorRows,
  summarizeMirrorRows,
} from '../web/mirror/mirror-merge.js';

describe('mirror-merge', () => {
  it('merges library catalogs with personal overlays', () => {
    const rows = mergeMirrorLibrary(
      [
        {
          path: 'games_steam.json',
          doc: {
            games: [
              { id: '1', name: 'Alpha', status: 'backlog', store: 'steam' },
              { id: '2', name: 'Beta', status: 'finished', store: 'steam' },
            ],
          },
        },
      ],
      {
        personal: {
          'steam:1': { status: 'playing', notes: 'fun' },
        },
      },
    );
    expect(rows.length).toBe(2);
    const alpha = rows.find((r) => r.title === 'Alpha');
    expect(alpha?.status).toBe('playing');
    expect(alpha?.notes).toBe('fun');
  });

  it('applies each catalog entry with that profile personal doc', () => {
    const rows = mergeMirrorLibrary([
      {
        path: 'games_steam.json',
        profile: 'home',
        doc: { games: [{ id: '1', name: 'Shared', store: 'steam' }] },
        personal: { personal: { 'steam:1': { status: 'playing', notes: 'home' } } },
      },
      {
        path: 'games_steam.json',
        profile: 'laptop',
        doc: { games: [{ id: '1', name: 'Shared', store: 'steam' }] },
        personal: { personal: { 'steam:1': { status: 'finished', notes: 'laptop' } } },
      },
    ]);
    expect(rows).toHaveLength(2);
    const byNotes = Object.fromEntries(rows.map((r) => [r.notes, r.status]));
    expect(byNotes.home).toBe('playing');
    expect(byNotes.laptop).toBe('finished');
  });

  it('passes cover URL and catalog metrics through', () => {
    const rows = mergeMirrorLibrary(
      [
        {
          path: 'games_steam.json',
          doc: {
            games: [
              {
                id: '730',
                name: 'CS',
                store: 'steam',
                library_image: 'https://cdn.example/lib.jpg',
                steam_percent: 88,
                metacritic: 81,
                hltb_main_hours: 10,
                hltb_extra_hours: 20,
                genres: ['Action', 'FPS', 'Extra'],
                release_date: '2012-08-21',
                rtime_last_played: 1700000000,
              },
            ],
          },
        },
      ],
      {},
    );
    expect(rows[0].coverUrl).toBe('https://cdn.example/lib.jpg');
    expect(rows[0].steamPercent).toBe(88);
    expect(rows[0].metacritic).toBe(81);
    expect(rows[0].hltbMain).toBe(10);
    expect(rows[0].hltbExtra).toBe(20);
    expect(rows[0].genres).toEqual(['Action', 'FPS']);
    expect(rows[0].released).toMatch(/2012/);
    expect(rows[0].lastPlayed).toBeTruthy();
  });

  it('reads steam_review_percent and metacritic_score from real catalog rows', () => {
    const rows = mergeMirrorLibrary(
      [
        {
          path: 'games_steam.json',
          doc: {
            games: [
              {
                appid: 620,
                id: 620,
                name: 'Portal 2',
                store: 'steam',
                steam_review_percent: 98,
                steam_review_count: 460011,
                metacritic_score: 95,
              },
            ],
          },
        },
      ],
      {},
    );
    expect(rows[0].steamPercent).toBe(98);
    expect(rows[0].steamReviewCount).toBe(460011);
    expect(rows[0].metacritic).toBe(95);
    expect(rows[0].scoreSource).toBe('steam');
    expect(rows[0].displayScore).toBe(98);
  });

  it('uses Metacritic as the display score when Steam is missing', () => {
    const rows = mergeMirrorLibrary(
      [
        {
          path: 'games_gog.json',
          doc: {
            games: [{ id: 'x', name: 'Console Port', store: 'gog', metacritic_score: 85 }],
          },
        },
      ],
      {},
    );
    expect(rows[0].steamPercent).toBeNull();
    expect(rows[0].scoreSource).toBe('mc');
    expect(rows[0].displayScore).toBe(85);
  });

  it('prefers Metacritic over a thin Steam sample and calibrates the sort score', () => {
    const calibration = Array.from({ length: 20 }, (_, i) => ({
      id: `c${i}`,
      name: `Calibrated ${i}`,
      steam_review_percent: 90,
      steam_review_count: 400,
      metacritic_score: 82,
    }));
    const rows = mergeMirrorLibrary(
      [
        {
          path: 'games_steam.json',
          doc: {
            games: [
              ...calibration,
              { id: 'thin', name: 'Thin', steam_review_percent: 100, steam_review_count: 3, metacritic_score: 70 },
              { id: 'mc', name: 'Critic Only', metacritic_score: 70 },
            ],
          },
        },
      ],
      {},
    );
    const thin = rows.find((r) => r.title === 'Thin');
    expect(thin.scoreSource).toBe('mc');
    expect(thin.displayScore).toBe(70);
    // Offset is +8 (90 vs 82 across 20 credible pairs): ranked as 78 but shown as 70.
    expect(thin.sortScore).toBe(78);
    expect(rows.find((r) => r.title === 'Critic Only').sortScore).toBe(78);
    expect(rows.find((r) => r.title === 'Calibrated 0').sortScore).toBe(90);
  });

  it('keeps a backed 0% Steam score instead of Metacritic', () => {
    const rows = mergeMirrorLibrary(
      [
        {
          path: 'games_steam.json',
          doc: {
            games: [
              {
                id: 'zero',
                name: 'Zero',
                steam_review_percent: 0,
                steam_review_count: 50,
                metacritic_score: 80,
              },
              { id: 'empty', name: 'Empty', steam_review_percent: 0, metacritic_score: 80 },
            ],
          },
        },
      ],
      {},
    );
    expect(rows.find((r) => r.title === 'Zero').scoreSource).toBe('steam');
    expect(rows.find((r) => r.title === 'Zero').displayScore).toBe(0);
    expect(rows.find((r) => r.title === 'Empty').scoreSource).toBe('mc');
  });

  it('falls back to Steam header CDN for cover', () => {
    expect(mirrorCoverUrlFor({ store: 'steam', id: '570' })).toBe(
      'https://cdn.akamai.steamstatic.com/steam/apps/570/header.jpg',
    );
    expect(mirrorCoverUrlFor({ store: 'gog', id: 'x', library_image: 'ftp://bad' })).toBe('');
  });

  it('keeps a distinct header fallback when library capsule is primary', () => {
    const g = {
      store: 'steam',
      id: '224420',
      library_image: 'https://cdn.akamai.steamstatic.com/steam/apps/224420/library_600x900.jpg',
      header_image: 'https://cdn.akamai.steamstatic.com/steam/apps/224420/header.jpg',
    };
    const primary = mirrorCoverUrlFor(g);
    expect(primary).toContain('library_600x900');
    expect(mirrorCoverFallbackUrlFor(g, primary)).toContain('header.jpg');
  });

  it('rewrites itch originalb size token', () => {
    expect(
      sanitizeMirrorCoverUrl('https://img.itch.zone/aW1nLzE=/originalb/x.gif'),
    ).toBe('https://img.itch.zone/aW1nLzE=/original/x.gif');
  });

  it('strips leading slash from itch cover hash segment', () => {
    expect(
      sanitizeMirrorCoverUrl(
        'https://img.itch.zone/aW1nLzE4NDg2NTE1LmpwZw==/315x250%23c/%2FnFWga.jpg',
      ),
    ).toBe('https://img.itch.zone/aW1nLzE4NDg2NTE1LmpwZw==/315x250%23c/nFWga.jpg');
  });

  it('joins ITAD prices by game key', () => {
    const rows = mergeMirrorLibrary(
      [{ path: 'games_steam.json', doc: { games: [{ id: '1', name: 'A', store: 'steam' }] } }],
      {},
    );
    const priced = mergeItadPrices(rows, {
      by_key: {
        'steam:1': { price_str: '$4.99', cut: 50, currency: 'USD', price: 4.99 },
      },
    });
    expect(priced[0].priceLabel).toBe('$4.99 (-50%)');
    expect(formatItadPriceLabel({ price: 10, currency: 'USD' })).toBe('USD 10');
  });

  it('filters and sorts', () => {
    const rows = [
      {
        title: 'Zed',
        store: 'steam',
        storeLabel: 'Steam',
        status: 'backlog',
        statusLabel: 'Backlog',
        notes: '',
      },
      {
        title: 'Ace',
        store: 'gog',
        storeLabel: 'GOG',
        status: 'finished',
        statusLabel: 'Finished',
        notes: '',
      },
    ];
    const filtered = filterMirrorRows(rows, { search: 'ace', status: '', store: '' });
    expect(filtered.map((r) => r.title)).toEqual(['Ace']);
    expect(sortMirrorRows(rows, { column: 'title' })[0].title).toBe('Ace');
    const summary = summarizeMirrorRows(rows);
    expect(summary.total).toBe(2);
  });

  it('lists catalog artifact paths', () => {
    expect(
      catalogArtifactPaths([{ path: 'games_steam.json' }, { path: 'data/personal.json' }]),
    ).toEqual(['games_steam.json']);
  });
});
