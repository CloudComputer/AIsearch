# 数据源手册

每个源都有系统性偏差。只用一种源，你的偏差就是那个源的偏差；用多种源并知道它们各自的偏，你才能说清「这批文献可能漏了什么」。

## 选源决策

```
主题在 CS/ML？        → OpenAlex + Semantic Scholar + arXiv + DBLP
主题在生医？          → OpenAlex + PubMed + Semantic Scholar + bioRxiv
主题在社科？          → OpenAlex + Crossref + SSRN(若有)
主题在中文语境？      → 上述 + CNKI/万方（人工导出）
需要最新进展？        → arXiv 必加
需要正式出版校准？    → Crossref 必加
```

最少两个源，推荐三个。**不要用 S2 + OpenAlex 就以为有两个源**——它们在 CS 领域的收录高度重叠，边际增量可能只有 10%。

## OpenAlex

全学科开放元数据，免费无 key，是目前最省事的主力源。

```
GET https://api.openalex.org/works
```

| 参数 | 用途 | 注意 |
| --- | --- | --- |
| `filter=title_and_abstract.search:<q>` | 标题+摘要检索 | **优先用这个**，精度远高于 `search` |
| `filter=title.search:<q>` | 仅标题 | 最精确，适合核心词 |
| `search=<q>` | 全文模糊 | 精度低，容易引入大量无关结果 |
| `filter=from_publication_date:2023-01-01` | 时间下界 | 格式 `YYYY-MM-DD` |
| `sort=cited_by_count:desc` | 按被引排序 | 建骨架轮用 |
| `sort=publication_date:desc` | 按时间排序 | 拓宽轮用 |
| `per-page=50` | 每页条数 | 上限 200，超过需分页 |
| `filter=cites:W123` | 前向追踪 | 参数是被引 work 的 OpenAlex ID |
| `filter=doi:<doi>` | 按 DOI 精确取 | 用于元数据补全 |
| `filter=is_oa:true` | 仅开放获取 | 需要 PDF 时用 |

三个坑：

1. **摘要是倒排索引**。`abstract_inverted_index` 是 `{词: [位置...]}` 的形式，必须还原成文本。`ingest` 已自动处理，手工查 API 时别忘了。
2. **`search` 参数不等于 Google**。它是全文模糊匹配，会把参考文献里的词也算进去，导致精度骤降。
3. **ID 有两种形态**。`https://openalex.org/W123` 与 `W123` 等价，但 `filter` 里要写后者。

## Semantic Scholar

CS 与生物医学强，有 TLDR 摘要（一句话总结），适合快速判断相关性。

```
GET https://api.semanticscholar.org/graph/v1/paper/search
```

| 参数 | 用途 |
| --- | --- |
| `query=<q>` | 检索式 |
| `fields=title,abstract,year,venue,externalIds,citationCount,openAccessPdf,authors,tldr` | 必须显式指定，否则只返回极少字段 |
| `limit=100` | 上限 100 |
| `year=2023-2026` | 年份范围 |
| `fieldsOfStudy=Computer Science` | 粗筛学科，减少跨领域噪声 |

三个坑：

1. **匿名限流很严**。无 key 时高频请求会返回 429，批量检索必须加 `sleep 1` 或申请 key。
2. **`fields` 必须显式写全**，漏写 `abstract` 就没有摘要——这是最常见的"为什么 S2 结果没摘要"的原因。
3. **`tldr` 是模型生成的**，不是作者原文。判断相关性可以用，引用时不能用。

## Crossref

DOI 权威源。元数据（作者、期刊、卷期页）最准，摘要覆盖率最低。

```
GET https://api.crossref.org/works
```

| 参数 | 用途 |
| --- | --- |
| `query.bibliographic=<title> <author> <year>` | **按题录回查**，补 DOI 的首选 |
| `query=<q>` | 通用检索 |
| `filter=from-pub-date:2023-01-01` | 时间下界 |
| `rows=50` | 每页条数 |
| `mailto=<email>` | 加入 polite pool，提速 |

