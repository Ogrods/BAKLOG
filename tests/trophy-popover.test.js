import { describe, it, expect, beforeAll, beforeEach, afterAll, afterEach, vi } from 'vitest';

const isProMock = vi.fn(() => false);

vi.mock('../js/auth-gate.js', () => ({
  isPro: () => isProMock(),
  proFeaturesUnlocked: () => isProMock(),
}));

import { initTrophyPopover, hideTrophyPopover } from '../js/trophy-popover.js';

function makePill(attrs = {}) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'trophy-pill';
  btn.dataset.trophyPop = '';
  btn.dataset.store = attrs.store ?? 'xbox';
  btn.dataset.pct = String(attrs.pct ?? 50);
  btn.dataset.label = attrs.label ?? 'Xbox achievement completion';
  if (attrs.key != null) btn.dataset.key = String(attrs.key);
  if (attrs.name != null) btn.dataset.name = String(attrs.name);
  if (attrs.gsCur != null) btn.dataset.gsCur = String(attrs.gsCur);
  if (attrs.gsTotal != null) btn.dataset.gsTotal = String(attrs.gsTotal);
  if (attrs.troCur != null) btn.dataset.troCur = String(attrs.troCur);
  if (attrs.troTotal != null) btn.dataset.troTotal = String(attrs.troTotal);
  btn.setAttribute('aria-haspopup', 'true');
  btn.setAttribute('aria-expanded', 'false');
  btn.textContent = '🏆 50%';
  document.body.appendChild(btn);
  return btn;
}

