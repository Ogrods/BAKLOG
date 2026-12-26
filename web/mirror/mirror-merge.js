/** Pure helpers for the hosted read-only cloud mirror viewer (M3). */

export const STATUS_LABELS = {
  backlog: 'Backlog',
  next: 'Next up',
  playing: 'Playing',
  unfinished: 'Unfinished',
  live: 'Live service',
  finished: 'Finished',
  skip: 'Skip',
};

export const STORE_LABELS = {
  steam: 'Steam',
  gog: 'GOG',
  psn: 'PSN',
  epic: 'Epic',
  epic_mobile: 'Epic Mobile',
  amazon: 'Amazon',
  xbox: 'Xbox',
  battlenet: 'Battle.net',
  ubisoft: 'Ubisoft',
  nintendo: 'Nintendo',
  humble: 'Humble',
  ea: 'EA App',
  itch: 'itch.io',
  indiegala: 'IndieGala',
  other: 'Other',
  manual: 'Manual',
};

const CATALOG_ARTIFACT_RE = /^games_(?!wishlist_)([a-z0-9_]+)\.json$/;
const STEAM_HEADER_CDN = 'https://cdn.akamai.steamstatic.com/steam/apps';

/** @param {string} path */
export function storeFromCatalogArtifact(path) {
  const m = String(path || '').trim().match(CATALOG_ARTIFACT_RE);
  return m ? m[1] : null;
}

/** @param {{ path?: string }[]} artifacts */
export function catalogArtifactPaths(artifacts) {
  const paths = (artifacts || [])
    .map((row) => String(row?.path || '').trim())
    .filter(Boolean);
  return paths
    .filter((path) => storeFromCatalogArtifact(path))
    .sort((a, b) => storeRank(storeFromCatalogArtifact(a)) - storeRank(storeFromCatalogArtifact(b)) || a.localeCompare(b));
}

function storeRank(store) {
  const order = Object.keys(STORE_LABELS);
  const idx = order.indexOf(store || '');
  return idx === -1 ? order.length : idx;
}

/**
 * Prefer library_image, then header_image, then Steam header CDN.
 * @param {Record<string, unknown>} g
 */
export function mirrorCoverUrlFor(g) {
  const lib = sanitizeMirrorCoverUrl(g?.library_image);
  if (lib) return lib;
  const header = sanitizeMirrorCoverUrl(g?.header_image);
  if (header) return header;
  const store = String(g?.store || '').toLowerCase();
  const id = g?.id;
  if (store === 'steam' && id != null && String(id).trim() !== '' && /^\d+$/.test(String(id))) {
    return `${STEAM_HEADER_CDN}/${id}/header.jpg`;
  }
  return '';
}

/**
 * Secondary cover when primary 404s (common for older Steam titles without
 * library_600x900 capsules). Distinct from primary only.
 * @param {Record<string, unknown>} g
 * @param {string} [primary]
 */
export function mirrorCoverFallbackUrlFor(g, primary = '') {
  const primaryUrl = primary || mirrorCoverUrlFor(g);
  const candidates = [];
  const header = sanitizeMirrorCoverUrl(g?.header_image);
  if (header) candidates.push(header);
  const store = String(g?.store || '').toLowerCase();
  const id = g?.id;
  if (store === 'steam' && id != null && String(id).trim() !== '' && /^\d+$/.test(String(id))) {
    candidates.push(`${STEAM_HEADER_CDN}/${id}/header.jpg`);
  }
  for (const url of candidates) {
    if (url && url !== primaryUrl) return url;
  }
  return '';
}

