# -*- coding: utf-8 -*-
"""搜索：FTS5 trigram 召回 + LIKE 短词兜底 + difflib 模糊重排。

排名公式：0.7 * 模糊相似度 + 0.2 * 命中全部词 + 0.1 * 前缀命中，
FTS 召回的结果额外加 0.03 作为排序优先权重。
"""

import difflib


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


class SearchEngine:
    def __init__(self, store):
        self.store = store

    def search(self, query, limit=50):
        text = (query or "").strip()
        if not text:
            return {"query": text, "results": []}
        terms = [term for term in text.split() if term]
        if not terms:
            return {"query": text, "results": []}

        rows = []
        if all(len(term) >= 3 for term in terms):
            match = " AND ".join(
                '"' + term.replace('"', '""') + '"' for term in terms
            )
            rows = self.store.fts_candidates(match)
        if not rows:
            rows = self.store.like_candidates(terms)
        if not rows:
            rows = self._fuzzy_recall(text)

        scored = []
        for row in rows:
            score = self._score_row(text, terms, row)
            if score >= 0.35:
                scored.append((score, row))
        scored.sort(key=lambda item: item[0], reverse=True)
        scored = scored[:limit]

        paths = self.store.node_paths(row["node_id"] for _, row in scored)
        results = []
        for score, row in scored:
            results.append(
                {
                    "id": row["id"],
                    "node_id": row["node_id"],
                    "name": row["name"],
                    "ext": row["ext"] or "",
                    "size": row["size"],
                    "path": paths.get(row["node_id"], []) if row["node_id"] else [],
                    "score": int(round(min(score, 1.0) * 100)),
                }
            )
        return {"query": text, "results": results}

    def _fuzzy_recall(self, query):
        rows = self.store.sample_docs(limit=20000)
        if len(rows) > 20000:
            return []
        query_lower = query.lower()
        picked = []
        for row in rows:
            quick = difflib.SequenceMatcher(
                None, query_lower, row["name"].lower()
            ).quick_ratio()
            if quick < 0.25:
                continue
            picked.append(row)
            if len(picked) >= 500:
                break
        return picked

    @staticmethod
    def _score_row(query, terms, row):
        name = row["name"]
        lower_name = name.lower()
        contains = all(term.lower() in lower_name for term in terms)
        prefix = lower_name.startswith(terms[0].lower())
        if contains:
            fuzzy = 1.0
        else:
            fuzzy = sum(_partial_ratio(term, name) for term in terms) / len(terms)
        score = 0.7 * fuzzy + 0.2 * (1.0 if contains else 0.0) + 0.1 * (1.0 if prefix else 0.0)
        if row["rank"] is not None:
            score += 0.03
        return min(score, 1.0)