describe('trophy popover', () => {
  beforeAll(() => {
    initTrophyPopover();
  });

  beforeEach(() => {
    hideTrophyPopover();
    isProMock.mockReturnValue(false);
    document.body.innerHTML = '';
    const pop = document.getElementById('trophyPop');
    if (pop) {
      pop.hidden = true;
      pop.innerHTML = '';
    }
  });

  afterAll(() => {
    document.body.innerHTML = '';
    document.getElementById('trophyPop')?.remove();
    delete document.documentElement.dataset.trophyPopInit;
  });

  function hover(pill) {
    pill.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
  }

  function unhover(pill) {
    pill.dispatchEvent(new MouseEvent('mouseout', { bubbles: true, relatedTarget: document.body }));
  }

  it('opens on hover with completion and gamerscore', () => {
    const pill = makePill({ gsCur: 300, gsTotal: 1000 });
    hover(pill);

    const pop = document.getElementById('trophyPop');
    expect(pop).toBeTruthy();
    expect(pop.hidden).toBe(false);
    expect(pop.querySelector('.trophy-pop-pct')?.textContent).toBe('50%');
    expect(pop.querySelector('.trophy-pop-gs')?.textContent).toMatch(/300/);
    expect(pop.querySelector('.trophy-pop-gs')?.textContent).toMatch(/1,000/);
    expect(pill.getAttribute('aria-expanded')).toBe('true');
  });

  it('opens on hover with PSN trophy counts', () => {
    const pill = makePill({ store: 'psn', label: 'PSN trophy completion', troCur: 12, troTotal: 33 });
    hover(pill);

    const pop = document.getElementById('trophyPop');
    expect(pop).toBeTruthy();
    expect(pop.hidden).toBe(false);
    expect(pop.querySelector('.trophy-pop-gs')?.textContent).toMatch(/Trophies:/);
    expect(pop.querySelector('.trophy-pop-gs')?.textContent).toMatch(/12/);
    expect(pop.querySelector('.trophy-pop-gs')?.textContent).toMatch(/33/);
    expect(pop.querySelector('.trophy-pop-gs')?.textContent).toMatch(/21 remaining/);
  });

  it('closes when the pointer leaves the pill', () => {
    const pill = makePill();
    hover(pill);
    const pop = document.getElementById('trophyPop');
    expect(pop.hidden).toBe(false);

    unhover(pill);
    expect(pop.hidden).toBe(true);
    expect(pill.getAttribute('aria-expanded')).toBe('false');
  });

  it('hides deep-sync footer for free tier', () => {
    isProMock.mockReturnValue(false);
    const pill = makePill({ store: 'xbox', gsCur: 10, gsTotal: 100 });
    hover(pill);
    const pop = document.getElementById('trophyPop');
    expect(pop.querySelector('.trophy-pop-meter')).toBeNull();
    expect(pop.querySelector('[data-deep-sync]')).toBeNull();
  });

  it('shows deep-sync button for pro on PSN/Xbox pills', () => {
    isProMock.mockReturnValue(true);
    const pill = makePill({ store: 'psn', key: 'psn:42', name: 'Test Game', troCur: 1, troTotal: 10 });
    hover(pill);
    const pop = document.getElementById('trophyPop');
    const btn = pop.querySelector('[data-deep-sync]');
    expect(btn).toBeTruthy();
    expect(btn.textContent).toBe('Deep sync');
    expect(btn.dataset.store).toBe('psn');
    expect(btn.dataset.key).toBe('psn:42');
    expect(pop.classList.contains('trophy-pop--interactive')).toBe(true);
  });

  it('does not show deep-sync for pro on non-PSN/Xbox stores', () => {
    isProMock.mockReturnValue(true);
    const pill = makePill({ store: 'steam', gsCur: 10, gsTotal: 100 });
    hover(pill);
    const pop = document.getElementById('trophyPop');
    expect(pop.querySelector('[data-deep-sync]')).toBeNull();
  });

  it('dispatches baklog:deep-sync when pro clicks Deep sync', () => {
    isProMock.mockReturnValue(true);
    const pill = makePill({ store: 'xbox', key: 'xbox:7', name: 'Halo' });
    hover(pill);
    const pop = document.getElementById('trophyPop');
    const events = [];
    document.addEventListener('baklog:deep-sync', (e) => events.push(e.detail));

    pop.querySelector('[data-deep-sync]').click();
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual({ store: 'xbox', key: 'xbox:7', name: 'Halo' });
  });

  describe('dismissal', () => {
    function proPill(attrs = {}) {
      isProMock.mockReturnValue(true);
      return makePill({ store: 'psn', key: 'psn:1', name: 'G', troCur: 1, troTotal: 10, ...attrs });
    }
    const mouseout = (el, relatedTarget) =>
      el.dispatchEvent(new MouseEvent('mouseout', { bubbles: true, relatedTarget }));
    const mouseover = (el) => el.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));

    afterEach(() => {
      vi.useRealTimers();
    });

    it('stays open when the pointer moves from the pill into the popover', () => {
      vi.useFakeTimers();
      const pill = proPill();
      hover(pill);
      const pop = document.getElementById('trophyPop');
      mouseout(pill, pop);
      mouseover(pop);
      vi.advanceTimersByTime(500);
      expect(pop.hidden).toBe(false);
    });

    it('closes after the pointer leaves the popover', () => {
      vi.useFakeTimers();
      const pill = proPill();
      hover(pill);
      const pop = document.getElementById('trophyPop');
      mouseout(pill, pop);
      mouseover(pop);
      mouseout(pop.querySelector('[data-deep-sync]'), document.body);
      vi.advanceTimersByTime(500);
      expect(pop.hidden).toBe(true);
      expect(pill.getAttribute('aria-expanded')).toBe('false');
    });

    it('survives a gap crossing: leaving the pill then re-entering the popover within the grace period', () => {
      vi.useFakeTimers();
      const pill = proPill();
      hover(pill);
      const pop = document.getElementById('trophyPop');
      mouseout(pill, document.body);
      vi.advanceTimersByTime(60);
      expect(pop.hidden).toBe(false);
      mouseover(pop);
      vi.advanceTimersByTime(500);
      expect(pop.hidden).toBe(false);
    });

    it('stays open when moving from the popover back to the pill', () => {
      vi.useFakeTimers();
      const pill = proPill();
      hover(pill);
      const pop = document.getElementById('trophyPop');
      mouseout(pop, pill);
      mouseover(pill);
      vi.advanceTimersByTime(500);
      expect(pop.hidden).toBe(false);
    });

    it('marks above/below placement for the gap bridge', () => {
      const pill = proPill();
      hover(pill);
      const pop = document.getElementById('trophyPop');
      expect(
        pop.classList.contains('trophy-pop--above') !== pop.classList.contains('trophy-pop--below'),
      ).toBe(true);
    });

    it('closes on Escape and reports it was open', () => {
      const pill = makePill();
      hover(pill);
      const pop = document.getElementById('trophyPop');
      const bubbled = vi.fn();
      document.body.addEventListener('keydown', bubbled);
      pill.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(pop.hidden).toBe(true);
      expect(bubbled).not.toHaveBeenCalled();
      expect(hideTrophyPopover()).toBe(false);
    });

    it('hideTrophyPopover returns true when it closes an open popover', () => {
      hover(makePill());
      expect(hideTrophyPopover()).toBe(true);
      expect(document.getElementById('trophyPop').hidden).toBe(true);
    });

    it('closes on a pointerdown outside but not inside', () => {
      const pill = proPill();
      hover(pill);
      const pop = document.getElementById('trophyPop');
      pop.dispatchEvent(new Event('pointerdown', { bubbles: true }));
      expect(pop.hidden).toBe(false);
      document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }));
      expect(pop.hidden).toBe(true);
    });

    it('closes when the pill is removed from the DOM', async () => {
      const pill = makePill();
      hover(pill);
      const pop = document.getElementById('trophyPop');
      pill.remove();
      await new Promise((r) => setTimeout(r, 0));
      expect(pop.hidden).toBe(true);
    });

    it('closes after clicking Deep sync', () => {
      const pill = proPill();
      hover(pill);
      const pop = document.getElementById('trophyPop');
      pop.querySelector('[data-deep-sync]').click();
      expect(pop.hidden).toBe(true);
    });

    it('stays open when the pointer leaves while keyboard focus is inside the popover', () => {
      vi.useFakeTimers();
      const pill = proPill();
      hover(pill);
      const pop = document.getElementById('trophyPop');
      const btn = pop.querySelector('[data-deep-sync]');
      mouseout(pill, document.body);
      btn.focus();
      vi.advanceTimersByTime(500);
      expect(pop.hidden).toBe(false);

      mouseout(pop, document.body);
      vi.advanceTimersByTime(500);
      expect(pop.hidden).toBe(false);
      expect(document.activeElement).toBe(btn);

      const other = proPill({ key: 'psn:2' });
      hover(other);
      expect(pop.hidden).toBe(false);
      expect(document.activeElement).toBe(btn);

      window.dispatchEvent(new Event('scroll'));
      expect(pop.hidden).toBe(false);

      document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }));
      expect(pop.hidden).toBe(true);
    });

    it('closes when focus leaves both the pill and the popover', () => {
      const pill = proPill();
      pill.focus();
      const pop = document.getElementById('trophyPop');
      expect(pop.hidden).toBe(false);
      const btn = pop.querySelector('[data-deep-sync]');
      pill.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: btn }));
      expect(pop.hidden).toBe(false);
      btn.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: document.body }));
      expect(pop.hidden).toBe(true);
    });

    it('Tab from the pill moves focus into Deep sync; Shift+Tab returns', () => {
      const pill = proPill();
      pill.focus();
      const pop = document.getElementById('trophyPop');
      const btn = pop.querySelector('[data-deep-sync]');
      pill.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
      expect(document.activeElement).toBe(btn);
      btn.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }),
      );
      expect(document.activeElement).toBe(pill);
      expect(pop.hidden).toBe(false);
    });

    it('Tab from Deep sync closes the popover and hands focus back to the pill', () => {
      const pill = proPill();
      pill.focus();
      const pop = document.getElementById('trophyPop');
      const btn = pop.querySelector('[data-deep-sync]');
      btn.focus();
      btn.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
      expect(pop.hidden).toBe(true);
      expect(document.activeElement).toBe(pill);
    });
  });
});
