#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""aisearch.py — 面向「一个主题 = 一个子文件夹」的文献检索确定性内核。

设计原则
--------
1. 只用标准库，零依赖，任何机器上 python3 即可运行。
2. 只做确定性的脏活：建目录、规范化记录、去重、统计覆盖度、导出。
   判断「这篇文献是否相关」由 agent 完成，脚本只记录结论。
3. 单一真源：corpus/records.csv。任何报告、导出都从它派生。
4. 输出机器可读（--json）与人可读两种形态，便于 agent 分支决策。

子命令
------
  init     建立主题文件夹骨架（TOPIC.md / queries / corpus / sources ...）
  list     列出所有主题及其规模
  doctor   校验主题文件夹结构是否符合约定
  ingest   把原始检索结果（OpenAlex/Crossref/S2/arXiv/PubMed/JSONL/CSV）规范化入账并去重
  decide   批量写入筛选结论（included / excluded / maybe）
  audit    覆盖度与饱和度审计，带 PASS/WARN/FAIL 闸门
  export   导出 bib / ris / csv / md
  status   修改主题状态
"""

from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import html
import json
import os
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------

COLUMNS = [
    "rec_id", "status", "title", "authors", "year", "venue", "doi", "pmid",
    "arxiv_id", "url", "pdf_url", "citations", "source", "round", "facets",
    "abstract", "added_at", "notes", "exclusion_reason", "duplicate_of",
]

STATUSES = ("candidate", "included", "excluded", "maybe")
TOPIC_STATUSES = ("scoping", "searching", "screening", "saturated", "closed")

TOPIC_DIRS = ("queries", "corpus", "sources", "notes", "reports", "exports")

RECORD_FILE = Path("corpus") / "records.csv"

# 审计默认闸门
DEFAULTS = {
    "min_records": 0,        # 入账上限要求（0 表示不检查）
    "min_included": 0,       # 纳入下限要求
    "min_rounds": 3,         # 至少几轮检索
    "min_sources": 3,        # 至少几个独立数据源
    "min_doi_ratio": 0.6,    # 元数据完整度
    "min_abstract_ratio": 0.5,
    "min_per_facet": 3,      # 每个分面的最少纳入数（0 关闭）
    "recency_years": 3,      # 近年文献占比统计窗口
    "recency_min": 0.0,      # 近年占比下限
    "fuzzy_threshold": 0.93, # 标题模糊去重阈值
}


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def eprint(*args: Any) -> None:
    print(*args, file=sys.stderr)


def die(msg: str, code: int = 2) -> "NoReturn":  # type: ignore[valid-type]
    eprint(f"error: {msg}")
    raise SystemExit(code)


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).strip()
    text = re.sub(r"[\\/:*?\"<>|]+", "-", text)
    text = re.sub(r"\s+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return text or "topic"


def resolve_root(explicit: str | None) -> Path:
    """确定工作区根目录：--root > $AISEARCH_ROOT > 从脚本位置向上寻找 docSkills/ > 当前目录。"""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("AISEARCH_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    here = Path(__file__).resolve()
    for parent in [here] + list(here.parents)[:6]:
        if (parent / "docSkills").is_dir():
            return parent
    return Path.cwd().resolve()


def topics_dir(root: Path) -> Path:
    return root / "topics"


def topic_path(root: Path, slug: str) -> Path:
    p = topics_dir(root) / slug
    if not p.is_dir():
        die(f"主题不存在: {p}（先运行 init {slug}）")
    return p


def ensure_topic_ok(root: Path, slug: str) -> Path:
    p = topics_dir(root) / slug
    if not p.is_dir():
        die(f"主题不存在: {p}（先运行 init {slug}）")
    return p


# --------------------------------------------------------------------------
# 规范化
# --------------------------------------------------------------------------

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_NON_WORD_RE = re.compile(r"[^\w\u4e00-\u9fff]+")


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = " ".join(str(v) for v in value if v)
    text = str(value)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = text.replace("\u00a0", " ")
    return _WS_RE.sub(" ", text).strip()


def norm_title(title: str) -> str:
    text = unicodedata.normalize("NFKD", clean_text(title)).lower()
    text = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text)
    return _WS_RE.sub(" ", text).strip()


def norm_doi(doi: str) -> str:
    d = clean_text(doi)
    d = re.sub(r"^https?://(dx\.)?doi\.org/", "", d, flags=re.I)
    d = re.sub(r"^doi:\s*", "", d)
    return d.strip().rstrip(".")


def norm_id(value: str) -> str:
    return clean_text(value).lower().strip()


def year_of(record: dict) -> str:
    y = record.get("year") or record.get("publication_year") or record.get("year_published")
    if y not in (None, ""):
        m = re.search(r"(19|20)\d{2}", str(y))
        if m:
            return m.group(0)
    raw = clean_text(record.get("published", "")) or clean_text(record.get("date", ""))
    m = re.search(r"(19|20)\d{2}", raw)
    return m.group(0) if m else ""


def make_rec_id(record: dict) -> str:
    for key in ("doi", "pmid", "arxiv_id"):
        if record.get(key):
            seed = f"{key}:{record[key]}"
            break
    else:
        seed = "title:" + norm_title(record.get("title", "")) + "|" + year_of(record)
    return "r" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:11]


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


STOP_TOKENS = {
    "a", "an", "the", "of", "for", "and", "or", "in", "on", "to", "with",
    "from", "by", "at", "as", "is", "are", "be", "we", "our", "this", "that",
    "using", "based", "via", "toward", "towards", "new", "study", "analysis",
}

# 跨源标题最常见的差异是缩写有无。展开后再比对，避免 "QA" 与
# "Question Answering" 被判成两篇不同文献。只收录无歧义的高频词。
ACRONYM_MAP = {
    "qa": "question answering",
    "llm": "large language model",
    "llms": "large language models",
    "rag": "retrieval augmented generation",
    "nlp": "natural language processing",
    "gnn": "graph neural network",
    "gnns": "graph neural networks",
}


def expand_acronyms(normalized_title: str) -> str:
    words = []
    for w in normalized_title.split():
        words.append(ACRONYM_MAP.get(w, w))
    return " ".join(words)


# 否定词是标题去重的经典陷阱："Attention Is All You Need" 与
# "Attention Is Not All You Need" 是两篇完全不同的论文，但词重叠极高。
NEGATIONS = {"not", "no", "never", "without", "non", "nor", "neither", "cannot"}


def negation_set(tokens: set[str]) -> set[str]:
    return {t for t in tokens if t in NEGATIONS or t.startswith("non")}


def title_tokens(title: str) -> set[str]:
    expanded = expand_acronyms(norm_title(title))
    return {t for t in expanded.split() if len(t) > 1 and t not in STOP_TOKENS}


# --------------------------------------------------------------------------
# 各数据源适配器：把原始响应转成规范字段
# --------------------------------------------------------------------------

def _as_list(value: Any) -> list:
    """把标量包成列表；已经是列表的原样返回（不要嵌套）。"""
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _items(value: Any) -> list[dict]:
    """条目集合归一：支持单条 dict、dict 列表、以及被误包成 [[dict, ...]] 的形态。"""
    out: list[dict] = []
    for it in _as_list(value):
        if isinstance(it, dict):
            out.append(it)
        elif isinstance(it, (list, tuple)):
            out.extend(x for x in it if isinstance(x, dict))
    return out


def abstract_from_inverted_index(index: Any) -> str:
    """OpenAlex 的摘要以倒排索引形式给出，这里还原成文本。"""
    if not isinstance(index, dict) or not index:
        return ""
    positions: list[tuple[int, str]] = []
    for word, spots in index.items():
        for spot in _as_list(spots):
            try:
                positions.append((int(spot), word))
            except (TypeError, ValueError):
                continue
    positions.sort(key=lambda x: x[0])
    return " ".join(w for _, w in positions)


def adapt_generic(item: dict) -> dict:
    if not isinstance(item, dict):
        return {"title": ""}
    authors = item.get("authors") or item.get("author") or []
    if isinstance(authors, str):
        authors = [a.strip() for a in re.split(r"[;,]", authors) if a.strip()]
    norm_authors = []
    for a in _as_list(authors):
        if isinstance(a, dict):
            name = a.get("name") or a.get("display_name") or ""
            if not name:
                given = clean_text(a.get("given", ""))
                family = clean_text(a.get("family", ""))
                name = f"{given} {family}".strip()
            norm_authors.append(clean_text(name))
        else:
            norm_authors.append(clean_text(a))
    return {
        "title": clean_text(item.get("title") or item.get("display_name") or ""),
        "authors": "; ".join([x for x in norm_authors if x]),
        "year": year_of(item),
        "venue": clean_text(item.get("venue") or item.get("journal") or item.get("container_title") or ""),
        "doi": norm_doi(item.get("doi") or ""),
        "pmid": norm_id(item.get("pmid") or ""),
        "arxiv_id": norm_id(item.get("arxiv_id") or ""),
        "url": clean_text(item.get("url") or item.get("landing_page_url") or ""),
        "pdf_url": clean_text(item.get("pdf_url") or ""),
        "citations": clean_text(item.get("citations") or item.get("cited_by_count") or ""),
        "abstract": clean_text(item.get("abstract") or ""),
        "facets": clean_text(item.get("facets") or ""),
        "notes": clean_text(item.get("notes") or ""),
    }


def adapt_openalex(payload: Any) -> list[dict]:
    items = payload.get("results") if isinstance(payload, dict) else payload
    out = []
    for it in _items(items):
        loc = it.get("primary_location") or {}
        src = (loc.get("source") or {}) if isinstance(loc, dict) else {}
        best = it.get("best_oa_location") or {}
        authors = [
            ((a.get("author") or {}).get("display_name") or "")
            for a in _as_list(it.get("authorships"))
        ]
        out.append({
            "title": clean_text(it.get("title") or it.get("display_name") or ""),
            "authors": "; ".join([clean_text(a) for a in authors if a]),
            "year": year_of(it),
            "venue": clean_text(src.get("display_name") or ""),
            "doi": norm_doi(it.get("doi") or ""),
            "url": clean_text((loc.get("landing_page_url") if isinstance(loc, dict) else "") or it.get("id") or ""),
            "pdf_url": clean_text((best.get("pdf_url") if isinstance(best, dict) else "") or ""),
            "citations": clean_text(it.get("cited_by_count") or ""),
            "abstract": abstract_from_inverted_index(it.get("abstract_inverted_index")),
        })
    return out


def adapt_crossref(payload: Any) -> list[dict]:
    msg = payload.get("message", payload) if isinstance(payload, dict) else {}
    items = msg.get("items") if isinstance(msg, dict) else payload
    out = []
    for it in _items(items):
        authors = []
        for a in _as_list(it.get("author")):
            if isinstance(a, dict):
                authors.append(clean_text(f"{a.get('given','')} {a.get('family','')}".strip()))
        year = ""
        for key in ("published-print", "published-online", "issued", "created"):
            parts = ((it.get(key) or {}).get("date-parts") or [[None]])[0]
            if parts and parts[0]:
                year = str(parts[0])
                break
        out.append({
            "title": clean_text(_as_list(it.get("title"))[:1]),
            "authors": "; ".join([a for a in authors if a]),
            "year": year,
            "venue": clean_text(_as_list(it.get("container-title"))[:1]),
            "doi": norm_doi(it.get("DOI") or ""),
            "url": clean_text(it.get("URL") or ""),
            "citations": clean_text(it.get("is-referenced-by-count") or ""),
            "abstract": clean_text(it.get("abstract") or ""),
        })
    return out


def adapt_semanticscholar(payload: Any) -> list[dict]:
    items = payload.get("data") if isinstance(payload, dict) else payload
    out = []
    for it in _items(items):
        ids = it.get("externalIds") or {}
        pdf = it.get("openAccessPdf") or {}
        out.append({
            "title": clean_text(it.get("title") or ""),
            "authors": "; ".join(clean_text((a or {}).get("name", "")) for a in _as_list(it.get("authors"))),
            "year": year_of(it),
            "venue": clean_text(it.get("venue") or ""),
            "doi": norm_doi(ids.get("DOI") or ""),
            "pmid": norm_id(ids.get("PubMed") or ""),
            "arxiv_id": norm_id(ids.get("ArXiv") or ""),
            "url": clean_text(it.get("url") or ""),
            "pdf_url": clean_text((pdf or {}).get("url") or ""),
            "citations": clean_text(it.get("citationCount") or ""),
            "abstract": clean_text(it.get("abstract") or ""),
        })
    return out


ATOM = "{http://www.w3.org/2005/Atom}"


def adapt_arxiv(payload: Any) -> list[dict]:
    """arXiv API 返回 Atom XML；也接受已解析成 dict 的形态。"""
    root = payload
    if not hasattr(root, "iter"):
        return adapt_generic(payload)  # 已是 JSON
    out = []
    for entry in root.iter(f"{ATOM}entry"):
        title = clean_text(entry.findtext(f"{ATOM}title", ""))
        abstract = clean_text(entry.findtext(f"{ATOM}summary", ""))
        published = entry.findtext(f"{ATOM}published", "") or ""
        authors = [
            clean_text(a.findtext(f"{ATOM}name", ""))
            for a in entry.findall(f"{ATOM}author")
        ]
        link_pdf = ""
        for link in entry.findall(f"{ATOM}link"):
            if link.get("title") == "pdf" or link.get("type") == "application/pdf":
                link_pdf = link.get("href", "")
        abs_url = entry.findtext(f"{ATOM}id", "")
        arxiv_id = ""
        m = re.search(r"abs/([^v]+)(v\d+)?$", abs_url)
        if m:
            arxiv_id = m.group(1)
        out.append({
            "title": title,
            "authors": "; ".join([a for a in authors if a]),
            "year": year_of({"year": published}),
            "venue": "arXiv",
            "arxiv_id": norm_id(arxiv_id),
            "url": clean_text(abs_url),
            "pdf_url": clean_text(link_pdf),
            "abstract": abstract,
        })
    return out


def _text(parent, path: str) -> str:
    node = parent.find(path) if parent is not None else None
    if node is None:
        return ""
    return "".join(node.itertext())


def adapt_pubmed(payload: Any) -> list[dict]:
    """PubMed efetch XML。"""
    if not hasattr(payload, "iter"):
        return adapt_generic(payload)
    out = []
    for art in payload.iter("PubmedArticle"):
        pmid = _text(art, ".//MedlineCitation/PMID")
        title = _text(art, ".//Article/ArticleTitle")
        abstract = " ".join(
            "".join(node.itertext()) for node in art.iter("AbstractText")
        )
        journal = _text(art, ".//Journal/Title")
        year = _text(art, ".//JournalIssue/PubDate/Year") or _text(art, ".//JournalIssue/PubDate/MedlineDate")
        authors = []
        for a in art.iter("Author"):
            last = _text(a, "LastName")
            fore = _text(a, "ForeName")
            if last:
                authors.append(f"{fore} {last}".strip())
            elif _text(a, "CollectiveName"):
                authors.append(_text(a, "CollectiveName"))
        doi = ""
        for aid in art.iter("ArticleId"):
            if (aid.get("IdType") or "").lower() == "doi":
                doi = "".join(aid.itertext())
        out.append({
            "title": clean_text(title).rstrip("."),
            "authors": "; ".join(authors),
            "year": year_of({"year": year}),
            "venue": clean_text(journal),
            "doi": norm_doi(doi),
            "pmid": norm_id(pmid),
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "",
            "abstract": clean_text(abstract),
        })
    return out


ADAPTERS = {
    "generic": adapt_generic,
    "openalex": adapt_openalex,
    "crossref": adapt_crossref,
    "semanticscholar": adapt_semanticscholar,
    "arxiv": adapt_arxiv,
    "pubmed": adapt_pubmed,
}


def detect_adapter(payload: Any) -> str:
    if isinstance(payload, dict):
        if "results" in payload and "meta" in payload:
            return "openalex"
        if "message" in payload:
            return "crossref"
        if "data" in payload and "total" in payload:
            return "semanticscholar"
    return "generic"


def load_raw(path: Path, adapter: str) -> tuple[str, list[dict]]:
    """返回 (实际使用的 adapter 名, 规范化记录列表)。"""
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    payload: Any
    if adapter in ("arxiv", "pubmed") and text.lstrip().startswith("<"):
        return adapter, ADAPTERS[adapter](ET.fromstring(text))

    if path.suffix.lower() in (".csv", ".tsv"):
        delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
        rows = list(csv.DictReader(text.splitlines(), delimiter=delimiter))
        return "generic", [adapt_generic(r) for r in rows]

    if path.suffix.lower() == ".jsonl":
        items = [json.loads(line) for line in text.splitlines() if line.strip()]
        return "generic", [adapt_generic(i) for i in items]

    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        if text.lstrip().startswith("<"):
            payload = ET.fromstring(text)
            resolved = adapter if adapter in ADAPTERS else "pubmed"
            if adapter == "auto":
                resolved = "pubmed" if payload.find(".//PubmedArticle") is not None else "arxiv"
            return resolved, ADAPTERS[resolved](payload)
        die(f"无法解析 {path.name}：既不是合法 JSON 也不是 XML")

    if adapter == "auto":
        adapter = detect_adapter(payload)
    return adapter, ADAPTERS.get(adapter, adapt_generic)(payload)


# --------------------------------------------------------------------------
# 记录表读写
# --------------------------------------------------------------------------

def read_records(tpath: Path) -> list[dict]:
    path = tpath / RECORD_FILE
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        rows = []
        for row in reader:
            clean_row = {col: (row.get(col) or "") for col in COLUMNS}
            rows.append(clean_row)
        return rows


def write_records(tpath: Path, rows: list[dict]) -> None:
    path = tpath / RECORD_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in COLUMNS})
    tmp.replace(path)


# --------------------------------------------------------------------------
# TOPIC.md 解析
# --------------------------------------------------------------------------

def read_topic_md(tpath: Path) -> dict:
    path = tpath / "TOPIC.md"
    info = {"title": "", "status": "", "facets": [], "raw": ""}
    if not path.exists():
        return info
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    info["raw"] = raw
    m = re.search(r"^#\s+(.+)$", raw, re.M)
    if m:
        info["title"] = m.group(1).strip()
    m = re.search(r"^\s*-\s*\*\*status\*\*\s*:\s*(\S+)", raw, re.M)
    if m:
        info["status"] = m.group(1).strip()
    section = re.search(r"^##\s*分面\s*$(.*?)(?=^##\s|\Z)", raw, re.M | re.S)
    if section:
        for line in section.group(1).splitlines():
            line = line.strip()
            if not line.startswith(("-", "*")):
                continue
            body = line.lstrip("-* ").strip()
            parts = re.split(r"[:：]", body, maxsplit=1)
            if len(parts) == 2 and parts[0].strip():
                info["facets"].append((parts[0].strip(), parts[1].strip()))
            elif body:
                info["facets"].append((f"F{len(info['facets'])+1}", body))
    return info


def set_topic_status(tpath: Path, status: str) -> bool:
    path = tpath / "TOPIC.md"
    if not path.exists():
        return False
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    if re.search(r"^\s*-\s*\*\*status\*\*\s*:", raw, re.M):
        raw = re.sub(r"^(\s*-\s*\*\*status\*\*\s*:\s*).*$", rf"\g<1>{status}", raw, count=1, flags=re.M)
    else:
        raw = raw.replace("\n##", f"\n- **status**: {status}\n\n##", 1)
    path.write_text(raw, encoding="utf-8")
    return True


# --------------------------------------------------------------------------
# 去重
# --------------------------------------------------------------------------

def find_duplicate(rec: dict, existing: list[dict], index: dict, threshold: float) -> dict | None:
    for key in ("doi", "pmid", "arxiv_id"):
        val = rec.get(key)
        if val:
            hit = lookup(index, (key, val.lower() if key == "doi" else val))
            if hit is not None:
                return existing[hit]
    nt = norm_title(rec.get("title", ""))
    if not nt:
        return None
    hit = lookup(index, ("title", nt))
    if hit is not None:
        return existing[hit]

    tokens = title_tokens(rec.get("title", ""))
    if len(tokens) < 3:
        return None
    candidates: Counter = Counter()
    for tok in tokens:
        for idx in index.get(("tok", tok), []):
            candidates[idx] += 1
    best_idx, best_score = None, 0.0
    for idx, shared in candidates.most_common(12):
        if shared < max(2, len(tokens) // 3):
            continue
        other = existing[idx]
        if rec.get("year") and other.get("year"):
            try:
                if abs(int(rec["year"]) - int(other["year"])) > 1:
                    continue
            except ValueError:
                pass
        other_tokens = title_tokens(other.get("title", ""))
        if not other_tokens:
            continue
        # 否定词不一致时直接否决，否则 "X is all you need" 与
        # "X is not all you need" 会被误判成同一篇
        if negation_set(tokens) != negation_set(other_tokens):
            continue
        # 两个独立信号，任一够强即判重：
        #   cover  = 交集 / 较短标题词数（容忍副标题增减）
        #   jac    = 交集 / 并集（容忍少量用词差异）
        #   ratio  = 字符级相似度（容忍词形变化）
        inter = len(tokens & other_tokens)
        cover = inter / min(len(tokens), len(other_tokens))
        jac = jaccard(tokens, other_tokens)
        ratio = difflib.SequenceMatcher(None, nt, norm_title(other.get("title", ""))).ratio()
        if cover < 0.75 and jac < 0.6:
            continue
        score = max(cover, jac, ratio)
        if score > best_score:
            best_idx, best_score = idx, score
    if best_idx is not None and best_score >= threshold:
        return existing[best_idx]
    return None


def build_index(existing: list[dict]) -> dict:
    index: dict = defaultdict(list)
    for i, rec in enumerate(existing):
        for key in ("doi", "pmid", "arxiv_id"):
            if rec.get(key):
                index[(key, rec[key].lower() if key == "doi" else rec[key])].append(i)
        nt = norm_title(rec.get("title", ""))
        if nt:
            index[("title", nt)].append(i)
        for tok in title_tokens(rec.get("title", "")):
            index[("tok", tok)].append(i)
    # 单值键保留第一个，便于 O(1) 命中
    index = {k: v for k, v in index.items()}
    return index


def lookup(index: dict, key: tuple) -> int | None:
    vals = index.get(key)
    return vals[0] if vals else None


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------

TOPIC_TEMPLATE = """# {title}

