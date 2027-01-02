#!/usr/bin/env node
/**
 * 三处服务清单的一致性检查：README 服务表 ↔ mcp-catalog.json ↔ 实际目录。
 *
 * 为什么需要它：2026-09-26 加了 hot-trending 和 bilibili 两个服务，catalog 更新了
 * 但 README 忘了改，两边差了 2 个。**漏更新不是能力问题，是没有检查** —— 这个脚本
 * 就是那个检查。加完服务跑一下，不一致会直接报出来。
 *
 * 它查两件事：
 *   1) 三处清单是否一致（下面那套 diff）；
 *   2) README 的服务表在**渲染后**是否完整 —— 表体空行会终止 GFM 表格，被空行割断的
 *      后半段在 GitHub 上根本不是表格行。旧检查只按行首正则数名字，断表照样数得到，
 *      所以漏了 2026 年这次「主表被 2 个空行 + 1 个跨行单元格切成 4 段」的缺陷。
 *
 * 用法: node scripts/check-consistency.mjs   （退出码非 0 表示不一致）
 */
import { readFileSync, readdirSync, statSync, existsSync } from "node:fs";
import { join, dirname, basename, relative, resolve, isAbsolute } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");

// 不是 MCP 服务的顶层目录，扫描时排除
const NOT_SERVICES = new Set(["scripts", "node_modules", "docs", "dist"]);

function actualDirs() {
  return readdirSync(ROOT).filter((name) => {
    if (name.startsWith(".") || NOT_SERVICES.has(name)) return false;
    try {
      return statSync(join(ROOT, name)).isDirectory();
    } catch {
      return false;
    }
  });
}

// 外部服务可以有本地接入说明。声明了 path 的服务都需要纳入目录校验。
const faults = [];
function fromCatalog() {
  const p = join(ROOT, "mcp-catalog.json");
  if (!existsSync(p)) return null;
  const d = JSON.parse(readFileSync(p, "utf8"));
  if (!Array.isArray(d?.services)) throw new Error("catalog 缺少服务列表");
  const svc = d.services;
  const seenNames = new Set();
  const seenPaths = new Set();
  for (const row of svc) {
    if (typeof row?.name !== "string" || !row.name.trim()) throw new Error("服务名称为空");
    if (seenNames.has(row.name)) faults.push("catalog 重复名称 " + row.name);
    seenNames.add(row.name);
    if (row.external && !row.path) continue;
    const key = (row.path || row.name).replace(/\/+$/, "");
    // 目录就是这条服务的身份：name 必须等于目录基名，否则 {name:"foo",path:"bar/"}
    // 这种脱钩（含两者互换）也能过——三处各说各的，正是这个脚本要抓的东西。
    if (row.path && basename(key) !== row.name) {
      faults.push(`catalog 条目的 name 与 path 基名不一致：${row.name} → ${row.path}`);
    }
    if (seenPaths.has(key)) faults.push("catalog 重复目录 " + key);
    seenPaths.add(key);
  }
  return {
    all: new Set(svc.map((s) => s.name)),
    local: new Set(svc.filter((s) => !s.external || s.path).map((s) => (s.path || s.name).replace(/\/+$/, ""))),
    external: new Set(svc.filter((s) => s.external).map((s) => s.name)),
  };
}

