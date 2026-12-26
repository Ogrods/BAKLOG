import { escapeHtml } from "./dom-util.js";
import { proFeaturesUnlocked } from "./auth-gate.js";

const POP_ID = "trophyPop";
const DEEP_SYNC_STORES = new Set(["psn", "xbox"]);
const GAP = 6;
const VIEWPORT_PAD = 8;

/** Grace period before an interactive popover closes, so the cursor can cross
 *  from the pill into the popover without it vanishing. */
const HIDE_DELAY_MS = 120;

let popEl = null;
let anchorEl = null;
let hideTimer = null;
let detachObserver = null;

function ensurePop() {
  if (popEl?.isConnected) return popEl;
  popEl = document.createElement("div");
  popEl.id = POP_ID;
  popEl.className = "trophy-pop";
  popEl.setAttribute("role", "tooltip");
  popEl.hidden = true;
  popEl.addEventListener("click", onDeepSyncClick);
  // Keep focus on the pill while pressing inside the popover; otherwise the
  // pill's focusout (no relatedTarget in Safari) would close it mid-click.
  popEl.addEventListener("mousedown", (e) => e.preventDefault());
  document.body.appendChild(popEl);
  return popEl;
}

function isOpen() {
  return !!(popEl && !popEl.hidden && anchorEl);
}

function inHoverArea(node) {
  return !!node && (anchorEl?.contains(node) || popEl?.contains(node));
}

function cancelHide() {
  if (hideTimer == null) return;
  clearTimeout(hideTimer);
  hideTimer = null;
}

function popoverHasFocus() {
  return !!(popEl && popEl.contains(document.activeElement));
}

/** Interactive popovers get a short grace delay; passive ones close at once. */
function scheduleHide() {
  if (!isOpen()) return;
  cancelHide();
  if (popoverHasFocus()) return;
  if (!popEl.classList.contains("trophy-pop--interactive")) {
    hidePop();
    return;
  }
  hideTimer = setTimeout(() => {
    hideTimer = null;
    if (popoverHasFocus()) return;
    hidePop();
  }, HIDE_DELAY_MS);
}

/** Close if the pill is removed (table repaint) while the popover is open. */
function watchAnchor() {
  unwatchAnchor();
  if (typeof MutationObserver === "undefined" || !document.body) return;
  detachObserver = new MutationObserver(() => {
    if (anchorEl && !anchorEl.isConnected) hidePop();
  });
  detachObserver.observe(document.body, { childList: true, subtree: true });
}

function unwatchAnchor() {
  detachObserver?.disconnect();
  detachObserver = null;
}

/** Close the popover. Returns true when it was open. */
export function hideTrophyPopover() {
  const wasOpen = isOpen();
  hidePop();
  return wasOpen;
}

function onDeepSyncClick(e) {
  const btn = e.target.closest("[data-deep-sync]");
  if (!btn) return;
  e.preventDefault();
  e.stopPropagation();
  if (btn.disabled) return;
  hidePop();
  document.dispatchEvent(
    new CustomEvent("baklog:deep-sync", {
      detail: {
        store: btn.dataset.store,
        key: btn.dataset.key || null,
        name: btn.dataset.name || null,
      },
    }),
  );
}

function parseNum(val) {
  if (val == null || val === "") return null;
  const n = Number(val);
  return Number.isFinite(n) ? n : null;
}

function buildPopHtml(pill) {
  const label = pill.dataset.label || "Completion";
  const pct = parseNum(pill.dataset.pct) ?? 0;
  const gsCur = parseNum(pill.dataset.gsCur);
  const gsTotal = parseNum(pill.dataset.gsTotal);
  const troCur = parseNum(pill.dataset.troCur);
  const troTotal = parseNum(pill.dataset.troTotal);
  const store = (pill.dataset.store || "").toLowerCase();
  const clamped = Math.max(0, Math.min(100, pct));
  let gsHtml = "";
  if (store === "psn" && (troCur != null || troTotal != null)) {
    const cur = troCur ?? 0;
    const total = troTotal ?? 0;
    const remain =
      troTotal != null && troCur != null ? Math.max(0, total - cur) : null;
    const remainBit =
      remain != null ? ` · ${remain.toLocaleString()} remaining` : "";
    gsHtml = `<p class="trophy-pop-gs">Trophies: <strong>${cur.toLocaleString()}</strong> / <strong>${total.toLocaleString()}</strong>${remainBit}</p>`;
  } else if (gsCur != null || gsTotal != null) {
    const cur = gsCur ?? 0;
    const total = gsTotal ?? 0;
    const remain =
      gsTotal != null && gsCur != null ? Math.max(0, total - cur) : null;
    const remainBit =
      remain != null ? ` · ${remain.toLocaleString()} remaining` : "";
    gsHtml = `<p class="trophy-pop-gs">Gamerscore: <strong>${cur.toLocaleString()}</strong> / <strong>${total.toLocaleString()}</strong>${remainBit}</p>`;
  }
  return `<p class="trophy-pop-title">${escapeHtml(label)}</p>
    <p class="trophy-pop-pct">${clamped}%</p>
    <div class="trophy-pop-bar" aria-hidden="true"><span class="trophy-pop-fill" style="width:${clamped}%"></span></div>
    ${gsHtml}
    ${buildMeterHtml(pill)}`;
}