- **slug**: {slug}
- **status**: scoping
- **created**: {created}
- **owner**: 

## 研究问题

> 一句话说清这个主题要回答什么。后续所有检索都为它服务。

1. 
2. 
3. 

## 范围

**包含**（必须满足才纳入）

- 

**排除**（命中任一条即剔除，并在 records.csv 的 exclusion_reason 记录原因）

- 非研究性文献：社论、勘误、书评、产品白皮书
- 与主题仅词汇重合、未解决研究问题的文献

**边界案例**（先标 maybe，等覆盖度够了再定）

- 

## 分面

> 分面 = 这个主题不可省略的几个切面。审计会按分面统计纳入数量，用来发现盲区。
> 格式：`- 编号: 分面名称`

- F1: 
- F2: 
- F3: 

## 检索词

**核心词**（必须出现）

- 

**同义词 / 缩写 / 旧称**

- 

**方法词**

- 

**相邻领域词**（用于跨领域召回）

- 

**排除词**（-term 语法）

- 

## 数据源

| 数据源 | 覆盖 | 是否启用 | 备注 |
| --- | --- | --- | --- |
| OpenAlex | 全学科，元数据干净，有引用数 | 是 | 主力召回 |
| Semantic Scholar | CS/生物医学强，有 TLDR | 是 | 补充召回 |
| Crossref | DOI 权威，摘要质量参差 | 是 | 元数据校准 |
| arXiv | 预印本，最新进展 | 视主题 | 快照而非定论 |
| PubMed | 生物医学 | 视主题 | |
| DBLP | CS 会议论文权威 | 视主题 | 无摘要 |

