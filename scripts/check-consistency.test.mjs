import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync, copyFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

function check(t, kind) {
  const root = mkdtempSync(join(tmpdir(), 'inventory-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  mkdirSync(join(root, 'scripts'));
  const script = join(root, 'scripts', 'check.mjs');
  copyFileSync(new URL('./check-consistency.mjs', import.meta.url), script);
  mkdirSync(join(root, 'example'));
  const row = '| [`example/`](./example) | sample |\n';
  const service = { name: 'example', path: 'example/', status: 'active', entrypoint: 'index.ts' };
  const services = [service];
  if (kind === 'duplicate') services.push(service);
  if (kind === 'external') Object.assign(service, { external: true, entrypoint: 'external provider' });
  if (kind === 'docs') Object.assign(service, { status: 'documentation-only', entrypoint: null });
  if (kind !== 'no-readme') writeFileSync(join(root, 'README.md'), kind === 'twice' ? row + row : row);
  if (kind !== 'no-catalog') writeFileSync(join(root, 'mcp-catalog.json'), JSON.stringify({ services }));
  if (kind !== 'missing-entry') writeFileSync(join(root, 'example', 'index.ts'), '');
  return spawnSync(process.execPath, [script], { cwd: root, encoding: 'utf8' });
}

for (const kind of ['no-readme', 'no-catalog', 'missing-entry', 'duplicate', 'twice']) {
  test('does not report consistency for ' + kind, t => {
    const result = check(t, kind);
    assert.equal(result.status, 1, result.stdout);
    assert.doesNotMatch(result.stdout, /✓ 三处一致/);
  });
}

for (const kind of ['active', 'external', 'docs']) {
  test('supports ' + kind, t => {
    const result = check(t, kind);
    assert.equal(result.status, 0, result.stdout);
  });
}
