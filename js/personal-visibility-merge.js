/** Merge helpers for per-store removal records and visibility state. */

export const DROPPED_KEY = '__dropped_ids_v1';
export const NINTENDO_KEY = '__nintendo_dropped_ids_v1';

export function isObj(v) {
  return !!v && typeof v === 'object' && !Array.isArray(v);
}

export function droppedMap(v) {
  const out = {};
  if (!isObj(v)) return out;
  for (const [store, ids] of Object.entries(v)) {
    if (Array.isArray(ids)) out[store] = ids.filter((i) => i != null && i !== '').map(String);
  }
  return out;
}

/** Three-way merge of lists: apply changes between base and next onto current. */
export function mergeListChanges(base, next, current) {
  const b = new Set((Array.isArray(base) ? base : []).map(String));
  const n = new Set((Array.isArray(next) ? next : []).map(String));
  const out = new Set((Array.isArray(current) ? current : []).map(String));
  for (const id of n) if (!b.has(id)) out.add(id);
  for (const id of b) if (!n.has(id)) out.delete(id);
  return [...out];
}

export function mergeDroppedChanges(base, next, current) {
  const b = droppedMap(base);
  const n = droppedMap(next);
  const c = droppedMap(current);
  const out = {};
  for (const store of new Set([...Object.keys(c), ...Object.keys(n), ...Object.keys(b)])) {
    const list = mergeListChanges(b[store], n[store], c[store]);
    if (list.length) out[store] = list;
  }
  return out;
}

export function sameDropped(a, b) {
  const norm = (v) => {
    const m = droppedMap(v);
    return JSON.stringify(
      Object.keys(m).sort().filter((k) => m[k].length).map((k) => [k, [...new Set(m[k])].sort()]),
    );
  };
  return norm(a) === norm(b);
}

const VISIBILITY_FIELDS = ['hidden', 'hidden_scope', 'hidden_title_norm', 'noise_restore', 'cleared_missing'];
const TITLE_NORM_KEYS = ['__hidden_title_norms_v1', '__hidden_title_norms_wishlist_v1'];

function visibilityOf(rec) {
  const r = isObj(rec) ? rec : {};
  const out = { hidden: r.hidden === true };
  for (const f of VISIBILITY_FIELDS.slice(1)) {
    if (r[f]) out[f] = r[f];
  }
  return out;
}

/** Compact snapshot of visibility state last synchronized with the server. */
export function visibilitySnapshot(personal) {
  const out = { games: {}, meta: {} };
  for (const [key, rec] of Object.entries(personal || {})) {
    if (key === DROPPED_KEY) {
      out.meta[key] = droppedMap(rec);
    } else if (key === NINTENDO_KEY || TITLE_NORM_KEYS.includes(key)) {
      if (Array.isArray(rec)) out.meta[key] = [...rec];
    } else if (!key.startsWith('__') && isObj(rec)) {
      const v = visibilityOf(rec);
      if (v.hidden || Object.keys(v).length > 1) out.games[key] = v;
    }
  }
  return out;
}

function setVisibility(out, key, v) {
  const rec = { ...(isObj(out[key]) ? out[key] : {}) };
  for (const f of VISIBILITY_FIELDS) {
    if (Object.prototype.hasOwnProperty.call(v, f)) rec[f] = v[f];
    else delete rec[f];
  }
  out[key] = rec;
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/** Preserve local restore/clear state when combining startup data. */
export function mergeStartupVisibility(merged, server, local, baseline) {
  const out = { ...merged };
  const s = server || {};
  const l = local || {};

  if (baseline && isObj(baseline.games) && isObj(baseline.meta)) {
    const keys = new Set([
      ...Object.keys(baseline.games),
      ...Object.keys(l).filter((k) => !k.startsWith('__')),
    ]);
    for (const key of keys) {
      const before = visibilityOf(baseline.games[key]);
      const now = visibilityOf(l[key]);
      if (!same(before, now)) {
        setVisibility(out, key, now);
      } else if (!same(before, visibilityOf(s[key]))) {
        setVisibility(out, key, visibilityOf(s[key]));
      }
    }
    for (const key of [DROPPED_KEY, NINTENDO_KEY, ...TITLE_NORM_KEYS]) {
      const before = baseline.meta[key];
      const now = l[key];
      if (key === DROPPED_KEY) {
        if (!sameDropped(before, now)) out[key] = mergeDroppedChanges(before, now, s[key]);
        else if (key in s) out[key] = s[key];
        else delete out[key];
      } else if (!same([...(before || [])].map(String).sort(), [...(Array.isArray(now) ? now : [])].map(String).sort())) {
        out[key] = mergeListChanges(before, now, s[key]);
      } else if (key in s) {
        out[key] = s[key];
      } else {
        delete out[key];
      }
    }
    return out;
  }

  // First startup after upgrading: no baseline exists. Keep explicit local
  // restore and clear decisions that the server has not recorded.
  for (const [key, rec] of Object.entries(l)) {
    if (key.startsWith('__') || !isObj(rec)) continue;
    const existing = isObj(s[key]) ? s[key] : null;
    if (rec.hidden !== true && rec.noise_restore === true) {
      if (!existing || existing.hidden !== true || existing.hidden_scope === 'store' || existing.noise_restore) {
        setVisibility(out, key, visibilityOf(rec));
      }
    } else if (rec.hidden === true && (rec.cleared_missing || rec.hidden_scope === 'store')) {
      if (!existing || existing.hidden !== true) {
        if (!existing?.noise_restore) setVisibility(out, key, visibilityOf(rec));
      } else if (!existing.cleared_missing && !existing.hidden_scope) {
        // Keep the server's user-initiated hide.
      } else {
        setVisibility(out, key, visibilityOf(existing));
      }
    } else if (existing && existing.hidden !== true && existing.noise_restore && rec.hidden_scope === 'store') {
      setVisibility(out, key, visibilityOf(existing));
    }
  }

  const localDropped = droppedMap(l[DROPPED_KEY]);
  const serverDropped = droppedMap(s[DROPPED_KEY]);
  if (Object.keys(localDropped).length) {
    const combined = { ...serverDropped };
    for (const [store, ids] of Object.entries(localDropped)) {
      combined[store] = [...new Set([...(combined[store] || []), ...ids])];
    }
    out[DROPPED_KEY] = combined;
  }
  if (Array.isArray(l[NINTENDO_KEY]) && l[NINTENDO_KEY].length) {
    out[NINTENDO_KEY] = [...new Set([
      ...(Array.isArray(s[NINTENDO_KEY]) ? s[NINTENDO_KEY] : []),
      ...l[NINTENDO_KEY],
    ].map(String))];
  }
  return out;
}