// ---------- GFM 表格解析（只为「数表体里的条目」，不追求完整 GFM 实现） ----------
//
// 口径（改这个检查前先看这里）：
//   a) 只有「表头行 + 分隔行（|---|）」开头才算一张表。GFM 里空行会终止表格，
//      所以表格被空行切开后，后面那些不带表头的行在 GitHub 上渲染成段落，不是表格行。
//   b) 表体 = 表头/分隔行之后、到空行或下一个块级结构之前，**带首竖线**的那些行。
//      本仓库的表格行一律带首尾竖线，用首竖线当判据，正文里的零散竖线不算表格。
//   c) 夹在表体里、不带竖线的行也会报错：GFM 会把它当成表体的新一行，把上一行截断
//      （README 里那句 `**unknown 不等于 pass**…` 原来就跨了两行，正是这种）。
//   d) 条目名只从**表体行的首格**（条目列）取。正文、标题、代码块、以及描述格里
//      顺带提到的服务名都不计入 —— 否则 `hot-trending/README.md`、`54yyyu/zotero-mcp`
//      这类引用会被当成第二次出现。
//   e) 每个条目名在表体里必须**恰好出现 1 次**：0 次（被断表吞掉/漏写）和 ≥2 次（重复行）
//      都报错。
const DELIMITER_CELL = /^:?-+:?$/;

const isBlankLine = (line) => line.trim() === "";
const isRowLine = (line) => /^\s*\|/.test(line);

// 按未转义的竖线切单元格，去掉首尾竖线。
function splitCells(line) {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
  const cells = [];
  let cur = "";
  for (let i = 0; i < s.length; i++) {
    if (s[i] === "\\" && s[i + 1] === "|") { cur += "|"; i++; continue; }
    if (s[i] === "|") { cells.push(cur.trim()); cur = ""; continue; }
    cur += s[i];
  }
  cells.push(cur.trim());
  return cells;
}

function isDelimiterRow(line) {
  if (!line.includes("-")) return false;
  const cells = splitCells(line);
  return cells.length > 0 && cells.every((c) => DELIMITER_CELL.test(c));
}

