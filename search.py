# -*- coding: utf-8 -*-
"""搜索：支持两种可配置的搜索方法。

RECALL_SORT（默认）：FTS5 trigram 召回 + LIKE 短词兜底 + difflib 模糊重排。
排名公式：0.7 * 模糊相似度 + 0.2 * 命中全部词 + 0.1 * 前缀命中，
FTS 召回的结果额外加 0.03 作为排序优先权重。模糊相似度会综合滑动窗口
相似度、字符覆盖率、相邻双字覆盖率和按序子序列命中。

FUZZ：参考 fzf 的子序列匹配，直接扫描文件名。查询字符必须按顺序出现，
连续命中和文件名开头命中会加分；不做错字替换，因此“建设方案”不会命中
缺少“建”字的“设计方案”，但会命中“建设实施方案”。

两种方法都支持 scope_node_id：传入当前层级时，只在当前层级及其全部子层级
中检索；根层级或不传时检索全部文档。
"""

import difflib


SEARCH_METHODS = ("RECALL_SORT", "FUZZ")
DEFAULT_SEARCH_METHOD = "RECALL_SORT"


def normalize_search_method(value):
    """把配置值归一化为受支持的搜索方法，非法值回退到默认方法。"""
    method = str(value or "").strip().upper().replace("-", "_").replace(" ", "_")
    if method in SEARCH_METHODS:
        return method
    return DEFAULT_SEARCH_METHOD


def _partial_ratio(query, name):
    """query 在 name 上的最佳滑动窗口相似度，避免长文件名稀释分数。"""
    query_lower = query.lower()
    name_lower = name.lower()
    if not query_lower or not name_lower:
        return 0.0
    if len(query_lower) <= len(name_lower):
        best = 0.0
        width = len(query_lower)
        for index in range(len(name_lower) - width + 1):
            ratio = difflib.SequenceMatcher(
                None, query_lower, name_lower[index:index + width]
            ).ratio()
            if ratio > best:
                best = ratio
                if best >= 0.999:
                    break
        return best
    return difflib.SequenceMatcher(None, query_lower, name_lower).ratio()


def _char_coverage(term, name):
    if not term or not name:
        return 0.0
    return sum(1 for char in term if char in name) / float(len(term))


def _bigram_coverage(term, name):
    if len(term) < 2:
        return 1.0 if term in name else 0.0
    total = len(term) - 1
    hits = sum(1 for index in range(total) if term[index:index + 2] in name)
    return hits / float(total)


def _is_subsequence(term, name):
    """术语的字符是否按顺序出现在文件名中，允许中间夹字。"""
    position = 0
    for char in term:
        found = name.find(char, position)
        if found < 0:
            return False
        position = found + 1
    return True


def _quick_term_score(term, name):
    """用于模糊召回的低成本打分，避免对两万个文件名逐个跑 SequenceMatcher。"""
    if not term or not name:
        return 0.0
    if term in name:
        return 1.0
    coverage = _char_coverage(term, name)
    if coverage < 0.5:
        return 0.0
    ordered = _is_subsequence(term, name)
    bigram = _bigram_coverage(term, name)
    return 0.55 * coverage + 0.3 * bigram + (0.15 if ordered else 0.0)


def _fuzz_term_score(term, name):
    """fzf 式子序列打分，返回 0..1；查询字符无法按序凑齐时返回 None。

    每个命中字符给 1 分作为基础分；相邻命中额外 +10；首字符命中文件名
    开头额外 +5。最后除以该查询词理论上的最高分，便于在页面上显示百分比。
    """
    if not term or not name:
        return None
    term = term.lower()
    name = name.lower()
    score = float(len(term))
    previous = -1
    for char in term:
        index = name.find(char, previous + 1)
        if index < 0:
            return None
        if previous >= 0 and index == previous + 1:
            score += 10.0
        elif index == 0:
            score += 5.0
        previous = index
    maximum = len(term) + 10.0 * (len(term) - 1) + 5.0
    if maximum <= 0:
        return 0.0
    return min(1.0, score / maximum)


def _term_match_score(term, name):
    """对单个查询词打分。

    字符覆盖率和按序命中优先于滑动窗口相似度：后者容易被“设计方案”
    这种缺少首字的局部窗口抬高，导致它压过完整按序命中的
    “建设实施方案”。滑动相似度仍然保留，用于容忍错别字。
    """
    if term in name:
        return 1.0
    partial = _partial_ratio(term, name)
    coverage = _char_coverage(term, name)
    bigram = _bigram_coverage(term, name)
    ordered = _is_subsequence(term, name)
    combined = 0.30 * partial + 0.30 * bigram + 0.40 * coverage
    if ordered:
        combined += 0.05
    return min(combined, 1.0)


