import { describe, it, expect, beforeEach } from 'vitest';
import { state } from '../js/state.js';
import { updateBulkBar } from '../js/table-bulk.js';

describe('updateBulkBar add-to-list menu reset', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <div id="bulkBar" class="hidden">
        <span id="bulkCount"></span>
        <div id="bulkStatusButtons"></div>
        <button id="bulkAddToListBtn" aria-expanded="true"></button>
        <div id="bulkAddToListMenu"></div>
      </div>`;
    state.selectedKeys = new Set();
    state.activeView = 'library';
  });

  it('closes the add-to-list menu when the selection empties and the bar hides', () => {
    updateBulkBar();
    expect(document.getElementById('bulkBar').classList.contains('hidden')).toBe(true);
    expect(document.getElementById('bulkAddToListMenu').classList.contains('hidden')).toBe(true);
    expect(document.getElementById('bulkAddToListBtn').getAttribute('aria-expanded')).toBe('false');
  });

  it('leaves the menu alone while the bar is visible', () => {
    state.selectedKeys = new Set(['a']);
    updateBulkBar();
    expect(document.getElementById('bulkBar').classList.contains('hidden')).toBe(false);
    expect(document.getElementById('bulkAddToListMenu').classList.contains('hidden')).toBe(false);
  });
});
