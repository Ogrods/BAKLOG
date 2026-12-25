/**
 * Review score model shared by the main thread (game-core.js) and the
 * table-query worker. DOM-free and state-free: callers pass options in.
 *
 * Steam review % is the primary score. When a row has none (or only a thin
 * sample, under MIN_REVIEW_COUNT reviews), the Metacritic critic score can
 * stand in, shifted by the library's own average Steam-minus-Metacritic gap
 * (critics score about 8 points lower than Steam players on a typical
 * library), so fallback rows sort alongside Steam rows.
 *
 * `value` is the calibrated number used for sorting and ranking. `shown` is
 * the number the cell displays (raw Metacritic for fallback rows); threshold
 * filters and steal deals compare against `shown` so they match what a user
 * sees on the row.
 */

export const MIN_REVIEW_COUNT = 50;
/** Below this many games with both scores, the fallback uses raw Metacritic. */
export const MC_CALIBRATION_MIN_PAIRS = 20;
const MC_OFFSET_LIMIT = 20;

/** @typedef {'steam'|'mc'|null} ScoreSource */
/**
 * @typedef {{
 *   value: number|null,
 *   source: ScoreSource,
 *   raw: number|null,
 *   shown: number|null,
 *   count: number,
 *   thinSteam: { percent: number, count: number }|null,
 *   credible: boolean,
 * }} ScoreInfo
 */
/** @typedef {{ mcFallback?: boolean, mcOffset?: number }} ScoreOptions */

function positive(v) {
  if (v == null || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? n : null;
}

/**
 * Steam review % or null when the row has none. A literal 0% counts only when
 * reviews back it (a store with no reviews reports no percent at all).
 */
export function steamScore(g) {
  const pct = positive(g?.steam_review_percent);
  if (pct != null) return pct;
  const raw = g?.steam_review_percent;
  if (raw == null || raw === '' || Number(raw) !== 0) return null;
  return Number(g?.steam_review_count) > 0 ? 0 : null;
}

/** Metacritic critic score (0-100) or null. */
export function metacriticValue(g) {
  return positive(g?.metacritic_score);
}

/**
 * @param {object} g
 * @param {ScoreOptions} [opts]
 * @returns {ScoreInfo}
 */
export function scoreInfo(g, opts = {}) {
  const steam = steamScore(g);
  const steamCount = steam != null ? Number(g.steam_review_count) || 0 : 0;
  const mc = opts.mcFallback ? metacriticValue(g) : null;
  const steamStands = steam != null && (steamCount >= MIN_REVIEW_COUNT || mc == null);
  if (steamStands) {
    return {
      value: steam,
      source: 'steam',
      raw: steam,
      shown: steam,
      count: steamCount,
      thinSteam: null,
      credible: steamCount >= MIN_REVIEW_COUNT,
    };
  }
  if (mc != null) {
    const offset = Number.isFinite(opts.mcOffset) ? opts.mcOffset : 0;
    const value = Math.max(1, Math.min(100, Math.round(mc + offset)));
    // Metacritic only publishes a score once enough critics have reviewed it. A thin
    // Steam sample (a few reviews at 100%) does not outrank it.
    return {
      value,
      source: 'mc',
      raw: mc,
      shown: mc,
      count: 0,
      thinSteam: steam != null ? { percent: steam, count: steamCount } : null,
      credible: true,
    };
  }
  return { value: null, source: null, raw: null, shown: null, count: 0, thinSteam: null, credible: false };
}

/** Score for comparisons; 0 when unknown (matches the historical ratingValue contract). */
export function scoreValue(g, opts) {
  return scoreInfo(g, opts).value ?? 0;
}

/**
 * Mean (Steam % - Metacritic) over rows with both scores (Steam backed by at
 * least MIN_REVIEW_COUNT reviews), rounded and clamped.
 * 0 when fewer than MC_CALIBRATION_MIN_PAIRS rows have both.
 * @param {object[]} games
 */
export function computeMcOffset(games) {
  let sum = 0;
  let n = 0;
  for (const g of games || []) {
    const steam = steamScore(g);
    const mc = metacriticValue(g);
    if (steam == null || mc == null) continue;
    if ((Number(g.steam_review_count) || 0) < MIN_REVIEW_COUNT) continue;
    sum += steam - mc;
    n++;
  }
  if (n < MC_CALIBRATION_MIN_PAIRS) return 0;
  const mean = Math.round(sum / n);
  return Math.max(-MC_OFFSET_LIMIT, Math.min(MC_OFFSET_LIMIT, mean));
}

/**
 * True when the Steam review enricher can match this row, so a Steam match
 * override means something: non-Steam library, wishlist, and itch rows. Steam
 * rows already carry their own app id, and manual rows are never enriched.
 */
export function steamMatchOverridable(g) {
  if (!g || g.manual) return false;
  if (g.store === 'wishlist') return !!g.wishlist_store && g.wishlist_store !== 'steam';
  return !!g.store && g.store !== 'steam';
}

const STEAM_APP_URL_RE = /store\.steampowered\.com\/app\/(\d+)/i;

/**
 * Parse the Steam-match prompt. Accepts an app id, a Steam store URL, `none`
 * (or 0) for "no Steam match", or blank to reset to the automatic match.
 * @returns {{ ok: true, value: number|'none'|null } | { ok: false }}
 */
export function parseSteamMatchInput(text) {
  const raw = String(text ?? '').trim().toLowerCase();
  if (raw === '') return { ok: true, value: null };
  if (raw === 'none' || raw === '0') return { ok: true, value: 'none' };
  const fromUrl = STEAM_APP_URL_RE.exec(raw);
  const digits = fromUrl ? fromUrl[1] : /^\d+$/.test(raw) ? raw : null;
  const appid = digits == null ? NaN : Number(digits);
  if (Number.isSafeInteger(appid) && appid > 0) return { ok: true, value: appid };
  return { ok: false };
}

const _offsetMemo = new WeakMap();

/**
 * computeMcOffset memoized per games array. Recomputed when its length or the
 * caller's data version changes (scores can update in place without a length change).
 */
export function mcOffsetFor(games, version = 0) {
  if (!Array.isArray(games)) return 0;
  const hit = _offsetMemo.get(games);
  if (hit && hit.len === games.length && hit.version === version) return hit.offset;
  const offset = computeMcOffset(games);
  _offsetMemo.set(games, { len: games.length, version, offset });
  return offset;
}