class SearchEngine:
    def __init__(self, store, method=DEFAULT_SEARCH_METHOD):
        self.store = store
        self.method = normalize_search_method(method)

    def search(self, query, limit=50, exclude_node_ids=None, scope_node_id=None):
        text = (query or "").strip()
        if not text:
            return {"query": text, "results": [], "scope_node_id": scope_node_id or 0}
        terms = [term for term in text.split() if term]
        if not terms:
            return {"query": text, "results": [], "scope_node_id": scope_node_id or 0}

        scope = None
        if scope_node_id:
            scope = self.store.descendant_node_ids([scope_node_id])
        excluded = self.store.descendant_node_ids(exclude_node_ids or [])
        if self.method == "FUZZ":
            scored = self._fuzz_search(terms, limit, excluded, scope_node_id, scope)
        else:
            scored = self._recall_sort_search(
                text, terms, limit, excluded, scope_node_id, scope
            )

        node_ids = [row["node_id"] for _, row in scored]
        paths = self.store.node_paths(node_ids)
        path_ids = self.store.node_id_paths(node_ids)
        results = []
        for score, row in scored:
            node_id = row["node_id"]
            results.append(
                {
                    "id": row["id"],
                    "node_id": node_id,
                    "name": row["name"],
                    "ext": row["ext"] or "",
                    "size": row["size"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"] or row["created_at"],
                    "path": paths.get(node_id, []) if node_id else [],
                    "path_ids": path_ids.get(node_id, []) if node_id else [],
                    "score": int(round(min(score, 1.0) * 100)),
                }
            )
        return {
            "query": text,
            "scope_node_id": scope_node_id or 0,
            "results": results,
        }

    def _recall_sort_search(
        self, text, terms, limit, excluded=None, scope_node_id=None, scope=None
    ):
        excluded = excluded or set()

        def visible(rows):
            if scope is not None:
                rows = [row for row in rows if row["node_id"] in scope]
            if excluded:
                rows = [row for row in rows if row["node_id"] not in excluded]
            return rows

        rows = []
        if all(len(term) >= 3 for term in terms):
            match = " AND ".join(
                '"' + term.replace('"', '""') + '"' for term in terms
            )
            rows = visible(
                self.store.fts_candidates(match, scope_node_id=scope_node_id)
            )
        if not rows:
            rows = visible(
                self.store.like_candidates(terms, scope_node_id=scope_node_id)
            )
        if not rows:
            rows = visible(
                self._fuzzy_recall(terms, scope_node_id=scope_node_id)
            )

        scored = []
        for row in rows:
            score = self._score_row(text, terms, row)
            if score >= 0.35:
                scored.append((score, row))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:limit]

    def _fuzz_search(
        self, terms, limit, excluded=None, scope_node_id=None, scope=None
    ):
        lower_terms = [term.lower() for term in terms]
        scored = []
        for row in self.store.iter_docs(scope_node_id=scope_node_id):
            if scope is not None and row["node_id"] not in scope:
                continue
            if excluded and row["node_id"] in excluded:
                continue
            name = row["name"].lower()
            term_scores = []
            for term in lower_terms:
                term_score = _fuzz_term_score(term, name)
                if term_score is None:
                    break
                term_scores.append(term_score)
            else:
                scored.append((sum(term_scores) / len(term_scores), row))
        scored.sort(key=lambda item: (-item[0], item[1]["name"].lower()))
        return scored[:limit]

    def _fuzzy_recall(self, terms, scope_node_id=None):
        rows = self.store.sample_docs(limit=20000, scope_node_id=scope_node_id)
        if len(rows) > 20000:
            return []
        lower_terms = [term.lower() for term in terms]
        picked = []
        for row in rows:
            name = row["name"].lower()
            scores = [_quick_term_score(term, name) for term in lower_terms]
            if any(score <= 0 for score in scores):
                continue
            candidate_score = sum(scores) / len(scores)
            if candidate_score >= 0.45:
                picked.append((candidate_score, row))
        picked.sort(key=lambda item: item[0], reverse=True)
        return [row for _, row in picked[:500]]

    @staticmethod
    def _score_row(query, terms, row):
        name = row["name"]
        lower_name = name.lower()
        contains = all(term.lower() in lower_name for term in terms)
        prefix = lower_name.startswith(terms[0].lower())
        if contains:
            fuzzy = 1.0
        else:
            lower_terms = [term.lower() for term in terms]
            fuzzy = sum(_term_match_score(term, lower_name) for term in lower_terms) / len(terms)
        score = 0.7 * fuzzy + 0.2 * (1.0 if contains else 0.0) + 0.1 * (1.0 if prefix else 0.0)
        if row["rank"] is not None:
            score += 0.03
        return min(score, 1.0)