## 备注

- 
"""


def cmd_init(args) -> int:
    root = resolve_root(args.root)
    slug = slugify(args.slug)
    tpath = topics_dir(root) / slug
    created = []
    for sub in TOPIC_DIRS:
        d = tpath / sub
        if not d.exists():
            d.mkdir(parents=True, exist_ok=True)
            created.append(str(d.relative_to(root)))
    if not (tpath / "corpus" / "records.csv").exists():
        write_records(tpath, [])
        created.append(str((tpath / RECORD_FILE).relative_to(root)))
    topic_md = tpath / "TOPIC.md"
    if not topic_md.exists():
        template_path = Path(__file__).resolve().parent.parent / "assets" / "TOPIC.template.md"
        if template_path.exists():
            raw = template_path.read_text(encoding="utf-8")
            raw = (raw.replace("{主题名}", args.title or slug)
                      .replace("{slug}", slug)
                      .replace("{YYYY-MM-DD}", now_iso()[:10]))
            topic_md.write_text(raw, encoding="utf-8")
        else:
            topic_md.write_text(
                TOPIC_TEMPLATE.format(title=args.title or slug, slug=slug, created=now_iso()[:10]),
                encoding="utf-8",
            )
        created.append(str(topic_md.relative_to(root)))
    if args.title and topic_md.exists():
        raw = topic_md.read_text(encoding="utf-8")
        if raw.startswith(f"# {slug}\n"):
            topic_md.write_text(raw.replace(f"# {slug}\n", f"# {args.title}\n", 1), encoding="utf-8")

    print(f"主题目录: {tpath}")
    if created:
        print("新建:")
        for c in created:
            print(f"  + {c}")
    else:
        print("已存在，未做修改。")
    print("\n下一步：把 TOPIC.md 的研究问题、范围、分面、检索词填实，再开始第一轮检索。")
    return 0


def cmd_list(args) -> int:
    root = resolve_root(args.root)
    base = topics_dir(root)
    if not base.is_dir():
        print(f"还没有任何主题：{base}")
        return 0
    rows = []
    for tpath in sorted(p for p in base.iterdir() if p.is_dir()):
        info = read_topic_md(tpath)
        recs = read_records(tpath)
        incl = sum(1 for r in recs if r["status"] == "included")
        declared = {m.group(0) for f in (tpath / "queries").glob("R*.md")
                    for m in [re.match(r"R\d{2,}", f.stem)] if m}
        rounds = sorted({r["round"] for r in recs if r["round"]} | declared)
        rows.append((
            tpath.name,
            info["status"] or "-",
            len(recs),
            incl,
            len(rounds),
            info["title"] or "",
        ))
    if args.json:
        print(json.dumps([
            {"slug": r[0], "status": r[1], "records": r[2], "included": r[3],
             "rounds": r[4], "title": r[5]} for r in rows
        ], ensure_ascii=False, indent=2))
        return 0
    widths = [26, 12, 8, 10, 8]
    header = ("主题", "状态", "入账", "纳入", "轮次")
    print("  ".join(h.ljust(w) for h, w in zip(header, widths)) + "  标题")
    print("-" * 100)
    for r in rows:
        print("  ".join(str(v).ljust(w) for v, w in zip(r[:5], widths)) + f"  {r[5]}")
    print(f"\n共 {len(rows)} 个主题；根目录 {base}")
    return 0


def cmd_doctor(args) -> int:
    root = resolve_root(args.root)
    base = topics_dir(root) if not args.slug else topics_dir(root)
    targets = ([base / slugify(args.slug)] if args.slug
               else sorted(p for p in base.iterdir() if p.is_dir()) if base.is_dir() else [])
    if not targets:
        die(f"没有可检查的主题（根目录 {root}）")
    problems = 0
    for tpath in targets:
        issues = []
        for sub in TOPIC_DIRS:
            if not (tpath / sub).is_dir():
                issues.append(f"缺少目录 {sub}/")
        if not (tpath / "TOPIC.md").exists():
            issues.append("缺少 TOPIC.md")
        else:
            info = read_topic_md(tpath)
            if not info["title"]:
                issues.append("TOPIC.md 缺一级标题")
            if not info["facets"]:
                issues.append("TOPIC.md 未定义分面（审计将无法发现盲区）")
            if info["status"] and info["status"] not in TOPIC_STATUSES:
                issues.append(f"未知状态 {info['status']}（合法值 {', '.join(TOPIC_STATUSES)}）")
        if not (tpath / RECORD_FILE).exists():
            issues.append("缺少 corpus/records.csv")
        print(f"[{'OK  ' if not issues else 'WARN'}] {tpath.name}")
        for i in issues:
            print(f"       - {i}")
        problems += len(issues)
    return 0 if problems == 0 else 1


MERGE_FIELDS = (
    "doi", "pmid", "arxiv_id", "url", "pdf_url", "abstract", "citations",
    "venue", "year", "authors",
)


def merge_into(target: dict, incoming: dict) -> list[str]:
    """把重复记录里的新信息补进已有记录的空字段，返回被补全的字段名。"""
    filled = []
    for field in MERGE_FIELDS:
        new_val = clean_text(incoming.get(field))
        if not new_val:
            continue
        old_val = clean_text(target.get(field))
        if not old_val:
            target[field] = new_val
            filled.append(field)
        elif field == "citations":
            try:
                if float(new_val) > float(old_val):
                    target[field] = new_val
                    filled.append(field)
            except ValueError:
                pass
        elif field == "abstract" and len(new_val) > len(old_val) * 1.5:
            target[field] = new_val
            filled.append(field)
    return filled


def cmd_ingest(args) -> int:
    root = resolve_root(args.root)
    tpath = ensure_topic_ok(root, slugify(args.slug))
    src = Path(args.from_file).expanduser()
    if not src.exists():
        die(f"输入文件不存在: {src}")
    round_tag = args.round or ""
    if round_tag and not re.fullmatch(r"R\d{2,}", round_tag):
        die("--round 需形如 R01 / R02")
    if args.status not in STATUSES:
        die(f"非法状态 {args.status}，合法值: {', '.join(STATUSES)}")
    adapter = args.adapter
    used_adapter, raw_records = load_raw(src, adapter)
    if not raw_records:
        die(f"{src.name} 中没有解析出任何记录（adapter={used_adapter}）")

    existing = read_records(tpath)
    index = build_index(existing)
    added, dupes, skipped, enriched = 0, 0, 0, 0
    new_rows, dup_rows = [], []
    for raw in raw_records:
        # 各 adapter 已返回规范字典；只有 generic 来源需要再清洗一次
        rec = adapt_generic(raw) if used_adapter == "generic" else dict(raw)
        if not rec.get("title"):
            skipped += 1
            continue
        rec["doi"] = norm_doi(rec.get("doi", ""))
        rec["year"] = year_of(rec)
        rec["pmid"] = norm_id(rec.get("pmid", ""))
        rec["arxiv_id"] = norm_id(rec.get("arxiv_id", ""))
        hit = find_duplicate(rec, existing, index, args.fuzzy_threshold)
        if hit is not None:
            dupes += 1
            filled = merge_into(hit, rec)
            if filled:
                enriched += 1
                for f in filled:
                    if f in ("doi", "pmid", "arxiv_id") and hit.get(f):
                        index.setdefault((f, hit[f].lower() if f == "doi" else hit[f]), []).append(
                            existing.index(hit))
                dup_rows.append((rec["title"], hit["rec_id"], "+" + ",".join(filled)))
            else:
                dup_rows.append((rec["title"], hit["rec_id"], "no-new-info"))
            continue
        rec["rec_id"] = make_rec_id(rec)
        rec["status"] = args.status
        rec["title"] = clean_text(rec.get("title", ""))
        for _f in ("authors", "venue", "url", "pdf_url", "citations", "abstract", "notes"):
            rec[_f] = clean_text(rec.get(_f, ""))
        rec["source"] = args.source or used_adapter
        rec["round"] = round_tag or args.source or used_adapter
        rec["added_at"] = now_iso()
        rec["facets"] = args.facets or rec.get("facets", "")
        if args.dry_run:
            new_rows.append(rec)
            continue
        existing.append({col: rec.get(col, "") for col in COLUMNS})
        idx = len(existing) - 1
        for key in ("doi", "pmid", "arxiv_id"):
            if rec.get(key):
                index.setdefault((key, rec[key].lower() if key == "doi" else rec[key]), []).append(idx)
        nt = norm_title(rec["title"])
        if nt:
            index.setdefault(("title", nt), []).append(idx)
        for tok in title_tokens(rec["title"]):
            index.setdefault(("tok", tok), []).append(idx)
        added += 1

    if not args.dry_run:
        if args.snapshot:
            snap = tpath / "sources" / f"{(round_tag or 'R00')}-{args.source or adapter}-{datetime.now():%Y%m%d-%H%M%S}{src.suffix}"
            snap.parent.mkdir(parents=True, exist_ok=True)
            snap.write_bytes(src.read_bytes())
            print(f"原始快照: {snap.relative_to(root)}")
        write_records(tpath, existing)

    label = "将会" if args.dry_run else "已"
    print(f"{label}入账 {added} 条，跳过重复 {dupes} 条（其中 {enriched} 条补全了已有记录），无标题丢弃 {skipped} 条")
    if dupes and args.show_dupes:
        print("\n重复样例（前 10 条）：")
        for title, rid, note in dup_rows[:10]:
            print(f"  - {title[:66]:66} -> {rid} [{note}]")
    print(f"当前主题累计 {len(existing)} 条记录")
    if not args.dry_run and added:
        print("\n下一步：这批候选的 status=candidate，需逐条判断相关性后运行 decide。")
    return 0


def cmd_decide(args) -> int:
    root = resolve_root(args.root)
    tpath = ensure_topic_ok(root, slugify(args.slug))
    rows = read_records(tpath)
    if not rows:
        die("records.csv 为空")

    ids = set()
    if args.ids:
        ids |= {i.strip() for i in re.split(r"[,\s]+", args.ids) if i.strip()}
    if args.from_file:
        p = Path(args.from_file)
        if not p.exists():
            die(f"文件不存在: {p}")
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            token = line.split(",")[0].strip()
            if token and not token.startswith("rec_id"):
                ids.add(token)

    if not ids and not args.where_status:
        die("请用 --ids / --from 指定记录，或用 --where-status 批量操作")

    changed = 0
    for row in rows:
        if ids:
            selected = row["rec_id"] in ids
        else:
            selected = row["status"] == args.where_status
        if not selected:
            continue
        row["status"] = args.status
        if args.reason:
            row["exclusion_reason"] = args.reason if args.status == "excluded" else ""
        if args.facet:
            current = [f for f in (row.get("facets") or "").split(";") if f]
            for f in re.split(r"[,\s]+", args.facet):
                if f and f not in current:
                    current.append(f)
            row["facets"] = ";".join(current)
        changed += 1
    if not changed:
        die("没有匹配到任何记录（检查 --ids / --where-status）")
    write_records(tpath, rows)
    counts = Counter(r["status"] for r in rows)
    print(f"已更新 {changed} 条记录 -> status={args.status}")
    print("当前分布: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    return 0


def _gate(value: float, threshold: float, higher_is_better: bool = True) -> str:
    if threshold <= 0:
        return "skip"
    ok = value >= threshold if higher_is_better else value <= threshold
    return "pass" if ok else "fail"


def cmd_audit(args) -> int:
    root = resolve_root(args.root)
    tpath = ensure_topic_ok(root, slugify(args.slug))
    info = read_topic_md(tpath)
    rows = read_records(tpath)
    if not rows:
        print(json.dumps({"slug": tpath.name, "verdict": "FAIL", "reason": "无记录"}, ensure_ascii=False))
        return 2

    included = [r for r in rows if r["status"] == "included"]
    candidates = [r for r in rows if r["status"] == "candidate"]
    maybes = [r for r in rows if r["status"] == "maybe"]
    excluded = [r for r in rows if r["status"] == "excluded"]

    # 轮次
    declared_rounds = sorted(
        {m.group(0) for f in (tpath / "queries").glob("R*.md") for m in [re.match(r"R\d{2,}", f.stem)] if m}
    )
    by_round = Counter(r["round"] for r in rows if r["round"])
    round_series = [(r, by_round.get(r, 0)) for r in sorted(set(declared_rounds) | set(by_round))]
    # 饱和度：最近两轮的新增占比是否已低到"再搜也搜不到新东西"
    tail = [n for _, n in round_series[-2:]]
    tail_floor = args.saturation_floor
    saturated = (
        len(round_series) >= 3
        and all(n <= tail_floor for n in tail)
    )

    # 数据源
    by_source = Counter(r["source"] for r in rows if r["source"])

    # 元数据完整度
    def ratio(subset, field):
        if not subset:
            return 0.0
        return sum(1 for r in subset if r.get(field)) / len(subset)

    doi_ratio = ratio(included, "doi")
    abs_ratio = ratio(included, "abstract")
    year_ratio = ratio(included, "year")

    # 年份分布
    years = Counter(r["year"] for r in included if r["year"])
    latest = max((int(y) for y in years), default=0)
    window = range(max(latest - args.recency_years + 1, 0), latest + 1) if latest else range(0)
    recency = sum(n for y, n in years.items() if int(y) in set(window)) / max(len(included), 1)

    # 分面覆盖
    facet_counts: Counter = Counter()
    for r in included:
        for f in (r.get("facets") or "").split(";"):
            if f.strip():
                facet_counts[f.strip()] += 1
    declared_facets = [fid for fid, _ in info["facets"]]
    facet_gaps = [f for f in declared_facets if facet_counts.get(f, 0) == 0]

    # 异常信号
    warnings = []
    if candidates:
        warnings.append(f"{len(candidates)} 条候选尚未判断（status=candidate）")
    if maybes:
        warnings.append(f"{len(maybes)} 条边界文献待裁定（status=maybe）")
    if not declared_facets:
        warnings.append("TOPIC.md 未定义分面，无法检查结构性盲区")
    if facet_gaps:
        warnings.append(f"分面无纳入文献: {', '.join(facet_gaps)}")
    if by_source and max(by_source.values()) / len(rows) > 0.8:
        warnings.append(f"数据源过度集中：{max(by_source, key=by_source.get)} 占比 >80%")
    empty_abs = [r for r in included if not r["abstract"]]
    if empty_abs:
        warnings.append(f"{len(empty_abs)} 条纳入记录无摘要，需人工补全或换源")
    if declared_rounds and len(by_round) < len(declared_rounds):
        missing = sorted(set(declared_rounds) - set(by_round))
        warnings.append(f"已声明但无新记录的轮次: {', '.join(missing)}")

    if declared_facets:
        weak_facets = [f for f in declared_facets
                       if 0 < facet_counts.get(f, 0) < args.min_per_facet]
        if weak_facets:
            detail = ", ".join(f"{f}({facet_counts.get(f, 0)})" for f in weak_facets)
            warnings.append(f"分面纳入不足 {args.min_per_facet} 篇: {detail}")
    else:
        weak_facets = []

    checks = {
        "records>=min_records": (len(rows), args.min_records, len(rows) >= args.min_records if args.min_records else True, "skip" if not args.min_records else ""),
        "included>=min_included": (len(included), args.min_included, len(included) >= args.min_included, ""),
        "rounds>=min_rounds": (len(round_series), args.min_rounds, len(round_series) >= args.min_rounds, ""),
        "sources>=min_sources": (len(by_source), args.min_sources, len(by_source) >= args.min_sources, ""),
        "doi_coverage": (round(doi_ratio, 3), args.min_doi_ratio, doi_ratio >= args.min_doi_ratio, ""),
        "abstract_coverage": (round(abs_ratio, 3), args.min_abstract_ratio, abs_ratio >= args.min_abstract_ratio, ""),
        "facet_coverage": (
            f"{len(declared_facets) - len(facet_gaps)}/{len(declared_facets)}" if declared_facets else "n/a",
            f"每面>={args.min_per_facet}",
            not facet_gaps and not weak_facets,
            "" if declared_facets else "skip",
        ),
    }
    failed = [k for k, v in checks.items() if v[3] != "skip" and not v[2]]
    verdict = "PASS" if not failed else ("WARN" if len(failed) <= 2 else "FAIL")
    if args.require_pass and failed:
        verdict = "FAIL"

    report = {
        "slug": tpath.name,
        "title": info["title"],
        "topic_status": info["status"],
        "verdict": verdict,
        "failed_checks": failed,
        "counts": {
            "records": len(rows),
            "included": len(included),
            "candidate": len(candidates),
            "maybe": len(maybes),
            "excluded": len(excluded),
        },
        "rounds": {
            "declared": declared_rounds,
            "new_per_round": dict(round_series),
            "saturated": saturated,
            "saturation_reason": (
                f"最近两轮新增分别为 {tail}（阈值 <= {args.saturation_floor}）" if saturated
                else (f"轮次不足 3 轮" if len(round_series) < 3 else f"最近两轮新增 {tail} 仍高于阈值 {args.saturation_floor}")
            ),
        },
        "sources": dict(by_source),
        "metadata": {
            "doi_ratio": round(doi_ratio, 3),
            "abstract_ratio": round(abs_ratio, 3),
            "year_ratio": round(year_ratio, 3),
        },
        "year_histogram": dict(sorted(years.items())),
        "recency": {"window_years": args.recency_years, "share": round(recency, 3), "min": args.recency_min},
        "facets": {
            "declared": [{"id": fid, "label": label} for fid, label in info["facets"]],
            "included_per_facet": dict(facet_counts),
            "empty": facet_gaps,
            "below_min": weak_facets,
        },
        "checks": {k: {"value": v[0], "threshold": v[1], "ok": v[2]} for k, v in checks.items()},
        "warnings": warnings,
        "next_actions": [],
    }

    # 给出可执行的下一步
    if candidates or maybes:
        report["next_actions"].append("先裁定完 status=candidate / maybe 的记录，再判断是否饱和")
    if facet_gaps:
        report["next_actions"].append(f"针对空白分面 {', '.join(facet_gaps)} 设计定向查询，进入下一轮检索")
    if weak_facets:
        report["next_actions"].append(
            f"分面 {', '.join(weak_facets)} 纳入不足 {args.min_per_facet} 篇，需扩充该分面的检索或确认其是否成立")
    if not saturated and len(round_series) < args.max_rounds:
        report["next_actions"].append("继续下一轮检索：换数据源、换语言、引用追踪")
    elif saturated:
        report["next_actions"].append("已判定饱和：可运行 export 固定引用集，并把主题状态设为 saturated")
    if len(round_series) >= args.max_rounds and not saturated:
        report["next_actions"].append(f"已达轮次上限({args.max_rounds})但未饱和：记录残余风险，转人工复核")

    out_dir = tpath / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / f"audit-{datetime.now():%Y%m%d-%H%M%S}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"=== 覆盖度审计: {report['title'] or tpath.name} ===")
        print(f"结论: {verdict}" + (f"（未通过 {len(failed)} 项）" if failed else ""))
        print(f"记录: 入账 {len(rows)} / 纳入 {len(included)} / 候选 {len(candidates)} / 边界 {len(maybes)} / 剔除 {len(excluded)}")
        print(f"轮次: {len(round_series)} 轮 -> " + ", ".join(f"{r}:+{n}" for r, n in round_series))
        print(f"饱和度: {'已饱和' if saturated else '未饱和'}（{report['rounds']['saturation_reason']}）")
        print(f"数据源: " + (", ".join(f"{k}={v}" for k, v in by_source.most_common()) or "-"))
        print(f"元数据: DOI {doi_ratio:.0%} / 摘要 {abs_ratio:.0%} / 年份 {year_ratio:.0%}")
        if declared_facets:
            print("分面覆盖:")
            for fid, label in info["facets"]:
                n = facet_counts.get(fid, 0)
                mark = "OK " if n >= args.min_per_facet else ("LOW " if n else "GAP ")
                print(f"  {mark} {fid} {label}: {n}")
        if years:
            print("年份分布: " + ", ".join(f"{y}:{n}" for y, n in sorted(years.items())[-8:]))
        if warnings:
            print("警告:")
            for w in warnings:
                print(f"  - {w}")
        if report["next_actions"]:
            print("下一步:")
            for a in report["next_actions"]:
                print(f"  - {a}")
        print(f"\n报告已存: {report_path.relative_to(root)}")

    return 0 if verdict == "PASS" else 1


def _bib_key(rec: dict, used: set) -> str:
    first = (rec.get("authors") or "").split(";")[0].strip()
    surname = re.sub(r"[^\w]", "", (first.split()[-1] if first else "anon")) or "anon"
    word = ""
    for tok in norm_title(rec.get("title", "")).split():
        if tok not in STOP_TOKENS and len(tok) > 2:
            word = re.sub(r"[^\w]", "", tok)
            break
    base = f"{surname.lower()}{rec.get('year') or 'nd'}{word.lower()}"
    key, n = base, 0
    while key in used:
        n += 1
        key = f"{base}{chr(96 + n)}"
    used.add(key)
    return key


def _bib_escape(text: str) -> str:
    return clean_text(text).replace("&", r"\&").replace("%", r"\%").replace("_", r"\_")


CONF_HINTS = (
    "proceedings", "conference", "workshop", "symposium", "colloquium",
    "neurips", "nips", "icml", "iclr", "aaai", "ijcai", "acl", "emnlp", "naacl",
    "coling", "cvpr", "iccv", "eccv", "icra", "iros", "kdd", "sigir", "www",
    "cikm", "wsdm", "recsys", "chi", "uist", "cscw", "mm", "sigmod", "vldb",
    "icde", "icse", "fse", "ase", "issta", "usenix", "ndss", "ccs", "sp",
)


def guess_entry_type(venue: str) -> str:
    v = (venue or "").lower()
    return "inproceedings" if any(h in v for h in CONF_HINTS) else "article"


def cmd_export(args) -> int:
    root = resolve_root(args.root)
    tpath = ensure_topic_ok(root, slugify(args.slug))
    rows = read_records(tpath)
    if not rows:
        die("records.csv 为空")
    selected = [r for r in rows if r["status"] == "included"] if not args.all else rows
    if not selected:
        die("没有 included 记录可导出（或使用 --all）")
    selected.sort(key=lambda r: (r.get("year") or "0", r.get("title") or ""))

    out_dir = tpath / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    fmt = args.format

    if fmt == "bib":
        used: set = set()
        lines = [f"% {tpath.name} — exported {now_iso()} — {len(selected)} records"]
        for r in selected:
            key = _bib_key(r, used)
            kind = guess_entry_type(r.get("venue", ""))
            fields = [
                ("title", _bib_escape(r.get("title"))),
                ("author", " and ".join(a.strip() for a in (r.get("authors") or "").split(";") if a.strip())),
                ("year", r.get("year")),
                ("journal" if kind == "article" else "booktitle", _bib_escape(r.get("venue"))),
                ("doi", r.get("doi")),
                ("url", r.get("url")),
                ("note", "cited-by: " + r["citations"] if r.get("citations") else ""),
            ]
            body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields if v)
            lines.append(f"@{kind}{{{key},\n{body}\n}}")
        text = "\n\n".join(lines) + "\n"
        path = out_dir / f"references-{stamp}.bib"
        path.write_text(text, encoding="utf-8")
    elif fmt == "ris":
        chunks = []
        for r in selected:
            lines = ["TY  - CONF" if guess_entry_type(r.get("venue", "")) == "inproceedings" else "TY  - JOUR"]
            lines.append(f"TI  - {r.get('title')}")
            for a in [x.strip() for x in (r.get("authors") or "").split(";") if x.strip()]:
                lines.append(f"AU  - {a}")
            for tag, field in (("PY", "year"), ("T2", "venue"), ("DO", "doi"), ("UR", "url"), ("AB", "abstract")):
                if r.get(field):
                    lines.append(f"{tag}  - {r[field]}")
            lines.append("ER  - ")
            chunks.append("\n".join(lines))
        path = out_dir / f"references-{stamp}.ris"
        path.write_text("\n\n".join(chunks) + "\n", encoding="utf-8")
    elif fmt == "md":
        lines = [f"# {read_topic_md(tpath)['title'] or tpath.name} — 文献清单",
                 "",
                 f"导出时间 {now_iso()}｜纳入 {len(selected)} 篇｜来源：corpus/records.csv",
                 ""]
        by_year = defaultdict(list)
        for r in selected:
            by_year[r.get("year") or "n.d."].append(r)
        for year in sorted(by_year, reverse=True):
            lines.append(f"## {year}")
            lines.append("")
            for r in by_year[year]:
                auth = (r.get("authors") or "").split(";")[0].strip()
                auth = auth.split()[-1] if auth else "Anon"
                venue = f" *{r['venue']}*." if r.get("venue") else ""
                link = f" [doi:{r['doi']}](https://doi.org/{r['doi']})" if r.get("doi") else (f" [link]({r['url']})" if r.get("url") else "")
                lines.append(f"- {auth} ({year}). {r['title']}.{venue}{link} `{r['rec_id']}`")
            lines.append("")
        path = out_dir / f"references-{stamp}.md"
        path.write_text("\n".join(lines), encoding="utf-8")
    elif fmt == "csv":
        path = out_dir / f"references-{stamp}.csv"
        write_records(tpath, selected)  # 保持列序一致
        tmp_path = tpath / RECORD_FILE
        path.write_bytes(tmp_path.read_bytes())
        write_records(tpath, rows)  # 还原完整表
    else:
        die(f"未知格式 {fmt}")

    print(f"已导出 {len(selected)} 条 -> {path.relative_to(root)}")
    if fmt == "bib":
        print("提示：BibTeX 中 venue 字段按期刊/会议自动选择 journal 或 booktitle。")
    return 0


def cmd_status(args) -> int:
    root = resolve_root(args.root)
    tpath = ensure_topic_ok(root, slugify(args.slug))
    if args.set not in TOPIC_STATUSES:
        die(f"非法状态 {args.set}，合法值: {', '.join(TOPIC_STATUSES)}")
    ok = set_topic_status(tpath, args.set)
    if not ok:
        die("TOPIC.md 不存在，无法写入状态")
    print(f"{tpath.name} 状态 -> {args.set}")
    return 0


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="aisearch",
        description="面向「一个主题=一个子文件夹」的文献检索确定性内核。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例:
  python aisearch.py init rag-survey --title "RAG 综述"
  python aisearch.py ingest rag-survey --from raw/openalex.json --round R01 --source openalex --snapshot
  python aisearch.py decide rag-survey --where-status candidate --status included
  python aisearch.py audit rag-survey --min-included 40 --min-rounds 3
  python aisearch.py export rag-survey --format bib
""")
    p.add_argument("--root", help="工作区根目录（默认：$AISEARCH_ROOT 或含 docSkills/ 的上级目录）")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="建立主题文件夹骨架")
    s.add_argument("slug")
    s.add_argument("--title", default="")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("list", help="列出所有主题")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("doctor", help="校验目录结构")
    s.add_argument("slug", nargs="?")
    s.set_defaults(func=cmd_doctor)

    s = sub.add_parser("ingest", help="规范化入账并去重")
    s.add_argument("slug")
    s.add_argument("--from", dest="from_file", required=True, help="原始检索结果文件")
    s.add_argument("--adapter", default="auto",
                   choices=["auto", "generic", "openalex", "crossref", "semanticscholar", "arxiv", "pubmed"])
    s.add_argument("--round", default="", help="轮次标记，如 R01")
    s.add_argument("--source", default="", help="数据源名（默认取 adapter）")
    s.add_argument("--status", default="candidate", choices=STATUSES)
    s.add_argument("--facets", default="", help="预置分面，分号分隔")
    s.add_argument("--fuzzy-threshold", type=float, default=DEFAULTS["fuzzy_threshold"])
    s.add_argument("--snapshot", action="store_true", default=True, help="保存原始响应快照（默认开）")
    s.add_argument("--no-snapshot", dest="snapshot", action="store_false")
    s.add_argument("--show-dupes", action="store_true")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(func=cmd_ingest)

    s = sub.add_parser("decide", help="写入筛选结论")
    s.add_argument("slug")
    s.add_argument("--ids", default="", help="rec_id 列表，逗号或空格分隔")
    s.add_argument("--from", dest="from_file", default="", help="从文件读取 rec_id（每行一个）")
    s.add_argument("--where-status", default="", choices=[""] + list(STATUSES),
                   help="按当前状态批量操作（与 --ids 互斥使用）")
    s.add_argument("--status", required=True, choices=STATUSES)
    s.add_argument("--reason", default="", help="剔除原因（status=excluded 时必填）")
    s.add_argument("--facet", default="", help="附加分面标签，逗号分隔")
    s.set_defaults(func=cmd_decide)

    s = sub.add_parser("audit", help="覆盖度与饱和度审计")
    s.add_argument("slug")
    s.add_argument("--json", action="store_true")
    s.add_argument("--min-records", type=int, default=DEFAULTS["min_records"])
    s.add_argument("--min-included", type=int, default=DEFAULTS["min_included"])
    s.add_argument("--min-rounds", type=int, default=DEFAULTS["min_rounds"])
    s.add_argument("--min-sources", type=int, default=DEFAULTS["min_sources"])
    s.add_argument("--min-doi-ratio", type=float, default=DEFAULTS["min_doi_ratio"])
    s.add_argument("--min-abstract-ratio", type=float, default=DEFAULTS["min_abstract_ratio"])
    s.add_argument("--min-per-facet", type=int, default=DEFAULTS["min_per_facet"])
    s.add_argument("--recency-years", type=int, default=DEFAULTS["recency_years"])
    s.add_argument("--recency-min", type=float, default=DEFAULTS["recency_min"])
    s.add_argument("--max-rounds", type=int, default=6)
    s.add_argument("--saturation-floor", type=int, default=2,
                   help="最近两轮新增记录数 <= 该值即判定饱和（默认 2）")
    s.add_argument("--require-pass", action="store_true", help="任一检查失败即判 FAIL")
    s.set_defaults(func=cmd_audit)

    s = sub.add_parser("export", help="导出引用文件")
    s.add_argument("slug")
    s.add_argument("--format", default="bib", choices=["bib", "ris", "csv", "md"])
    s.add_argument("--all", action="store_true", help="导出全部记录而不只是 included")
    s.set_defaults(func=cmd_export)

    s = sub.add_parser("status", help="修改主题状态")
    s.add_argument("slug")
    s.add_argument("--set", required=True, choices=list(TOPIC_STATUSES))
    s.set_defaults(func=cmd_status)

    return p


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())