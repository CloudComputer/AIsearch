---
name: aisearch
description: "AIsearch 主题研究工作区总入口。以一个子文件夹承载一个主题研究，通过多轮文献检索把该主题的相关文献尽可能完整地收集、去重、筛选、审计并导出。触发词：AIsearch、主题研究、新建主题、给这个主题搜集文献、把某主题的文献找全、文献检索、literature search、文献收集、补充文献、检索轮次、覆盖度审计、饱和度、导出参考文献、bib、ris、topics 目录、subfolder per topic。任何涉及本工作区 topics/ 下某个主题文件夹的检索、补全、审计、导出任务都应先用本 skill 判定阶段，再分派给 aisearch-search / aisearch-curate / aisearch-audit。"
license: MIT
metadata:
  version: "1.0.0"
  author: "AIsearch workspace"
  task_type: "open-ended"
  data_access_level: "raw"
  related_skills:
    - aisearch-search
    - aisearch-curate
    - aisearch-audit
---

# AIsearch — 主题研究工作区

AIsearch 用**文件系统**管理研究：一个主题 = `topics/` 下的一个子文件夹，文件夹里装着它的研究问题、检索式、原始快照、记录表、笔记和报告。检索的目标不是"搜到几篇能交差的文章"，而是**把该主题的相关文献收敛到一个可审计的完整集合**，并且知道自己在哪一块还没搜干净。

## 核心约定（不可协商）

1. **一个主题一个文件夹。** 主题之间不共享记录表。跨主题的文献重复是有意义的信息，不要强行去重。
2. **`corpus/records.csv` 是唯一真源。** 任何清单、报告、bib 都从它派生。禁止在别处维护第二份文献列表。
3. **每轮检索都落盘。** 查询式写入 `queries/Rxx.md`，原始响应快照进 `sources/`，规范化结果进 `records.csv`。能复现才算检索过。
4. **先定范围，再开搜。** `TOPIC.md` 里的包含/排除标准没写清就开始检索，后期筛选会变成一场没有裁判的争论。
5. **饱和靠证据判定，不靠感觉。** 连续两轮新增 ≈ 0、且分面无空白，才允许把状态推到 `saturated`。
6. **不虚构文献。** 所有记录的标题、作者、年份、DOI 必须来自数据源响应。宁可标 `candidate` 待人工确认，也不要补全一个"看起来对"的 DOI。

## 主题文件夹结构

```
topics/<slug>/
├── TOPIC.md              # 研究问题、范围、分面、检索词、数据源 —— 该主题的唯一配置
├── queries/              # 每轮的检索式，R01.md R02.md ...
│   └── R01.md
├── corpus/
│   └── records.csv       # 记录表（唯一真源）
├── sources/              # 原始响应快照（可追溯、可重放）
├── notes/                # 精读笔记、判断依据、争议点
├── reports/              # 审计报告
└── exports/              # bib / ris / csv / md 成品
```

`records.csv` 的列定义见 `references/record-schema.md`。摘要字段保留原文而非自己改写，因为后续判断相关性时它是主要证据。

## 工作流

```
0 立项      → 1 检索      → 2 筛选      → 3 审计      → 4 补漏      → 5 收敛
  init        search        curate        audit         search        export
              ↑                            │
              └──────── 未饱和则回填 ───────┘
```

### 0 · 立项

先把问题问清楚，再谈搜索。

```bash
python scripts/aisearch.py init <slug> --title "主题中文名"
```

然后填写 `TOPIC.md`。四个字段决定后续一切：

- **研究问题**：这个主题要回答什么。检索式从这里长出来。
- **范围**：包含标准 / 排除标准 / 边界案例。排除标准必须是可判定的（"非研究性文献"可判定，"质量不高"不可判定）。
- **分面**：这个主题不可省略的几个切面，编号 F1、F2、F3…。审计按分面统计，空白分面就是结构性盲区。不要超过 6 个，超过说明主题太宽，该拆。
- **检索词**：核心词、同义词/缩写/旧称、方法词、相邻领域词、排除词。同义词组是召回率的主要来源，一定要认真列。

分面示例：做"RAG 检索增强生成"，分面可以是 `F1 检索器设计 / F2 生成与融合 / F3 评估与忠实性 / F4 应用与部署`。

### 1 · 检索

每个主题至少 3 轮，单一数据源不算完成。分派给 `aisearch-search`。

```bash
# 每轮：查询式存 queries/R01.md，原始响应存临时 JSON，再入账
python scripts/aisearch.py ingest <slug> --from raw.json --round R01 --source openalex --snapshot
```

各轮次的分工参考（细节见 `aisearch-search`）：

| 轮次 | 目的 | 手段 |
| --- | --- | --- |
| R01 | 骨架 | 核心词 × 主力源（OpenAlex + S2），拿到领域主干与高频被引 |
| R02 | 拓宽 | 同义词/旧称/相邻领域 × 换源（Crossref + arXiv/PubMed） |
| R03 | 补漏 | 分面无空白检查 → 针对空白分面定向查询；引用追踪（前向/后向） |
| R04+ | 收敛验证 | 换语言、换术语体系、查综述的参考文献表；新增应趋近 0 |