三个坑：

1. **大量条目 `abstract` 为空**。Crossref 的摘要依赖出版商上传，很多出版商不传。
2. **`issued` 与 `published-print`、`published-online` 可能不一致**。取 `issued` 作为年份通常最稳。
3. **标题含 HTML 标签**。部分条目的 `title` 里有 `<i>`、`<sub>` 等标记，`ingest` 会自动剥离。

## arXiv

最新进展的唯一可靠来源，但**是预印本，未经同行评审**。

```
GET http://export.arxiv.org/api/query
```

| 参数 | 用途 |
| --- | --- |
| `search_query=all:<q>` | 全字段检索 |
| `search_query=ti:<q>` | 仅标题 |
| `search_query=abs:<q>` | 仅摘要 |
| `start=0&max_results=50` | 分页 |
| `sortBy=submittedDate&sortOrder=descending` | 按投稿时间排序 |

三个坑：

1. **返回 Atom XML 不是 JSON**。`ingest` 用 `--adapter arxiv` 或自动识别均可。
2. **ID 带版本号**。`2401.15884v2` 的 `v2` 要去掉才能与其他源匹配。
3. **必须标注预印本状态**。如果同一工作已正式发表，应保留正式版并剔除预印本（`exclusion_reason=预印本已被正式版覆盖`）。

## PubMed

生物医学权威源，需要两步：先 `esearch` 拿 PMID，再 `efetch` 取详情。

```
GET https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&term=<q>&retmax=50&retmode=json
GET https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id=<pmids>&retmode=xml
```

三个坑：

1. **不能一步拿全文**。`esearch` 只返回 PMID 列表，必须 `efetch` 才能拿标题摘要。
2. **纯关键词检索漏检多**。PubMed 的价值在 MeSH 主题词，用 `term=<q>[MeSH Terms]` 能显著提升召回。
3. **限流 3 请求/秒**（无 key）。批量必须限速，否则被封 IP。

## DBLP

CS 会议论文的权威目录。**没有摘要、没有被引数**，只用于确认会议版本存在。

```
GET https://dblp.org/search/publ/api?q=<q>&format=json&h=100
```

用途：当一篇文献只在 arXiv 出现时，用 DBLP 查它是否已在某会议正式发表。这能解决"预印本 vs 正式版"的判定。

## CNKI / 万方

中文文献的必需源，但**没有开放 API**。只能人工检索后导出（EndNote/BibTeX/CSV），再用 `ingest` 入账。

```bash
python scripts/aisearch.py ingest <slug> --from cnki_export.csv --round R05 --source cnki
```

注意事项：

- 中文文献的 DOI 覆盖率低，`--min-doi-ratio` 需要相应放宽
- 中文期刊的英文标题质量参差，跨源去重可能失败，需手工核对
- 学位论文不在多数英文库里，做中文主题时必须在 `notes/` 声明这一偏差

## 源的边际价值判断

每轮入账后看 `--show-dupes` 的输出：

| 重复率 | 判断 | 行动 |
| --- | --- | --- |
| < 30% | 高边际价值 | 保留该源，后续轮次继续用 |
| 30%–70% | 中等 | 保留，但可作为补充源而非主力 |
| > 70% | 低边际价值 | 换掉，或仅用于元数据校准（如 Crossref 补 DOI） |

这个判断比"多查几个源总没错"要有效得多——它让你知道哪个源真的在帮你拓宽，哪个只是在重复。

## 限流速查

| 源 | 无 key 限制 | 有 key |
| --- | --- | --- |
| OpenAlex | 10 req/s，建议加 `mailto` 进 polite pool | 100k/天 |
| Semantic Scholar | 约 1 req/s，易 429 | 1 req/s 稳定 |
| Crossref | 50 req/s，建议加 `mailto` | 同左 |
| arXiv | 3 req/s，两次请求间隔 ≥ 3s | 同左 |
| PubMed | 3 req/s | 10 req/s |