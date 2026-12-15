# 各数据源的查询语法

同一个查询意图，在不同源的语法差异极大。写错语法的典型后果不是报错，而是**静默返回大量无关结果**——这比报错更危险。

## OpenAlex

OpenAlex 不用布尔语法，用 filter 组合。

```
# 标题+摘要检索（最常用）
filter=title_and_abstract.search:retrieval augmented generation

# 多词短语需要 URL 编码，空格 → %20
filter=title_and_abstract.search:retrieval%20augmented%20generation

# 多个条件用逗号（AND 关系）
filter=title_and_abstract.search:retrieval,from_publication_date:2023-01-01,is_oa:true

# 仅标题
filter=title.search:retrieval augmented

# 排除某词（无原生 NOT，需在客户端过滤）
filter=title_and_abstract.search:retrieval
# 再在本地剔除 title 含 "memory" 的条目
```

| 想要 | 写法 |
| --- | --- |
| OR 关系 | 不支持在 `filter` 内做 OR；需拆成多个请求 |
| 短语精确匹配 | `title.search:"retrieval augmented generation"`（加引号） |
| 时间范围 | `from_publication_date:2020-01-01,to_publication_date:2024-12-31` |
| 按被引排序 | `sort=cited_by_count:desc` |
| 按时间排序 | `sort=publication_date:desc` |

**最常见的错误**：把 OpenAlex 的 `search=<q>` 当 Google 用。它是全文匹配，会把参考文献里的词也算进去，精度极低。

## Semantic Scholar

```
GET /graph/v1/paper/search?query=retrieval+augmented+generation
    &fields=title,abstract,year,venue,externalIds,citationCount,openAccessPdf,authors,tldr
    &limit=100&year=2023-2026&fieldsOfStudy=Computer%20Science
```

| 想要 | 写法 |
| --- | --- |
| 短语 | `query="retrieval augmented generation"` |
| 年份范围 | `year=2020-2024` 或 `year=2024` |
| 学科粗筛 | `fieldsOfStudy=Computer Science,Medicine` |
| 按被引排序 | 不支持服务端排序，需本地排 `citationCount` |

**最常见的错误**：`fields` 漏写 `abstract`。S2 默认只返回 `paperId` 和 `title`，不写全字段就没有摘要。

## Crossref

```
GET /works?query.bibliographic=retrieval+augmented+generation+lewis+2020
    &rows=50&filter=from-pub-date:2023-01-01&mailto=you@example.com
```

| 想要 | 写法 |
| --- | --- |
| 题录回查（补 DOI） | `query.bibliographic=<title> <first-author> <year>` |
| 通用检索 | `query=<q>` |
| 时间下界 | `filter=from-pub-date:2023-01-01` |
| 仅期刊文章 | `filter=type:journal-article` |
| 精确 DOI | `filter=doi:10.1145/1234.5678` |

`query.bibliographic` 是补 DOI 的最佳工具——它按题录相似度排序，比通用检索准得多。

## arXiv

```
http://export.arxiv.org/api/query?search_query=abs:%22retrieval+augmented+generation%22
    &start=0&max_results=50&sortBy=submittedDate&sortOrder=descending
```

| 想要 | 写法 |
| --- | --- |
| 全字段 | `search_query=all:retrieval+augmented` |
| 仅标题 | `search_query=ti:retrieval+augmented` |
| 仅摘要 | `search_query=abs:retrieval+augmented` |
| 短语 | `search_query=abs:%22retrieval+augmented+generation%22` |
| 布尔组合 | `search_query=abs:retrieval+AND+abs:evaluation` |
| 排除 | `search_query=abs:retrieval+ANDNOT+abs:memory` |
| 分类限定 | `search_query=abs:retrieval+AND+cat:cs.CL` |

**注意**：arXiv 用 `+` 代替空格，用 `AND`/`OR`/`ANDNOT`（全大写）连接。`ANDNOT` 不是 `NOT`。

## PubMed

两步走：

```
# 第一步：检索拿 PMID
GET /entrez/eutils/esearch.fcgi?db=pubmed&term=<q>&retmax=50&retmode=json

# 第二步：按 PMID 取详情
GET /entrez/eutils/efetch.fcgi?db=pubmed&id=38000001,38000002&retmode=xml
```

| 想要 | 写法 |
| --- | --- |
| 字段限定 | `retrieval augmented generation[Title/Abstract]` |
| MeSH 主题词 | `Retrieval, Augmented[MeSH Terms]` |
| 作者 | `Smith JA[Author]` |
| 期刊 | `J Biomed Inform[Journal]` |
| 时间范围 | `2023:2026[dp]` |
| 布尔组合 | `(rag[tiab]) AND (evaluation[tiab])` |
| 排除 | `NOT review[pt]` |

**MeSH 检索比关键词检索召回高得多**——MeSH 是人工标引的主题词，能覆盖同义词与上下位关系。做生医主题时优先用 MeSH。

## DBLP

```
GET /search/publ/api?q=retrieval+augmented&format=json&h=100
```

| 想要 | 写法 |
| --- | --- |
| 标题检索 | `q=<words>`（默认跨字段） |
| 仅标题 | `q=retrieval$ augmented$`（`$` 表示词边界） |
| 条数 | `h=1000` |

**DBLP 没有摘要和引用数**，只用于确认"这篇会议论文是否存在"。

## 跨源查询式的写法建议

同一个意图，为每个源写一份，不要试图用一个式子通吃。

| 意图 | OpenAlex | S2 | arXiv | PubMed |
| --- | --- | --- | --- | --- |
| RAG 的忠实性评估 | `title_and_abstract.search:retrieval faithfulness` | `query="retrieval augmented" faithfulness` | `abs:%22retrieval+augmented%22+AND+abs:faithful` | `retrieval augmented[tiab] AND (faithful*[tiab] OR grounded*[tiab])` |

写进 `queries/R0N.md` 时按源分行记，不要合并成一个"通用查询式"——它不存在。

## 编码速查

| 字符 | 编码 | 何时必须 |
| --- | --- | --- |
| 空格 | `%20`（OpenAlex/Crossref）或 `+`（arXiv/S2） | 总是 |
| 双引号 | `%22` | 短语检索 |
| 冒号 | `%3A` | 很少需要（filter 内的冒号不编码） |
| 逗号 | `%2C` | filter 内不编码（它是分隔符） |
| 括号 | `%28` `%29` | 布尔分组 |

用 `python -c "import urllib.parse,sys;print(urllib.parse.quote(sys.argv[1]))" "retrieval augmented generation"` 快速编码。