/**
 * Review score model shared by the main thread (game-core.js) and the
 * table-query worker. DOM-free and state-free: callers pass options in.
 *
 * Steam review % is the primary score. When a row has none, the Metacritic
 * critic score can stand in, shifted by the library's own average
 * Steam-minus-Metacritic gap (critics score about 8 points lower than Steam
 * players on a typical library), so fallback rows sort alongside Steam rows.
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
 *   count: number,
 *   credible: boolean,
 * }} ScoreInfo
 */
/** @typedef {{ mcFallback?: boolean, mcOffset?: number }} ScoreOptions */

function positive(v) {
  if (v == null || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? n : null;
}

/** Steam review % or null when the row has none. */
export function steamScore(g) {
  return positive(g?.steam_review_percent);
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
  if (steam != null) {
    const count = Number(g.steam_review_count) || 0;
    return { value: steam, source: 'steam', raw: steam, count, credible: count >= MIN_REVIEW_COUNT };
  }
  const mc = opts.mcFallback ? metacriticValue(g) : null;
  if (mc != null) {
    const offset = Number.isFinite(opts.mcOffset) ? opts.mcOffset : 0;
    const value = Math.max(1, Math.min(100, Math.round(mc + offset)));
    // Metacritic only publishes a score once enough critics have reviewed it.
    return { value, source: 'mc', raw: mc, count: 0, credible: true };
  }
  return { value: null, source: null, raw: null, count: 0, credible: false };
}

/** Score for comparisons; 0 when unknown (matches the historical ratingValue contract). */
export function scoreValue(g, opts) {
  return scoreInfo(g, opts).value ?? 0;
}

/**
 * Mean (Steam % - Metacritic) over rows with both scores, rounded and clamped.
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
    sum += steam - mc;
    n++;
  }
  if (n < MC_CALIBRATION_MIN_PAIRS) return 0;
  const mean = Math.round(sum / n);
  return Math.max(-MC_OFFSET_LIMIT, Math.min(MC_OFFSET_LIMIT, mean));
}

const _offsetMemo = new WeakMap();

/** computeMcOffset memoized per games array (recomputed when its length changes). */
export function mcOffsetFor(games) {
  if (!Array.isArray(games)) return 0;
  const hit = _offsetMemo.get(games);
  if (hit && hit.len === games.length) return hit.offset;
  const offset = computeMcOffset(games);
  _offsetMemo.set(games, { len: games.length, offset });
  return offset;
}
