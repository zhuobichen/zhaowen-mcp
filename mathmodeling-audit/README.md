# mathmodeling-audit — 数学建模交付审计（MCP）

> 从 [MathModeling-Agent](https://github.com/zhuobichen/MathModeling-Agent) 重构而来：删掉多 Agent 编排层，
> 只留「审计判据 + 知识库检索」這兩類能力，以 MCP 工具形式给任意 Agent 用。

## 定位

解决一个问题：**论文里的每个数，凭什么是对的。**

不是"再读一遍"，是逐项对着独立权威来源核对。读完一遍能发现的错，人早发现了；
真正留下来的错，是"每一处单看都合理、两处放一起才矛盾"的那类 —— 只能靠机械比对抓。

## 工具（20 个）

### 审计类（三态：pass / fail / unknown）

| 工具 | 作用 |
|---|---|
| `audit_claims` | 论文关键数值 vs 权威值。`claims[{label, expect, authority?, match?, note?}]`，数值按**值**比较（`7.280` = `7.28`），带容差 |
| `scan_stale` | 陈旧数值残留：旧值仍出现在**非订正语境**。`pairs[{old, new, note?, allowed_patterns?}]`，订正叙述要用 `allowed_patterns` 放行 |
| `scan_orphan_numbers` | 孤立数值：论文里出现、但不在任何权威值清单里的数 |
| `verify_tables` | 结果提交表反算。7 种规则：`coverage` / `unique` / `row_bound` / `cross_ref` / `count` / `enum` / `sum_bound` |
| `audit_paper_structure` | 结构完整性：占位符残留、图注/表注与图号是否一致、编号重复、HTML 表格列数是否超出（计 `colspan`）；给 `docx_path` 时再比对 docx 里的表数量 |
| `validate_paper_format` | 走 `PaperValidator` 的格式体检（缺章节、标题不合规、图表/公式、引用一致性） |
| `paper_style_audit` | **成稿规范 28 项**：摘要字数/数字/关键词、数模骨架、图题在下表题在上、先引后图/表、图号表号连续、公式编号、符号表、拟合优度、模型对比、稳健性、分层结果、不确定度与条件覆盖、阈值来源与敏感性、防御性密度、AI 味特征（破折号/加粗/反转句） |
| `audit_paper` | 一把梭：claims + pairs + 结构，任一 FAIL 或**合法 UNKNOWN** 都会把 overall 压成非 pass |

> **`unknown` ≠ pass。** 没检查成（文件读不到、权威值缺、表名列名错）按不通过处理，fail-closed。
> 只有"本题本来就没有这张表"才允许 `allowed_skip`，且仍记为 unknown。

### 能力类（`{ok, ...}`）

| 工具 | 作用 |
|---|---|
| `normalize_paper` | 走 `PaperNormalizer` 规范化（标题、表格、题注、编号），**不写文件**，返回改动清单 |
| `extract_pdf_text` | 抽 PDF 文本层；扫描件/公式图不给假文本，如实报"没有文本层" |
| `export_paper` | 某个 `task_id` 的 `res.md` → docx/pdf。**前后对比 `res.md` 并在被改写时还原**（pandoc 会把表格换成 `[TABLE_n]` 占位符写回） |
| `run_python` | 本机 Jupyter 内核跑一段 Python；需 `MODELING_ALLOW_LOCAL_EXEC=1`，fail-closed |
| `search_papers` | OpenAlex 学术检索（标题/作者/年份/摘要） |
| `web_search` | Tavily 联网检索（直连 HTTP，不依赖项目内的 LLM 链路） |
| `search_knowledge` | 知识库**双链路**：`link=rag`（向量找片段）/ `wiki`（概念页找定义与关联）/ `all`（两者 + `linked_pages`） |
| `index_knowledge` | 建/重建知识库；`provider` 留空时按有没有 `DASHSCOPE_API_KEY` 自动选云端或本地 |

### Wiki 类

| 工具 | 作用 |
|---|---|
| `wiki_search` / `wiki_read` / `wiki_index` / `wiki_lint` | 概念页检索 / 读一页含出入链 / 列全部页 / 体检（死链、孤儿、空页、同名） |

`describe` 返回工具清单。

## 运行

```bash
uv sync                                     # 依赖见 pyproject.toml
python -m app.audit.server                  # stdio MCP
```

DSH 接入配置见旧仓库的 `dsh-bundle/`（配置-only bundle，`cwd` 必须是本目录）。

## 环境变量

| 变量 | 用途 |
|---|---|
| `MODELING_ALLOW_LOCAL_EXEC=1` | 允许 `run_python` 执行本地代码 |
| `DASHSCOPE_API_KEY` | 知识库走阿里云 `text-embedding-v3`；没有就用本地 hashing |
| `TAVILY_API_KEY` | `web_search` |
| `OPENALEX_API_KEY` | `search_papers`（匿名会 429 限流） |

## 已知边界（如实写）

1. **知识库数据不在本仓库。** `data/wiki`（197 方法页 + 6 案例页）与 `data/knowledge/kb.json`（1514 块向量，约 35MB）
   是本地资产，没进 git。没有它们，`search_knowledge` 仍可用（索引 `docs/` 与代码），但拿不到 wiki 内容。
2. **`export_paper` 依赖 pandoc**（`pypandoc-binary` 已在依赖里）。
3. **`run_python` 在本机 jupyter 起不来时会降级 subprocess**，返回值里 `backend_used` 写明用了哪条路；
   降级后拿不到 rich 输出与图片捕获。
4. **PDF 只抽文本层**，扫描件抽取为空会明确报错，不做多模态识别。
5. **审计工具给的是判据，不是"通过/不通过"的结论** —— 每条 FAIL 要能指到论文里的哪句话/表里的哪一行。

## 和旧项目的关系

旧 `MathModeling-Agent` 是"多 Agent 流水线应用"（解析→建模→编码→写作→评审→导出，约 7800 行编排层）。
重构后**编排层全部删除**：步骤顺序交给 Agent 自己决定，这里只提供判据与检索能力。
设计文档见旧仓库 `docs/审计与校验.md`（历史归档）。