/** @param {unknown} url */
export function sanitizeMirrorCoverUrl(url) {
  if (!url) return '';
  let u = String(url).trim();
  if (!u) return '';
  u = u.replace('://images-eds.xboxlive.com/', '://images-eds-ssl.xboxlive.com/');
  // itch occasionally ships a broken "originalb" size token; original works when the asset exists.
  u = u.replace(/\/originalb\//g, '/original/');
  // itch cover hashes sometimes include a leading slash (…/%2FnFWga.jpg → …/nFWga.jpg).
  if (/img\.itch\.zone/i.test(u)) {
    u = u.replace(/\/(%2[fF])([^/?#]+)$/, '/$2');
  }
  if (u.includes('${size}') && /cdn\.nintendo\.net/i.test(u)) {
    u = u.replace(/\$\{size\}/g, '256');
  }
  if (!/^https?:\/\//i.test(u)) return '';
  return u;
}

/** @param {Record<string, unknown>} g */
export function normalizeGame(g) {
  if (g.store && g.id != null) return g;
  const store = g.store || 'steam';
  const id =
    g.id ??
    g.appid ??
    g.gog_id ??
    g.psn_id ??
    g.epic_catalog_id ??
    g.amazon_id ??
    g.application_id ??
    g.nintendo_id ??
    g.itch_id ??
    g.xbox_title_id ??
    g.battlenet_id ??
    g.ubisoft_id ??
    g.humble_id ??
    g.ea_id;
  return { ...g, store, id };
}

/** @param {Record<string, unknown>} g */
export function gameKey(g) {
  const ng = normalizeGame(g);
  return `${ng.store}:${ng.id}`;
}

/** @param {Record<string, unknown>} g */
export function playtimeHoursFromGame(g) {
  if (g.playtime_forever != null && Number.isFinite(Number(g.playtime_forever))) {
    return Math.round((Number(g.playtime_forever) / 60) * 10) / 10;
  }
  if (g.playtime_hours != null && Number.isFinite(Number(g.playtime_hours))) {
    return Math.round(Number(g.playtime_hours) * 10) / 10;
  }
  return null;
}

function personalMap(personalDoc) {
  if (!personalDoc || typeof personalDoc !== 'object') return {};
  if (personalDoc.personal && typeof personalDoc.personal === 'object') return personalDoc.personal;
  return personalDoc;
}

function finiteOrNull(value) {
  if (value == null || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/** @param {unknown} raw */
function genresFromGame(raw) {
  if (Array.isArray(raw)) {
    return raw
      .map((g) => (typeof g === 'string' ? g : g?.description || g?.name || ''))
      .map((s) => String(s).trim())
      .filter(Boolean)
      .slice(0, 2);
  }
  if (typeof raw === 'string' && raw.trim()) {
    return raw
      .split(/[,;/|]/)
      .map((s) => s.trim())
      .filter(Boolean)
      .slice(0, 2);
  }
  return [];
}

/** @param {Record<string, unknown>} g */
function platformsFromGame(g) {
  const raw = g.platforms ?? g.platform ?? g.psn_platforms;
  if (Array.isArray(raw)) {
    return raw
      .map((p) => String(p || '').trim())
      .filter(Boolean)
      .slice(0, 4)
      .join(', ');
  }
  const s = String(raw || '').trim();
  return s || '';
}

/** @param {unknown} value */
function dateLabel(value) {
  if (value == null || value === '') return '';
  if (typeof value === 'number' && Number.isFinite(value)) {
    // Steam rtime_last_played is unix seconds.
    const ms = value > 1e12 ? value : value * 1000;
    const d = new Date(ms);
    if (!Number.isNaN(d.getTime())) {
      return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
    }
  }
  const s = String(value).trim();
  if (!s) return '';
  const parsed = Date.parse(s);
  if (!Number.isNaN(parsed)) {
    return new Date(parsed).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
  }
  return s;
}

/** Date-only release dates are calendar days; parse them in local time. */
function releaseDateLabel(value) {
  if (typeof value === 'string') {
    const m = value.trim().match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (m) {
      const d = new Date(2000, 0, 1);
      d.setFullYear(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
      if (d.getFullYear() === Number(m[1]) && d.getMonth() === Number(m[2]) - 1 && d.getDate() === Number(m[3])) {
        return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
      }
      return value.trim();
    }
  }
  return dateLabel(value);
}

function positiveScore(value) {
  if (value == null || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : null;
}

/**
 * Compact ITAD label from a by_key entry (`price_str`, optional cut).
 * @param {Record<string, unknown> | null | undefined} entry
 */
export function formatItadPriceLabel(entry) {
  if (!entry || typeof entry !== 'object') return '';
  const cut = finiteOrNull(entry.cut);
  const priceStr = String(entry.price_str || '').trim();
  if (priceStr && cut != null && cut > 0) return `${priceStr} (-${Math.round(cut)}%)`;
  if (priceStr) return priceStr;
  const price = finiteOrNull(entry.price);
  if (price == null) return '';
  const currency = String(entry.currency || 'USD').trim() || 'USD';
  const base = `${currency} ${price % 1 === 0 ? price : price.toFixed(2)}`;
  if (cut != null && cut > 0) return `${base} (-${Math.round(cut)}%)`;
  return base;
}

/**
 * Attach `priceLabel` from mirrored `itad_prices.json` (`by_key`).
 * @param {ReturnType<typeof mergeMirrorLibrary>} rows
 * @param {unknown} itadDoc
 */
export function mergeItadPrices(rows, itadDoc) {
  const byKey =
    itadDoc && typeof itadDoc === 'object' && itadDoc.by_key && typeof itadDoc.by_key === 'object'
      ? itadDoc.by_key
      : {};
  return (rows || []).map((row) => {
    const entry = byKey[row.key];
    const priceLabel = formatItadPriceLabel(entry && typeof entry === 'object' ? entry : null);
    return priceLabel ? { ...row, priceLabel } : { ...row, priceLabel: row.priceLabel || '' };
  });
}

/**
 * @param {{ path: string, doc: unknown, personal?: unknown }[]} catalogEntries
 * @param {unknown} [personalDoc] fallback when an entry has no `personal`
 * @param {{ includeHidden?: boolean }} [options]
 */
export function mergeMirrorLibrary(catalogEntries, personalDoc, options = {}) {
  const fallbackPersonal = personalMap(personalDoc);
  const rows = [];
  for (const entry of catalogEntries || []) {
    const store = storeFromCatalogArtifact(entry.path);
    if (!store) continue;
    const personal =
      entry.personal !== undefined && entry.personal !== null
        ? personalMap(entry.personal)
        : fallbackPersonal;
    const doc = entry.doc && typeof entry.doc === 'object' ? entry.doc : {};
    const games = Array.isArray(doc.games) ? doc.games : [];
    for (const raw of games) {
      const g = normalizeGame({ ...raw, store });
      const key = gameKey(g);
      const rec = personal[key] && typeof personal[key] === 'object' ? personal[key] : {};
      const hidden = rec.hidden === true;
      if (hidden && !options.includeHidden) continue;
      const status = String(rec.status || g.status || 'backlog');
      // Canonical fields win, as in js/score.js; aliases remain for older mirrors.
      const steamPercent =
        g.steam_review_percent !== undefined
          ? finiteOrNull(g.steam_review_percent)
          : finiteOrNull(g.steam_percent) ??
            finiteOrNull(g.review_percent) ??
            finiteOrNull(g.steam_rating) ??
            finiteOrNull(g.rating);
      const metacritic =
        g.metacritic_score !== undefined ? finiteOrNull(g.metacritic_score) : finiteOrNull(g.metacritic);
      const coverUrl = mirrorCoverUrlFor(g);
      const steamReviewCount = finiteOrNull(g.steam_review_count);
      const hasSteam =
        steamPercent != null && (steamPercent > 0 || (steamPercent === 0 && (steamReviewCount ?? 0) > 0));
      const personalDocForEntry =
        entry.personal !== undefined && entry.personal !== null ? entry.personal : personalDoc;
      const mcFallback =
        options.mcFallback !== undefined
          ? options.mcFallback !== false
          : personalDocForEntry?.prefs?.mcScoreFallback !== false;
      const hasMc = mcFallback && positiveScore(metacritic) != null;
      // Same rule as js/score.js: a thin or unknown Steam sample yields to Metacritic.
      const thinSteam = hasSteam && hasMc && (steamReviewCount || 0) < MIRROR_MIN_REVIEW_COUNT;
      const scoreSource = hasSteam && !thinSteam ? 'steam' : hasMc ? 'mc' : null;
      rows.push({
        key,
        store,
        storeLabel: STORE_LABELS[store] || store,
        title: String(g.name || 'Unknown'),
        status,
        statusLabel: STATUS_LABELS[status] || status,
        playtimeHours: playtimeHoursFromGame(g),
        hltbMain: finiteOrNull(g.hltb_main_hours ?? g.hltb_main),
        hltbExtra: finiteOrNull(g.hltb_extra_hours ?? g.hltb_extra),
        hltbCompletionist: finiteOrNull(g.hltb_completionist_hours ?? g.hltb_completionist),
        notes: String(rec.notes || ''),
        hidden,
        coverUrl,
        coverFallbackUrl: mirrorCoverFallbackUrlFor(g, coverUrl),
        steamPercent,
        steamReviewCount,
        metacritic,
        scoreSource,
        displayScore: scoreSource === 'steam' ? steamPercent : scoreSource === 'mc' ? metacritic : null,
        // Calibrated by the library's Steam-vs-Metacritic gap below; sorts mixed rows.
        sortScore: scoreSource === 'steam' ? steamPercent : null,
        released: releaseDateLabel(g.release_date ?? g.released ?? g.release),
        lastPlayed: dateLabel(g.last_played ?? g.rtime_last_played ?? g.lastplayed),
        genres: genresFromGame(g.genres ?? g.genre),
        platforms: platformsFromGame(g),
        priceLabel: '',
      });
    }
  }
  const offset = mirrorMcOffset(rows);
  for (const row of rows) {
    if (row.scoreSource === 'mc') row.sortScore = Math.max(1, Math.min(100, Math.round(row.metacritic + offset)));
  }
  rows.sort((a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: 'base' }) || a.store.localeCompare(b.store));
  return rows;
}

const MIRROR_MIN_REVIEW_COUNT = 50;
const MIRROR_MC_MIN_PAIRS = 20;
const MIRROR_MC_OFFSET_LIMIT = 20;

/** Mean (Steam % - Metacritic) over rows with both scores; mirrors computeMcOffset in js/score.js. */
function mirrorMcOffset(rows) {
  let sum = 0;
  let n = 0;
  for (const r of rows) {
    if (r.scoreSource !== 'steam' || !(r.metacritic > 0)) continue;
    if ((r.steamReviewCount ?? 0) < MIRROR_MIN_REVIEW_COUNT) continue;
    sum += r.steamPercent - r.metacritic;
    n++;
  }
  if (n < MIRROR_MC_MIN_PAIRS) return 0;
  return Math.max(-MIRROR_MC_OFFSET_LIMIT, Math.min(MIRROR_MC_OFFSET_LIMIT, Math.round(sum / n)));
}

/**
 * @param {ReturnType<typeof mergeMirrorLibrary>} rows
 * @param {{ search?: string, status?: string, store?: string, showHidden?: boolean }} filters
 */
export function filterMirrorRows(rows, filters = {}) {
  const search = String(filters.search || '').trim().toLowerCase();
  const status = String(filters.status || '').trim();
  const store = String(filters.store || '').trim();
  const showHidden = filters.showHidden === true;
  return (rows || []).filter((row) => {
    if (!showHidden && row.hidden) return false;
    if (status && row.status !== status) return false;
    if (store && row.store !== store) return false;
    if (search) {
      const genreHay = Array.isArray(row.genres) ? row.genres.join(' ') : '';
      const hay = `${row.title} ${row.notes} ${row.storeLabel} ${genreHay} ${row.platforms || ''}`.toLowerCase();
      if (!hay.includes(search)) return false;
    }
    return true;
  });
}

function scoreMissing(row, column) {
  if (column === 'metacritic') return !(positiveScore(row.metacritic) != null);
  return row.sortScore == null || !Number.isFinite(Number(row.sortScore));
}

/**
 * @param {ReturnType<typeof mergeMirrorLibrary>} rows
 * @param {{ column?: string, direction?: 'asc'|'desc' }} sort
 */
export function sortMirrorRows(rows, sort = {}) {
  const column = sort.column || 'title';
  const dir = sort.direction === 'desc' ? -1 : 1;
  const list = [...(rows || [])];
  list.sort((a, b) => {
    let va;
    let vb;
    switch (column) {
      case 'store':
        va = a.storeLabel;
        vb = b.storeLabel;
        break;
      case 'status':
        va = a.statusLabel;
        vb = b.statusLabel;
        break;
      case 'playtime':
        va = a.playtimeHours ?? -1;
        vb = b.playtimeHours ?? -1;
        break;
      case 'hltb':
        va = a.hltbMain ?? -1;
        vb = b.hltbMain ?? -1;
        break;
      case 'steam':
        va = a.sortScore ?? -1;
        vb = b.sortScore ?? -1;
        break;
      case 'metacritic':
        va = a.metacritic ?? -1;
        vb = b.metacritic ?? -1;
        break;
      default:
        va = a.title;
        vb = b.title;
    }
    if (column === 'steam' || column === 'metacritic') {
      const missingA = scoreMissing(a, column);
      const missingB = scoreMissing(b, column);
      if (missingA || missingB) {
        if (missingA && missingB) return String(a.key ?? '').localeCompare(String(b.key ?? ''));
        return missingA ? 1 : -1;
      }
    }
    if (va < vb) return -1 * dir;
    if (va > vb) return 1 * dir;
    return a.key.localeCompare(b.key) * dir;
  });
  return list;
}

/** @param {ReturnType<typeof mergeMirrorLibrary>} rows */
export function summarizeMirrorRows(rows) {
  const list = rows || [];
  const stores = new Set(list.map((r) => r.store));
  const statuses = {};
  for (const row of list) {
    statuses[row.status] = (statuses[row.status] || 0) + 1;
  }
  return {
    total: list.length,
    stores: [...stores].sort((a, b) => storeRank(a) - storeRank(b)),
    statuses,
  };
}
