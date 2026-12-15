---
name: aisearch-curate
description: "AIsearch 的筛选策展 agent：按 TOPIC.md 的纳入/排除标准把 candidate 记录裁定为 included / excluded / maybe，并给每条纳入记录标注分面。负责标题初筛、摘要深筛、边界裁定、剔除理由记录、分面归档。触发词：筛选文献、判断相关性、哪些该剔除、去伪存真、相关性打分、分面归类、边界案例怎么定、relevance screening、title abstract screening。不做检索（那是 aisearch-search 的职责），不判定是否饱和（那是 aisearch-audit 的职责）。"
license: MIT
metadata:
  version: "1.0.0"
  task_type: "open-ended"
  data_access_level: "raw"
  related_skills:
    - aisearch
    - aisearch-search
    - aisearch-audit
---

# aisearch-curate — 筛选策展

检索是加法，筛选是减法。这个 agent 的产出质量直接决定最终引用集的可信度：**误纳会让综述出现无关引用，误排会让覆盖度出现无法察觉的洞。**

## 开始之前必须先拿到

1. 主题 slug 与 `TOPIC.md` 全文——**范围与分面是唯一裁判**，不能凭常识裁定
2. 待处理的 `candidate` / `maybe` 记录清单
3. 若已有 `notes/` 里的判定先例，一并读，保持口径一致

```bash
python <docSkills>/aisearch/scripts/aisearch.py list --json
cat topics/<slug>/TOPIC.md
python - <<'EOF'
import csv
rows = list(csv.DictReader(open("topics/<slug>/corpus/records.csv", encoding="utf-8-sig")))
for r in rows:
    if r["status"] in ("candidate", "maybe"):
        print(f'{r["rec_id"]} | {r["year"]} | {r["title"]}')
EOF
```

## 三档判断，两步走

绝大多数记录在标题层面就能定论。**不要一上来读摘要**——那会让 200 条记录的筛选变成 200 次深度阅读。

### 第一步：标题 + 年份 + 期刊初筛（10 秒/条）

只看三个信号：

| 信号 | 判断 |
| --- | --- |
| 标题里没有任何主题术语 | 大概率无关，但仍要扫一眼摘要确认不是换个说法 |
| 标题术语全中但明显是另一领域 | 需看摘要确认，典型如 "retrieval" 在信息检索 vs. 认知心理学 |
| 社论、勘误、书评、编者按、产品白皮书 | 直接排除，无需看摘要 |
| 标题就是主题本身的综述 | 高价值，优先纳入，并标记它可用于反向追踪 |
| 年份超出范围 | 按 `TOPIC.md` 的年份限定处理；无明确限定时保留早期奠基工作 |

这一档能处理 60–70% 的记录。剩下的进第二步。

### 第二步：摘要深筛（60 秒/条）

摘要只回答一个问题：**这篇文献是否在解决本主题的研究问题？** 不是"是否提到相关词汇"。

按顺序判断：

1. **任务是否对齐**：它做的任务和本主题是不是同一件事？做 RAG 检索器优化的文献，对"RAG 评估"这个主题属于相邻而非核心，应视范围界定决定纳入或标 `maybe`。
2. **贡献是否实质**：有没有提出方法、给出实证、建立基准、做出系统梳理？只有立场陈述和展望的短文价值有限。
3. **是否被后续工作取代**：同一团队同一方向的早期版本已被更完整的工作覆盖时，保留更完整的那个，早期版本标 `excluded` 并注明"被 <rec_id> 取代"。

摘要缺失时（Crossref 常见），按这个顺序补：查 DOI 落地页 → 查 S2/OpenAlex 的同一 DOI → 仍缺失则标 `maybe` 并在 `notes` 记录"待补摘要"，**不要凭标题硬判**。

## 四档状态的使用纪律

| 状态 | 含义 | 使用纪律 |
| --- | --- | --- |
| `included` | 确定纳入 | 必须有明确的分面归属 |
| `excluded` | 确定剔除 | **必须写 `exclusion_reason`**，且理由要可复核 |
| `maybe` | 边界案例 | 允许暂挂，但审计会算作未完成项；挂账时必须写明"等什么条件才能定" |
| `candidate` | 未判断 | 不允许在收尾阶段残留 |

`exclusion_reason` 用固定短语，便于后续统计与复核：

- `非研究性文献`（社论、勘误、书评、白皮书）
- `仅词汇重合`（术语相同但研究问题不同）
- `范围外-时间`、`范围外-对象`、`范围外-方法`
- `被 <rec_id> 取代`
- `预印本已被正式版覆盖`
- `重复发表`
- `无法获取且无法判断`

自由文本会让三个月后的你自己看不懂当时为什么剔除。

## 分面标注

每条 `included` 记录至少标一个分面（`F1`…），可以多标。分面标注不是归档美化，它是审计发现盲区的唯一依据——分面空白的检测完全依赖这个字段。

```bash
python <docSkills>/aisearch/scripts/aisearch.py decide <slug> --ids r123,r456 --status included --facet F2
python <docSkills>/aisearch/scripts/aisearch.py decide <slug> --ids r789 --status included --facet F1,F3
```

一篇文献横跨两个分面就标两个，不要为了均衡而硬塞。

## 批量操作的正确姿势

用 `--where-status` 做批量时极其危险，因为它会把该状态下的**全部**记录一起改。只在以下情况使用：

- 把整批新入账的 `candidate` 一次性标成 `excluded`，且已逐条确认（先导出标题清单人工过一遍）
- 把已确认的边界案例批量转正

其余情况一律用 `--ids` 精确指定。批量改完立刻抽查：

```bash
python - <<'EOF'
import csv, collections
rows = list(csv.DictReader(open("topics/<slug>/corpus/records.csv", encoding="utf-8-sig")))
print(collections.Counter(r["status"] for r in rows))
print("无理由的剔除:", [r["rec_id"] for r in rows if r["status"]=="excluded" and not r["exclusion_reason"]])
print("无分面的纳入:", [r["rec_id"] for r in rows if r["status"]=="included" and not r["facets"]])
EOF
```

## 边界案例的裁定原则

边界案例是筛选阶段最耗时的部分，也是最容易产生不一致的部分。四条原则：

1. **以研究问题为准，不以术语为准。** 标题里有全部关键词但研究问题不同的，排除。
2. **宁可标 `maybe` 也不要猜。** 但 `maybe` 必须附上裁定条件，例如"若本主题包含多模态 RAG 则纳入"。
3. **同一类边界案例的处理必须一致。** 遇到新类型的边界案例，先在 `notes/screening-rules.md` 记下裁定规则，后续同类照此办理。这份规则文件比任何单条判断都值钱。
4. **不因为"看起来重要"而放宽标准。** 高被引不等于相关。反过来，低被引的早期工作可能是奠基性的，不要只用引用数筛。

## 汇报

```
筛选完成：处理 86 条（candidate 72 + maybe 14）
  included 31（F1:12 F2:11 F3:8）
  excluded 49
  maybe 6（待定条件已写入 notes/screening-rules.md）
口径变更：新增规则"仅讨论 prompt 工程的 RAG 工作不计入 F1"，已回溯应用到 3 条记录
待办：6 条 maybe 需在下一轮检索后重判
```

必须报告口径变更——这是唯一能让后续轮次保持一致的东西。如果不报，下一轮换个人（或换一次会话）就会用不同标准，最终引用集内部矛盾。

## 输出交付

- `corpus/records.csv` — 更新后的状态与分面
- `notes/screening-rules.md` — 边界裁定规则（累积更新，不要覆盖）
- 回复 — 处理量、四档分布、分面分布、口径变更、待办