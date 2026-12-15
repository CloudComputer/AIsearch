# docSkills — AIsearch 主题研究技能包

这套技能让 AIsearch 用**文件系统**管理研究：一个主题 = `topics/` 下的一个子文件夹，文件夹里装着它的研究问题、检索式、原始快照、记录表、笔记与报告。检索的目标不是"搜到几篇能交差的文章"，而是**把该主题的相关文献收敛到一个可审计的完整集合**。

## 目录

```
docSkills/
├── README.md                    # 本文件
├── aisearch/                    # 总入口：工作区约定 + 流程编排
│   ├── SKILL.md
│   ├── scripts/aisearch.py      # 确定性内核（零依赖）
│   ├── assets/TOPIC.template.md # 新主题模板
│   └── references/
│       ├── record-schema.md     # records.csv 列定义
│       ├── search-strategy.md   # 检索式构造、轮次设计
│       ├── sources.md           # 各数据源 API 与坑
│       ├── gates.md             # 审计阈值与判定
│       └── agent-landscape.md   # 同类系统调研
├── aisearch-search/             # 检索执行 agent
│   ├── SKILL.md
│   └── references/{sources,query-syntax}.md
├── aisearch-curate/             # 筛选策展 agent
│   └── SKILL.md
└── aisearch-audit/              # 覆盖度审计 agent
    ├── SKILL.md
    └── references/gates.md
```

## 安装

三个 skill 都依赖 `aisearch/scripts/aisearch.py`。装到 WorkBuddy 时保持相对位置，否则子 skill 找不到脚本。

```bash
# 方式一：整体复制到用户级 skills（跨项目可用）
cp -r docSkills/aisearch* ~/.workbuddy/skills/

# 方式二：项目级（仅本工作区可用）
cp -r docSkills/aisearch* .workbuddy/skills/
```

`aisearch.py` 只用标准库，Python 3.9+ 即可运行，无需 `pip install`。

## 五分钟上手

```bash
S="python docSkills/aisearch/scripts/aisearch.py"

# 1. 立项
$S init rag-survey --title "RAG 检索增强生成"
#    然后填 topics/rag-survey/TOPIC.md：研究问题、范围、分面、检索词

# 2. 检索（原始响应先落盘）
curl -s "https://api.openalex.org/works?filter=title_and_abstract.search:retrieval%20augmented%20generation&sort=cited_by_count:desc&per-page=50" -o /tmp/o.json
$S ingest rag-survey --from /tmp/o.json --round R01 --source openalex --snapshot

# 3. 筛选
$S decide rag-survey --where-status candidate --status included --facet F1

# 4. 审计
$S audit rag-survey --min-included 30 --min-rounds 3

# 5. 收尾
$S status rag-survey --set saturated
$S export rag-survey --format bib
```

## 工作区布局

```
<workspace>/
├── docSkills/                    # 本技能包
└── topics/                       # 主题研究（脚本自动创建）
    ├── rag-survey/
    │   ├── TOPIC.md              # 研究问题、范围、分面、检索词
    │   ├── queries/R01.md ...    # 每轮检索式与结果
    │   ├── corpus/records.csv    # 记录表（唯一真源）
    │   ├── sources/              # 原始响应快照
    │   ├── notes/                # 精读笔记、裁定规则、残余风险
    │   ├── reports/              # 审计报告 JSON
    │   └── exports/              # bib / ris / csv / md
    └── another-topic/
```

脚本默认把工作区根目录推断为「包含 `docSkills/` 的那一层」。也可显式指定：

```bash
$S --root /path/to/workspace list
# 或
export AISEARCH_ROOT=/path/to/workspace
```

## 命令速查

| 命令 | 作用 |
| --- | --- |
| `init <slug> --title "<名>"` | 建立主题骨架 + 从模板生成 TOPIC.md |
| `list [--json]` | 列出所有主题及规模 |
| `doctor [slug]` | 校验目录结构、TOPIC.md 完整性、状态合法性 |
| `ingest <slug> --from <file> --round R01` | 规范化入账 + 四级去重 + 元数据合并 |
| `decide <slug> --ids ... / --where-status ...` | 写入筛选结论与分面 |
| `audit <slug> [--json]` | 覆盖度与饱和度审计 |
| `export <slug> --format bib\|ris\|csv\|md` | 导出引用文件 |
| `status <slug> --set <状态>` | 修改主题状态 |

`ingest` 支持 `--adapter auto|openalex|crossref|semanticscholar|arxiv|pubmed|generic`，自动识别 JSON 与 Atom/PubMed XML。

## 设计取舍

**为什么用文件系统而不是数据库。** 主题是可读、可 diff、可提交到 git 的目录。协作者能直接看 `TOPIC.md` 理解范围，能看 `queries/R02.md` 复现检索，能看 `records.csv` 核对每一条判断。数据库做不到这一点。

**为什么把判断留给 agent、把账本留给脚本。** "这篇文献是否相关"需要领域判断，脚本无能为力；但"哪些记录还没有引用理由""哪个分面一篇都没有""最近两轮新增多少"是纯机械计算，交给 LLM 只会引入不确定性。分工边界清晰，两边都可验证。

**为什么强调饱和而非数量。** 500 条记录可能全部挤在一个分面，这是失败而非成功。饱和是唯一能证明"再搜也没有新东西"的信号，而且必须配合策略穷尽才有意义。

**为什么不做到全文。** 取 PDF 全文涉及版权、可达性、解析成本，且对"是否相关"的判断边际收益有限。摘要不足以判断时再取全文，是更经济的顺序。深度全文核查可转 `deep-research` 或 PaperQA2 那类工具。

## 与其他技能的关系

| 需求 | 用什么 |
| --- | --- |
| 把某主题的文献**收集全**并审计 | 本技能包 |
| 在已有文献库上做**深度问答** | PaperQA2 |
| 从研究问题一路写到**成稿** | `deep-research` / `academic-pipeline` |
| 对已收集文献做**系统综述 + PRISMA** | `deep-research` 的 systematic-review 模式 |
| 文献的**全文精读与卡片化** | 建议在 `notes/` 里手工积累，或用 `nature-paper-card` |

本技能包**不生成**综述正文。它产出的是可继续使用的结构化文献集，供上面这些下游任务消费。

## 同类系统调研摘要

详见 `aisearch/references/agent-landscape.md`。要点：

- **STORM / Co-STORM**（Stanford）：多视角提问扩展检索方向，值得抄的是"换视角"而非"换关键词"
- **PaperQA2**（FutureHouse）：元数据多源冗余补全 + 撤稿检查，`ingest` 的合并逻辑来自这里
- **AutoSurvey / SurveyForge / SurveyX**：按结构单元（小节/属性）检查覆盖度的思路，对应本方案的「分面」，SurveyX 消融显示这一项对引文质量贡献最大
- **PRISMA**：检索可复现的学术标准，对应 `queries/` + `sources/` + `exclusion_reason` 三件套

这些系统都以"成文"为目标，没有一个把"主题级的穷尽收集 + 可审计完整度判定"作为一等目标。本技能包补的就是这个空位。