/** Pro-only deep-sync footer for PSN/Xbox pills: cached % is free; a full
-  achievement/trophy re-pull is a paid-tier action. */
function buildMeterHtml(pill) {
  if (!proFeaturesUnlocked()) return "";
  const store = (pill.dataset.store || "").toLowerCase();
  if (!DEEP_SYNC_STORES.has(store)) return "";
  const key = pill.dataset.key || "";
  const name = pill.dataset.name || "";
  return `<div class="trophy-pop-meter">
    <button type="button" class="trophy-pop-sync" data-deep-sync data-store="${escapeHtml(store)}" data-key="${escapeHtml(key)}" data-name="${escapeHtml(name)}">Deep sync</button>
  </div>`;
}

function positionPop(pill) {
  const pop = ensurePop();
  pop.hidden = false;
  pop.classList.toggle(
    "trophy-pop--interactive",
    !!pop.querySelector("[data-deep-sync]"),
  );
  const rect = pill.getBoundingClientRect();
  const popRect = pop.getBoundingClientRect();
  let top = rect.top - popRect.height - GAP;
  const below = top < VIEWPORT_PAD;
  if (below) {
    top = rect.bottom + GAP;
  }
  pop.classList.toggle("trophy-pop--below", below);
  pop.classList.toggle("trophy-pop--above", !below);
  let left = rect.left + rect.width / 2 - popRect.width / 2;
  left = Math.max(
    VIEWPORT_PAD,
    Math.min(left, window.innerWidth - popRect.width - VIEWPORT_PAD),
  );
  pop.style.top = `${top}px`;
  pop.style.left = `${left}px`;
}

function setExpanded(pill, open) {
  pill.setAttribute("aria-expanded", open ? "true" : "false");
}

function hidePop() {
  cancelHide();
  unwatchAnchor();
  if (!popEl) return;
  popEl.hidden = true;
  popEl.classList.remove("trophy-pop--interactive");
  if (anchorEl) setExpanded(anchorEl, false);
  anchorEl = null;
}

function showFor(pill) {
  if (!pill?.matches?.("[data-trophy-pop]")) return;
  cancelHide();
  // Same pill already showing: keep the DOM (and any focused button) intact.
  if (isOpen() && anchorEl === pill) return;
  if (anchorEl && anchorEl !== pill) setExpanded(anchorEl, false);
  const pop = ensurePop();
  pop.replaceChildren();
  pop.insertAdjacentHTML("beforeend", buildPopHtml(pill));
  anchorEl = pill;
  setExpanded(pill, true);
  positionPop(pill);
  watchAnchor();
}

function onScrollOrResize() {
  if (!isOpen()) return;
  if (popoverHasFocus()) {
    positionPop(anchorEl);
    return;
  }
  hidePop();
}

function onEscape(e) {
  if (e.key !== "Escape" || !isOpen()) return;
  const pill = anchorEl;
  const focusInside = popEl.contains(document.activeElement);
  hidePop();
  if (focusInside) pill?.focus?.({ preventScroll: true });
  // Consumed: do not also clear the table selection / close other surfaces.
  e.stopPropagation();
}

function onTab(e) {
  if (e.key !== "Tab" || !isOpen()) return;
  const btn = popEl.querySelector("[data-deep-sync]");
  if (!btn) return;
  const active = document.activeElement;
  if (active === anchorEl && !e.shiftKey) {
    // The popover lives at the end of <body>; route Tab into it explicitly.
    e.preventDefault();
    btn.focus();
  } else if (active === btn) {
    const pill = anchorEl;
    if (e.shiftKey) {
      e.preventDefault();
      pill.focus();
    } else {
      // Hand focus back to the pill, then let Tab continue to the next control.
      pill.focus();
      hidePop();
    }
  }
}

export function initTrophyPopover() {
  if (document.documentElement.dataset.trophyPopInit) return;
  document.documentElement.dataset.trophyPopInit = "1";

  document.addEventListener("mouseover", (e) => {
    const t = e.target;
    if (popEl?.contains(t)) {
      cancelHide();
      return;
    }
    const pill = t.closest?.("[data-trophy-pop]");
    if (pill && !(isOpen() && pill !== anchorEl && popoverHasFocus())) showFor(pill);
  });

  // The pill and the popover form one hover area: only leaving both closes it.
  document.addEventListener("mouseout", (e) => {
    if (!isOpen() || !inHoverArea(e.target)) return;
    if (inHoverArea(e.relatedTarget)) return;
    scheduleHide();
  });

  document.addEventListener("focusin", (e) => {
    const pill = e.target.closest?.("[data-trophy-pop]");
    if (pill) showFor(pill);
    else if (popEl?.contains(e.target)) cancelHide();
  });

  document.addEventListener("focusout", (e) => {
    if (!isOpen() || !inHoverArea(e.target)) return;
    if (inHoverArea(e.relatedTarget)) return;
    hidePop();
  });

  // Capture phase so a press anywhere outside closes it before other handlers run.
  document.addEventListener(
    "pointerdown",
    (e) => {
      if (isOpen() && !inHoverArea(e.target)) hidePop();
    },
    true,
  );
  document.addEventListener("keydown", onEscape, true);
  document.addEventListener("keydown", onTab);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) hidePop();
  });

  window.addEventListener("scroll", onScrollOrResize, true);
  window.addEventListener("resize", onScrollOrResize);
}

