import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync, copyFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptPath = fileURLToPath(new URL('./check-consistency.mjs', import.meta.url));

// README 里的服务表。写成「表头 + 分隔行 + 表体」，因为新检查要求表格在 GFM 下真的成立：
// 没有分隔行的「行」在 GitHub 上根本不算表格，按行数数名字的旧检查看不出来。
function table(rows) {
  return ['| 目录 | 服务 |', '|------|------|', ...rows].join('\n') + '\n';
}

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
  let rows = ['| [`example/`](./example) | sample |'];

  if (kind === 'duplicate') services.push(service);
  if (kind === 'external') Object.assign(service, { external: true, entrypoint: 'external provider' });
  if (kind === 'docs') Object.assign(service, { status: 'documentation-only', entrypoint: null });
  // name 与 path 基名脱钩的两个方向。目录 / catalog / README 三处仍然自洽，
  // 只有新加的 name↔path 校验拦得住，旧脚本在这两种输入上都报「✓ 三处一致」。
  if (kind === 'name-path') Object.assign(service, { name: 'renamed' });
  if (kind === 'path-name') { service.path = 'renamed/'; dirs = ['renamed']; }
  if (kind === 'entrypoint-escape') service.entrypoint = '../README.md';
  if (kind === 'name-path') rows = ['| `renamed` | sample |'];
  if (kind === 'path-name') rows = ['| `example` | sample |'];

  // 表格结构相关的三种坏法（旧检查在这三种上都会报「✓ 三处一致」）：
  //   broken-table ：表体被空行隔断 —— GFM 空行终止表格，后一段在 GitHub 上不是表格行
  //   duplicate-row：同一个条目在表体里出现两次
  //   stray-line   ：表体里混进不带竖线的行，GFM 会把它并成新的一行、把上一行截断
  if (kind === 'broken-table') rows = [rows[0], '', rows[0]];
  if (kind === 'duplicate-row') rows = [rows[0], rows[0]];
  if (kind === 'stray-line') rows = [rows[0], '**unknown 不等于 pass**（fail-closed） |'];

  for (const dir of dirs) {
    mkdirSync(join(root, dir));
    writeFileSync(join(root, dir, 'index.ts'), '');
  }
  if (kind === 'missing-entry') rmSync(join(root, dirs[0], 'index.ts'));
  if (kind !== 'no-readme') writeFileSync(join(root, 'README.md'), table(kind === 'twice' ? [...rows, ...rows] : rows));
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

// 渲染口径的三条：断表 / 表体重复 / 表体里夹正文。旧检查（只按行首正则数名字）
// 在这三种输入上都报「✓ 三处一致」—— 2026 年主表被空行切成碎片的缺陷就是这么漏掉的。
test('rejects a table broken by a blank line (GFM ends the table there)', t => {
  const result = check(t, 'broken-table');
  assert.equal(result.status, 1, result.stdout);
  assert.match(result.stderr, /断开的表体/);
});

test('rejects an entry that appears twice in the table body', t => {
  const result = check(t, 'duplicate-row');
  assert.equal(result.status, 1, result.stdout);
  assert.match(result.stderr, /表体里条目重复：example 出现 2 次/);
});

test('rejects a body row cut in half by a line without pipes', t => {
  const result = check(t, 'stray-line');
  assert.equal(result.status, 1, result.stdout);
  assert.match(result.stderr, /夹在表体中却不带竖线/);
});

test('accepts a well-formed table and counts every entry once', t => {
  const result = check(t, 'active');
  assert.equal(result.status, 0, result.stdout + result.stderr);
  assert.match(result.stdout, /README   : 1 个（1 张表 \/ 表体 1 行）/);
});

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
