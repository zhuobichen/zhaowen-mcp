import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync, copyFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptPath = fileURLToPath(new URL('./check-consistency.mjs', import.meta.url));

// 一个最小仓库：README 写 `row`，catalog 写 `service`，`dirs` 里的每个目录都带
// index.ts。每种 kind 只动其中一处，所以失败原因就是名字说的那个原因。
function check(t, kind) {
  const root = mkdtempSync(join(tmpdir(), 'inventory-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  mkdirSync(join(root, 'scripts'));
  const script = join(root, 'scripts', 'check.mjs');
  copyFileSync(scriptPath, script);

  const service = { name: 'example', path: 'example/', status: 'active', entrypoint: 'index.ts' };
  const services = [service];
  let dirs = ['example'];
  let row = '| [`example/`](./example) | sample |\n';

  if (kind === 'duplicate') services.push(service);
  if (kind === 'external') Object.assign(service, { external: true, entrypoint: 'external provider' });
  if (kind === 'docs') Object.assign(service, { status: 'documentation-only', entrypoint: null });
  // name 与 path 基名脱钩的两个方向。目录 / catalog / README 三处仍然自洽，
  // 只有新加的 name↔path 校验拦得住，旧脚本在这两种输入上都报「✓ 三处一致」。
  if (kind === 'name-path') Object.assign(service, { name: 'renamed' });
  if (kind === 'path-name') { service.path = 'renamed/'; dirs = ['renamed']; }
  if (kind === 'entrypoint-escape') service.entrypoint = '../README.md';
  if (kind === 'name-path') row = '| `renamed` | sample |\n';
  if (kind === 'path-name') row = '| `example` | sample |\n';

  for (const dir of dirs) {
    mkdirSync(join(root, dir));
    writeFileSync(join(root, dir, 'index.ts'), '');
  }
  if (kind === 'missing-entry') rmSync(join(root, dirs[0], 'index.ts'));
  if (kind !== 'no-readme') writeFileSync(join(root, 'README.md'), kind === 'twice' ? row + row : row);
  if (kind !== 'no-catalog') writeFileSync(join(root, 'mcp-catalog.json'), JSON.stringify({ services }));
  return spawnSync(process.execPath, [script], { cwd: root, encoding: 'utf8' });
}

for (const kind of ['no-readme', 'no-catalog', 'missing-entry', 'duplicate', 'twice']) {
  test('does not report consistency for ' + kind, t => {
    const result = check(t, kind);
    assert.equal(result.status, 1, result.stdout);
    assert.doesNotMatch(result.stdout, /✓ 三处一致/);
  });
}

for (const kind of ['name-path', 'path-name']) {
  test('rejects a catalog row whose name is not its path basename (' + kind + ')', t => {
    const result = check(t, kind);
    assert.equal(result.status, 1, result.stderr);
    assert.match(result.stderr, /name 与 path 基名不一致/);
  });
}

test('rejects an entrypoint that escapes the service directory', t => {
  const result = check(t, 'entrypoint-escape');
  assert.equal(result.status, 1, result.stderr);
  assert.match(result.stderr, /入口文件超出服务目录/);
});

for (const kind of ['active', 'external', 'docs']) {
  test('supports ' + kind, t => {
    const result = check(t, kind);
    assert.equal(result.status, 0, result.stdout);
  });
}

// 新校验不能把现在合法的条目判成错的：真仓库必须仍然是 exit 0。
test('the real inventory still reports consistency', () => {
  const result = spawnSync(process.execPath, [scriptPath], {
    cwd: fileURLToPath(new URL('..', import.meta.url)),
    encoding: 'utf8',
  });
  assert.equal(result.status, 0, result.stdout + result.stderr);
  assert.match(result.stdout, /✓ 三处一致/);
});
