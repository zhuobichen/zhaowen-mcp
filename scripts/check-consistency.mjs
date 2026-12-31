#!/usr/bin/env node
/**
 * 三处服务清单的一致性检查：README 服务表 ↔ mcp-catalog.json ↔ 实际目录。
 *
 * 为什么需要它：2026-09-26 加了 hot-trending 和 bilibili 两个服务，catalog 更新了
 * 但 README 忘了改，两边差了 2 个。**漏更新不是能力问题，是没有检查** —— 这个脚本
 * 就是那个检查。加完服务跑一下，不一致会直接报出来。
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

function fromReadme() {
  const p = join(ROOT, "README.md");
  if (!existsSync(p)) return null;
  const text = readFileSync(p, "utf8");
  // 只认服务表里的行，避免匹配到正文里别处的链接。两种写法都收：
  //   | [`xxx/`](./xxx) | ...   本仓库服务，带目录链接
  //   | `xxx` | ...             外部服务，没有本地目录可链
  const names = new Set();
  for (const m of text.matchAll(/^\|\s*(?:\[`([a-z0-9-]+)\/`\]\(\.\/\1\)|`([a-z0-9-]+)`)/gim)) {
    const name = m[1] ?? m[2];
    if (names.has(name)) faults.push("README 重复条目 " + name);
    names.add(name);
  }
  return names;
}

const dirs = new Set(actualDirs());
const cat = fromCatalog();
const readme = fromReadme();

console.log("服务清单一致性检查");
console.log("  实际目录 : %d 个", dirs.size);
console.log("  catalog  : %s", cat ? `${cat.all.size} 个（其中外部 ${cat.external.size}）` : "(缺失)");
console.log("  README   : %s", readme ? readme.size + " 个" : "(缺失)");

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
if (readme) diff("catalog vs README", cat ? cat.all : dirs, readme, "catalog", "README");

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