function parseGfmTables(text) {
  const lines = text.split(/\r?\n/);
  const tables = [];   // { startLine, rows: [{ cells, line }] }
  const broken = [];   // 被空行割断的残段：行状行，但没有表头
  const stray = [];    // 夹在表体里、不带竖线的行
  let inFence = false;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^\s*(```|~~~)/.test(line)) { inFence = !inFence; continue; }
    if (inFence || !isRowLine(line)) continue;
    if (i + 1 < lines.length && isDelimiterRow(lines[i + 1])) {
      const table = { startLine: i + 1, rows: [] };
      let j = i + 2;
      for (; j < lines.length; j++) {
        const body = lines[j];
        if (isBlankLine(body)) break;
        if (isRowLine(body)) {
          table.rows.push({ cells: splitCells(body), line: j + 1 });
          continue;
        }
        stray.push({ line: j + 1, text: body });
      }
      tables.push(table);
      i = j - 1;
      continue;
    }
    broken.push({ line: i + 1, text: line });
  }
  return { tables, broken, stray };
}

// 表体首格 → 条目名。两种写法都收：
//   | [`xxx/`](./xxx) | ...   本仓库服务，带目录链接
//   | `xxx` | ...             外部服务，没有本地目录可链
function nameFromCell(cell) {
  const local = /^\[`([a-z0-9-]+)\/`\]\(\.\/\1\)$/.exec(cell);
  if (local) return local[1];
  const bare = /^`([a-z0-9-]+)`$/.exec(cell);
  return bare ? bare[1] : null;
}

function fromReadme(expected) {
  const p = join(ROOT, "README.md");
  if (!existsSync(p)) return null;
  const text = readFileSync(p, "utf8");
  const { tables, broken, stray } = parseGfmTables(text);

  const counts = new Map();
  let bodyRows = 0;
  for (const table of tables) {
    for (const row of table.rows) {
      bodyRows++;
      const name = nameFromCell(row.cells[0] ?? "");
      if (name) counts.set(name, (counts.get(name) ?? 0) + 1);
    }
  }

  for (const b of broken) {
    const cell = splitCells(b.text)[0] ?? "";
    faults.push(`README 第 ${b.line} 行是断开的表体（"${cell.slice(0, 40)}" 前没有表头，空行会终止 GFM 表格，这行在 GitHub 上不是表格行）`);
  }
  for (const s of stray) {
    faults.push(`README 第 ${s.line} 行夹在表体中却不带竖线（GFM 会把它并成新的一行，把上一行截断）`);
  }
  for (const [name, n] of counts) {
    if (n >= 2) faults.push(`README 表体里条目重复：${name} 出现 ${n} 次`);
  }
  if (expected) {
    for (const name of expected) {
      if (!counts.has(name)) faults.push(`README 表体里缺条目 ${name}（表体里 0 次）`);
    }
  }

  return { names: new Set(counts.keys()), tables: tables.length, bodyRows };
}

const dirs = new Set(actualDirs());
const cat = fromCatalog();
const readme = fromReadme(cat ? cat.all : null);

console.log("服务清单一致性检查");
console.log("  实际目录 : %d 个", dirs.size);
console.log("  catalog  : %s", cat ? `${cat.all.size} 个（其中外部 ${cat.external.size}）` : "(缺失)");
console.log("  README   : %s", readme ? `${readme.names.size} 个（${readme.tables} 张表 / 表体 ${readme.bodyRows} 行）` : "(缺失)");

if (!cat) faults.push("缺少 mcp-catalog.json");
if (!readme) faults.push("缺少 README.md");
for (const message of faults) console.error("✗ " + message);
let bad = faults.length;
const diff = (label, a, b, an, bn) => {
  const onlyA = [...a].filter((x) => !b.has(x));
  const onlyB = [...b].filter((x) => !a.has(x));
  if (onlyA.length) { console.log(`\n  ✗ ${label}: 只在${an}里有 → ${onlyA.join(", ")}`); bad++; }
  if (onlyB.length) { console.log(`\n  ✗ ${label}: 只在${bn}里有 → ${onlyB.join(", ")}`); bad++; }
};

if (cat) diff("目录 vs catalog(含本地说明)", dirs, cat.local, "目录", "catalog");
if (readme) diff("catalog vs README", cat ? cat.all : dirs, readme.names, "catalog", "README");

// 入口文件是否存在。用 catalog 里的 entrypoint 字段判断，别硬编码 index.ts ——
// 本仓库的入口并不统一：index.ts（多数）、src/index.ts（minimax-video-mcp）、scripts/ssh-ops.js（file-manager）、easy-log 则根本没有
// package.json（它是 SKILL + 脚本，不算标准 MCP 服务）。
if (cat) {
  const byDir = Object.fromEntries(
    (JSON.parse(readFileSync(join(ROOT, "mcp-catalog.json"), "utf8")).services ?? [])
      .map((s) => [(s.path || s.name).replace(/\/+$/, ""), s])
  );
  for (const d of dirs) {
    // External providers use a launch command, not a file in the local directory.
    if (!byDir[d] || byDir[d].external || byDir[d].status === "documentation-only") continue;
    const ep = byDir[d]?.entrypoint;
    if (typeof ep !== "string" || !ep.trim()) {
      console.error("✗ 本地服务缺少有效入口文件 " + d);
      bad++;
      continue;
    }
    // 入口必须落在服务目录内：`../README.md` 确实是个文件，但它是仓库的根文档，
    // 不是这个服务的入口。先判包含关系，再判存在性，两条错因分开报。
    const base = resolve(ROOT, d);
    const target = resolve(base, ep);
    const inside = relative(base, target);
    if (inside.startsWith("..") || isAbsolute(inside)) {
      console.error(`✗ 服务 ${d} 的入口文件超出服务目录：${ep}`);
      bad++;
      continue;
    }
    if (!statSync(target, { throwIfNoEntry: false })?.isFile()) {
      console.error("✗ 本地服务缺少有效入口文件 " + d);
      bad++;
    }
  }
}

console.log("");
if (bad) {
  console.log(`✗ 发现 ${bad} 处不一致 —— 加/删服务后记得同步 README 和 mcp-catalog.json`);
  process.exit(1);
}
console.log("✓ 三处一致");
