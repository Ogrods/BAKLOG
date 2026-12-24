// @vitest-environment node
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

/** UTF-8 bytes re-read as cp1252, e.g. "…" -> "â€¦", "·" -> "Â·", "é" -> "Ã©". */
const MOJIBAKE =
  /[ÂÃâ][\u0080-\u00BF\u0152\u0153\u0160\u0161\u0178\u017D\u017E\u02C6\u02DC\u2013\u2014\u2018-\u201E\u2020-\u2022\u2026\u2030\u2039\u203A\u20AC\u2122]/;

function listFiles(dir, ext) {
  return fs
    .readdirSync(path.join(root, dir), { withFileTypes: true })
    .filter((d) => d.isFile() && d.name.endsWith(ext))
    .map((d) => `${dir}/${d.name}`);
}

const SCAN_FILES = [
  'app.css',
  'index.html',
  ...listFiles('js', '.js'),
  ...listFiles('web', '.html'),
  ...listFiles('web', '.css'),
];

describe('source files are not double-encoded', () => {
  it.each(SCAN_FILES)('%s has no mojibake', (rel) => {
    const bad = fs
      .readFileSync(path.join(root, rel), 'utf8')
      .split(/\r?\n/)
      .map((line, i) => [i + 1, line])
      .filter(([, line]) => MOJIBAKE.test(line))
      .map(([n, line]) => `${n}: ${line.trim().slice(0, 80)}`);
    expect(bad).toEqual([]);
  });
});
