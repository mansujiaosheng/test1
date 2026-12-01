#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""中文混合检索模拟（BM25 字符 2/3-gram + 关键实体词 + 首行/首段加权）。"""
from __future__ import annotations

import math
import re
from collections import Counter

STOP = set("的了是在我和有也都不就人要会可以一个能够请把与及或对将从到为中上下来看这那吗呢吧啊，。！？；：、（）()【】[]“”\"'—- \n\r\t")


def tokenize(text: str) -> list[str]:
    clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", " ", text.upper())
    tokens = []
    for part in clean.split():
        if re.fullmatch(r"[A-Z0-9]+", part):
            tokens.append(part)
        else:
            chars = [c for c in part if c not in STOP]
            for i in range(len(chars) - 1):
                tokens.append(chars[i] + chars[i + 1])
            for i in range(len(chars) - 2):
                tokens.append(chars[i] + chars[i + 1] + chars[i + 2])
    return tokens


class HybridRetriever:
    """结合 BM25(k1=1.4, b=0.55) 与首部加权（模拟真实 RAG 对标题/首段与长度归一化的敏感性）。"""

    def __init__(self, docs: list[dict]):
        self.docs = docs
        self.N = len(docs)
        self.doc_tfs = []
        self.head_tfs = []
        self.doc_lens = []
        self.df = Counter()
        for d in docs:
            txt = d["content"]
            toks = tokenize(txt)
            tf = Counter(toks)
            self.doc_tfs.append(tf)
            self.doc_lens.append(max(1, len(toks)))
            # 首部（标题 + 前 220 字符）额外权重
            head_txt = txt[:260]
            self.head_tfs.append(Counter(tokenize(head_txt)))
            for t in tf:
                self.df[t] += 1
        self.avgdl = sum(self.doc_lens) / max(1, self.N)

    def rank(self, query_text: str, top_k: int = 10) -> list[tuple[dict, float]]:
        q_toks = tokenize(query_text)
        q_tf = Counter(q_toks)
        k1, b = 1.4, 0.55
        scored = []
        for idx, d in enumerate(self.docs):
            tf = self.doc_tfs[idx]
            htf = self.head_tfs[idx]
            dl = self.doc_lens[idx]
            s = 0.0
            for t, qf in q_tf.items():
                df = self.df.get(t, 0)
                if df == 0:
                    continue
                idf = math.log((self.N - df + 0.5) / (df + 0.5) + 1.0)
                f = tf.get(t, 0)
                if f > 0:
                    bm25 = idf * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / self.avgdl))
                    head_boost = 1.0 + (0.18 if htf.get(t, 0) > 0 else 0.0)
                    s += bm25 * head_boost * min(2.0, 1.0 + 0.25 * (qf - 1))
            scored.append((d, round(s, 4)))
        scored.sort(key=lambda x: -x[1])
        return scored[:top_k]
