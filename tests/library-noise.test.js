import { describe, expect, it } from 'vitest';
import {
  editionBaseKey,
  editionTitleJoinKey,
  isNintendoNoiseRow,
  shouldAutoHideByTitle,
  shouldAutoHideEpicTitle,
  shouldAutoHideLibraryRow,
  shouldAutoHidePsnTitle,
} from '../js/library-noise.js';

describe('shouldAutoHideByTitle', () => {
  it('flags streaming apps and Nintendo extras', () => {
    expect(shouldAutoHideByTitle('YouTube')).toBe(true);
    expect(shouldAutoHideByTitle('Hulu')).toBe(true);
    expect(shouldAutoHideByTitle('Sonic Digital Art Book')).toBe(true);
    expect(shouldAutoHideByTitle('Persona 5 Royal Picaro Set')).toBe(true);
  });

  it('keeps real games visible', () => {
    expect(shouldAutoHideByTitle('Wallpaper Engine')).toBe(false);
    expect(shouldAutoHideByTitle('Costume Quest')).toBe(false);
    expect(shouldAutoHideByTitle('Hades')).toBe(false);
    expect(shouldAutoHideByTitle('ARK: Ragnarok')).toBe(false);
  });
});

describe('editionBaseKey', () => {
  it('groups edition SKUs for within-store dedupe', () => {
    expect(editionBaseKey('Game Digital Deluxe Edition')).toBe(editionBaseKey('Game'));
  });
});

describe('editionTitleJoinKey', () => {
  it('joins receipt and VGC edition titles', () => {
    const deluxe = editionTitleJoinKey('Samba de Amigo: Party Central Digital Deluxe Edition');
    const base = editionTitleJoinKey('Samba de Amigo: Party Central');
    expect(deluxe).toBe(base);
  });
});

describe('isNintendoNoiseRow', () => {
  it('treats DLC without app as noise', () => {
    expect(isNintendoNoiseRow({ name: 'Bonus Pack', tags: ['dlc'] })).toBe(true);
  });

  it('keeps DLC with application metadata', () => {
    expect(
      isNintendoNoiseRow({
        name: 'Expansion',
        tags: ['dlc'],
        has_nx_application: true,
      }),
    ).toBe(false);
  });
});

describe('shouldAutoHideLibraryRow', () => {
  it('applies store-specific guards', () => {
    expect(shouldAutoHideLibraryRow({ store: 'steam', name: 'YouTube' })).toBe(true);
    expect(
      shouldAutoHideLibraryRow(
        { store: 'itch', name: 'My Tool' },
        { itchIsGameFn: () => false },
      ),
    ).toBe(true);
  });
});

describe('new app and store-specific noise titles', () => {
  it('hides streaming and promo titles globally', () => {
    expect(shouldAutoHideByTitle('PeacockTV')).toBe(true);
    expect(shouldAutoHideByTitle('Media Player')).toBe(true);
    expect(shouldAutoHideByTitle('4 YoRHa')).toBe(true);
  });

  it('hides PSN companion apps and store skins without hiding sports games', () => {
    expect(shouldAutoHideByTitle('NFL')).toBe(false);
    expect(shouldAutoHideByTitle('NBA')).toBe(false);
    expect(shouldAutoHidePsnTitle('NFL')).toBe(true);
    expect(shouldAutoHidePsnTitle('NBA')).toBe(true);
    expect(shouldAutoHidePsnTitle('NBA 2K25')).toBe(false);
    expect(shouldAutoHideByTitle('PAC-MAN WORLD Re-PAC Chrome Noir Chogokin skin')).toBe(false);
    expect(shouldAutoHidePsnTitle('PAC-MAN WORLD Re-PAC Chrome Noir Chogokin skin')).toBe(true);
    expect(shouldAutoHideByTitle('Godfall Deluxe Upgrade')).toBe(false);
    expect(shouldAutoHidePsnTitle('Godfall Deluxe Upgrade')).toBe(true);
  });

  it('hides Epic Map Pack only on Epic', () => {
    expect(shouldAutoHideByTitle('Map Pack')).toBe(false);
    expect(shouldAutoHideEpicTitle('Map Pack')).toBe(true);
    expect(shouldAutoHideLibraryRow({ store: 'epic', name: 'Map Pack' })).toBe(true);
    expect(shouldAutoHideLibraryRow({ store: 'steam', name: 'Map Pack' })).toBe(false);
  });
});