每轮结束必须记录：命中总数、入账数、新入账数、新增分面覆盖。没有这四个数，就无法判断是否饱和。

### 2 · 筛选

分派给 `aisearch-curate`。原则是**先看标题年份，再看摘要，最后才看全文**，绝大多数记录在前两步就该有结论。

```bash
python scripts/aisearch.py decide <slug> --where-status candidate --status excluded --reason "与主题仅词汇重合"
python scripts/aisearch.py decide <slug> --ids r123,r456 --status included --facet F2
```

四档状态：`candidate`（未判断）、`included`（纳入）、`excluded`（剔除，必须有原因）、`maybe`（边界，等覆盖度够了再定）。`maybe` 不能长期挂账，审计会把它算作未完成项。

### 3 · 审计

```bash
python scripts/aisearch.py audit <slug> --min-included 30 --min-rounds 3
```

审计给出 PASS / WARN / FAIL 与可执行的下一步。它检查的是**结构性完整度**，不是文献质量：

- 轮次与饱和度（最近两轮新增是否已趋 0）
- 数据源多样性（单一源占比 >80% 会告警）
- 元数据完整度（DOI、摘要、年份覆盖率）
- 分面覆盖（哪个分面一篇纳入文献都没有）
- 待办积压（多少 `candidate` / `maybe` 没处理）
- 年份分布与近年占比

详细判定标准与阈值含义见 `aisearch-audit/references/gates.md`。

### 4 · 补漏

审计出现 GAP 就回到检索，针对空白分面设计新查询，而不是把同样的查询再跑一遍。同一检索式跑第二遍不产生新结果，只消耗配额。

### 5 · 收敛

```bash
python scripts/aisearch.py status <slug> --set saturated
python scripts/aisearch.py export <slug> --format bib
```

导出前确认：`candidate` 与 `maybe` 已清零、审计通过、`notes/` 里记下了残余风险（例如"中文文献仅覆盖 CNKI 摘要，可能遗漏部分学位论文"）。

## 分派规则

| 用户意图 | 分派 | 说明 |
| --- | --- | --- |
| 新建主题、定义范围 | 本 skill 直接做 | 先写 `TOPIC.md` |
| 搜集/补充某个主题的文献 | `aisearch-search` | 需要知道当前轮次与已覆盖分面 |
| 判断相关性、剔除无关、归分面 | `aisearch-curate` | 把 `TOPIC.md` 的范围与分面一起传过去 |
| 够不够全、还差什么、能不能收尾 | `aisearch-audit` | 让它跑脚本并解读报告 |
| 导出参考文献、生成清单 | 本 skill 直接做 | `export` 后检查条数与格式 |

分派时必须传递：主题 slug、`TOPIC.md` 全文、当前 `records.csv` 规模与状态分布。子 agent 拿不到这些上下文就会重复检索或漏掉已有记录。

## 状态机

`scoping` → `searching` → `screening` → `saturated` → `closed`

- 只有审计通过才允许进入 `saturated`。
- `closed` 表示该项目告一段落，之后新增文献走 `R99` 增量轮，不破坏已归档的引用集。

## 常见错误

| 症状 | 原因 | 处理 |
| --- | --- | --- |
| 记录表 500+ 条但纳入只有 20 条 | 检索式过宽，缺少限定词 | 收紧核心词，加排除词，重跑受影响的轮次 |
| 反复检索仍无新结果 | 检索式没变 | 换数据源、换语言、改走引用追踪，而不是重复原查询 |
| 分面 F3 长期为 0 | 该分面在数据源里没有对应术语 | 换用该分面的原生术语，或确认它是否真的属于本主题 |
| 同一篇文献多条记录 | DOI 缺失导致去重失败 | `ingest` 的模糊去重已覆盖标题+年份，仍漏则手工标 `duplicate_of` |
| 审计永远 WARN | `maybe` 积压未处理 | 补齐裁定，边界案例是审计最常见的卡点 |

## 语言与呈现

工作产物（`TOPIC.md`、报告、笔记）用中文；检索式用英文（数据源以英文为主，中文主题需同时给出英文对应术语）；文献标题保留原文，不做翻译。

## 参考文件

按需读取，不要一次性全读：

- `references/record-schema.md` — `records.csv` 每一列的含义与填写规则
- `references/search-strategy.md` — 检索式构造、同义词扩展、引用追踪的具体做法
- `references/sources.md` — 各数据源的 API 端点、字段差异、限流与坑
- `references/gates.md` — 审计闸门的判定标准
- `references/agent-landscape.md` — 同类工作（STORM / PaperQA2 / AutoSurvey / SurveyForge / SurveyX 等）的做法与本方案的取舍