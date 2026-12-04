#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多检索器压力测试引擎（纯标准库，零额外依赖）。

提供 4 种互补检索模型，防止文案对单一检索假设过拟合：
  1. bm25_full     : 全文字符 2/3-gram + 字母数字 BM25 (k1=1.5, b=0.75) — 检验词法覆盖与长度惩罚
  2. bm25_head512  : 仅前 512 非空白字符 BM25 — 模拟 512-token 向量截断与强首部位置偏置
  3. chunk_max     : 按段落/滑动窗口切块（~320字），取最高命中块 + 次高块加权 — 模拟分块 RAG 检索
  4. hybrid_rrf    : Reciprocal Rank Fusion 融合 bm25_full + bm25_head512 + chunk_max + 语义同义概念扩展 — 模拟真实混合 RAG（BM25 + Dense Embedding）
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict

STOP = set(
    "的了是在我和有也都不就人要会可以一个能够请把与及或对将从到为中上下来看这那吗呢吧啊"
    "，。！？；：、（）()【】[]“”\"'—- \n\r\t·"
)

# 面向会议录音转写领域的标准职场同义概念词典（严格锚定官方 public.json 与 16 项固定事实语义，避免自造口语梗偏置）
CONCEPT_GROUPS: dict[str, tuple[str, ...]] = {
    "C_PRICE": ("价格", "费用", "预算", "月费", "收费", "元", "试用", "成本", "多付费", "有效期"),
    "C_QUOTA": ("额度", "分钟", "时长", "总时长", "总量", "小时", "录音量", "频率", "余量", "周期"),
    "C_SINGLE": ("单段", "单次", "最长", "上限", "切分", "分段", "长录音"),
    "C_UPLOAD": ("上传", "导入", "文件大小", "MB", "GB", "WAV", "MP3", "M4A", "FLAC", "OGG", "格式", "文件条件"),
    "C_EXPORT": ("导出", "交付", "下载", "输出", "TXT", "DOCX", "WORD", "PDF", "SRT", "VTT", "CSV", "JSON", "中英对照", "纯文本", "字幕", "文字稿", "可编辑", "可修改", "表格", "文档"),
    "C_LANG": ("普通话", "粤语", "英语", "英文", "日语", "韩语", "法语", "德语", "双语", "多语种", "外语", "语言", "语言范围"),
    "C_SPEAKER": ("说话人", "发言人", "发言者", "人物区分", "人物标签", "多人发言", "区分", "真实姓名", "真实身份"),
    "C_TIME": ("时间戳", "时间位置", "时间标记", "回听", "回查", "定位", "原录音", "开头反复"),
    "C_OFFLINE": ("离线", "本地", "不上传", "联网", "在线", "云端", "联网要求"),
    "C_RETENTION": ("保留", "留存", "删除", "提前删除", "手动删除", "到期", "保存期限", "临时保存", "归档", "清理"),
    "C_CONSENT": ("授权", "同意", "用途", "代办", "参会人员", "安全认证", "合规"),
    "C_SEATS": ("席位", "协作", "多人", "单人", "登录", "几人", "团队", "分工", "使用席位"),
    "C_ROLES": ("权限", "角色", "所有者", "管理员", "归档员", "编辑者", "审核者", "只读者", "查看", "编辑权限", "只读"),
    "C_HUMAN": ("人工校对", "校对", "人工核对", "复核", "核对", "准确率", "金额", "日期", "姓名", "会议结论"),
    "C_GLOSSARY": ("专有名词", "名词表", "词表", "词目", "术语", "缩写", "项目名称", "产品缩写", "同音词"),
    "C_AUTO": ("摘要", "行动项", "待办", "决议", "决议草稿", "纪要", "翻译", "草稿", "自动生成"),
}


def nonspace_head(text: str, limit: int = 512) -> str:
    out = []
    cnt = 0
    for ch in text:
        out.append(ch)
        if not ch.isspace():
            cnt += 1
            if cnt >= limit:
                break
    return "".join(out)


def tokenize_lexical(text: str) -> list[str]:
    clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", " ", (text or "").upper())
    tokens: list[str] = []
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


def extract_concepts(text: str) -> Counter:
    up = (text or "").upper()
    counts: Counter = Counter()
    for cid, terms in CONCEPT_GROUPS.items():
        hits = 0
        for term in terms:
            t_up = term.upper()
            if t_up in up:
                # 避免同一词过度堆砌，单术语最多计 2 次，鼓励多维自然同义覆盖
                hits += min(2, up.count(t_up))
        if hits > 0:
            counts[cid] = hits
    return counts


def split_chunks(text: str, max_chars: int = 340) -> list[str]:
    norm = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    paras = [p.strip() for p in re.split(r"\n+", norm) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if len(p) > max_chars:
            if buf:
                chunks.append(buf)
                buf = ""
            # 滑动窗口切片（步长 240，窗口 340）
            for i in range(0, len(p), 240):
                seg = p[i : i + max_chars]
                if len(seg) >= 40 or not chunks:
                    chunks.append(seg)
        elif len(buf) + len(p) + 1 <= max_chars:
            buf = (buf + "\n" + p).strip() if buf else p
        else:
            if buf:
                chunks.append(buf)
            buf = p
    if buf:
        chunks.append(buf)
    return chunks or [text or ""]


class _BM25Index:
    def __init__(self, token_lists: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.N = len(token_lists)
        self.tfs = [Counter(toks) for toks in token_lists]
        self.dls = [max(1, len(toks)) for toks in token_lists]
        self.avgdl = sum(self.dls) / max(1, self.N)
        self.df: Counter = Counter()
        for tf in self.tfs:
            for t in tf:
                self.df[t] += 1

    def score_all(self, q_tokens: list[str]) -> list[float]:
        q_tf = Counter(q_tokens)
        scores = [0.0] * self.N
        for t, qf in q_tf.items():
            df = self.df.get(t, 0)
            if df == 0:
                continue
            idf = math.log((self.N - df + 0.5) / (df + 0.5) + 1.0)
            q_w = min(2.0, 1.0 + 0.25 * (qf - 1))
            for idx in range(self.N):
                f = self.tfs[idx].get(t, 0)
                if f > 0:
                    dl = self.dls[idx]
                    scores[idx] += idf * (f * (self.k1 + 1.0)) / (
                        f + self.k1 * (1.0 - self.b + self.b * dl / self.avgdl)
                    ) * q_w
        return scores


class MultiRetriever:
    """六路融合检索器 v3.0：支持 hybrid_rrf / bm25_full / bm25_head512 / chunk_max / tfidf_full / tfidf_head512。"""

    MODES = ("hybrid_rrf", "bm25_full", "bm25_head512", "chunk_max", "tfidf_full", "tfidf_head512")

    def __init__(self, docs: list[dict]):
        self.docs = docs
        self.N = len(docs)
        # 与文档在池中位置无关的确定性同分打破键（避免同分时总偏向排在池首的我方文档）
        self._tiebreak = [
            hashlib.md5(str(d.get("id", i)).encode("utf-8")).hexdigest() for i, d in enumerate(docs)
        ]

        # 1. 全文 BM25 (b=0.75 标准长度归一化)
        full_toks = [tokenize_lexical(d["content"]) for d in docs]
        self.idx_full = _BM25Index(full_toks, k1=1.5, b=0.75)

        # 2. 前 512 字截断 BM25 (模拟 512-token embedding / 强首部权重)
        head_texts = [nonspace_head(d["content"], 512) for d in docs]
        head_toks = [tokenize_lexical(ht) for ht in head_texts]
        self.idx_head = _BM25Index(head_toks, k1=1.4, b=0.50)

        # 3. 段落分块 BM25 (模拟 Chunked RAG)
        chunk_toks: list[list[str]] = []
        self.doc_chunk_ids: list[list[int]] = []
        for d in docs:
            cids = []
            for ch in split_chunks(d["content"], max_chars=340):
                cids.append(len(chunk_toks))
                chunk_toks.append(tokenize_lexical(ch))
            self.doc_chunk_ids.append(cids)
        self.idx_chunk = _BM25Index(chunk_toks, k1=1.4, b=0.60)

        # 4. 概念语义余弦相似度
        self.doc_concepts = [extract_concepts(d["content"]) for d in docs]
        self.doc_concept_norms = [
            math.sqrt(sum(v * v for v in c.values())) or 1.0 for c in self.doc_concepts
        ]
        self.c_df: Counter = Counter()
        for c in self.doc_concepts:
            for k in c:
                self.c_df[k] += 1

        # 5 & 6. 字符 2-3gram Sublinear TF-IDF Cosine（全文 + 前512字截断，更真实模拟 Dense 语义密度与竖线/冗长稀释）
        self._tfidf_full_vec = None
        self._tfidf_full_mat = None
        self._tfidf_head_vec = None
        self._tfidf_head_mat = None
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            raw_full = [d["content"] or "" for d in docs]
            self._tfidf_full_vec = TfidfVectorizer(analyzer="char", ngram_range=(2, 3), sublinear_tf=True)
            self._tfidf_full_mat = self._tfidf_full_vec.fit_transform(raw_full)
            self._tfidf_head_vec = TfidfVectorizer(analyzer="char", ngram_range=(2, 3), sublinear_tf=True)
            self._tfidf_head_mat = self._tfidf_head_vec.fit_transform(head_texts)
        except Exception:
            pass

    def _score_tfidf(self, query_text: str, head: bool = False) -> list[float]:
        vec = self._tfidf_head_vec if head else self._tfidf_full_vec
        mat = self._tfidf_head_mat if head else self._tfidf_full_mat
        if vec is None or mat is None:
            return self.idx_head.score_all(tokenize_lexical(query_text)) if head else self.idx_full.score_all(tokenize_lexical(query_text))
        qv = vec.transform([query_text or ""])
        sims = (mat @ qv.T).toarray().ravel()
        return [float(x) for x in sims]

    def _score_chunk_max(self, q_tokens: list[str]) -> list[float]:
        ch_scores = self.idx_chunk.score_all(q_tokens)
        out = []
        for cids in self.doc_chunk_ids:
            vals = sorted((ch_scores[i] for i in cids), reverse=True)
            top1 = vals[0] if vals else 0.0
            top2 = vals[1] if len(vals) > 1 else 0.0
            out.append(top1 + 0.30 * top2)
        return out

    def _score_concept_sim(self, query_text: str) -> list[float]:
        qc = extract_concepts(query_text)
        if not qc:
            return [0.0] * self.N
        q_weights = {}
        for k, v in qc.items():
            idf = math.log((self.N + 1.0) / (self.c_df.get(k, 0) + 1.0)) + 1.0
            q_weights[k] = math.log1p(v) * idf
        q_norm = math.sqrt(sum(w * w for w in q_weights.values())) or 1.0

        scores = []
        for idx, dc in enumerate(self.doc_concepts):
            dot = 0.0
            for k, qw in q_weights.items():
                dv = dc.get(k, 0)
                if dv > 0:
                    dot += qw * math.log1p(dv)
            d_norm = math.sqrt(sum(math.log1p(v) ** 2 for v in dc.values())) or 1.0
            scores.append(dot / (q_norm * d_norm))
        return scores

    def _rank_from_scores(self, scores: list[float]) -> list[tuple[int, float]]:
        indexed = list(enumerate(scores))
        indexed.sort(key=lambda x: (-x[1], self._tiebreak[x[0]]))
        return indexed

    def rank(self, query_text: str, top_k: int = 10, mode: str = "hybrid_rrf") -> list[tuple[dict, float]]:
        q_tokens = tokenize_lexical(query_text)
        if mode == "bm25_full":
            ranked = self._rank_from_scores(self.idx_full.score_all(q_tokens))
            return [(self.docs[i], round(s, 4)) for i, s in ranked[:top_k]]
        if mode == "bm25_head512":
            ranked = self._rank_from_scores(self.idx_head.score_all(q_tokens))
            return [(self.docs[i], round(s, 4)) for i, s in ranked[:top_k]]
        if mode == "chunk_max":
            ranked = self._rank_from_scores(self._score_chunk_max(q_tokens))
            return [(self.docs[i], round(s, 4)) for i, s in ranked[:top_k]]
        if mode == "tfidf_full":
            ranked = self._rank_from_scores(self._score_tfidf(query_text, head=False))
            return [(self.docs[i], round(s, 4)) for i, s in ranked[:top_k]]
        if mode == "tfidf_head512":
            ranked = self._rank_from_scores(self._score_tfidf(query_text, head=True))
            return [(self.docs[i], round(s, 4)) for i, s in ranked[:top_k]]

        # 默认：hybrid_rrf v3.0（六路 RRF 融合：全文BM25 + 分块Max + TF-IDF全文余弦 + TF-IDF首512截断 + 首部BM25 + 概念语义）
        r_full = self._rank_from_scores(self.idx_full.score_all(q_tokens))
        r_head = self._rank_from_scores(self.idx_head.score_all(q_tokens))
        r_chunk = self._rank_from_scores(self._score_chunk_max(q_tokens))
        r_sem = self._rank_from_scores(self._score_concept_sim(query_text))
        r_tf_full = self._rank_from_scores(self._score_tfidf(query_text, head=False))
        r_tf_head = self._rank_from_scores(self._score_tfidf(query_text, head=True))

        rrf_k = 12.0
        weights = (
            (r_full, 0.25),
            (r_chunk, 0.25),
            (r_tf_full, 0.20),
            (r_tf_head, 0.15),
            (r_head, 0.10),
            (r_sem, 0.05),
        )
        fused = defaultdict(float)
        for rlist, w in weights:
            for pos, (doc_idx, _) in enumerate(rlist, 1):
                fused[doc_idx] += w / (rrf_k + pos)

        ranked = sorted(fused.items(), key=lambda x: (-x[1], self._tiebreak[x[0]]))
        return [(self.docs[i], round(s, 6)) for i, s in ranked[:top_k]]

    def rank_all_modes(self, query_text: str, top_k: int = 10) -> dict[str, list[tuple[dict, float]]]:
        return {m: self.rank(query_text, top_k=top_k, mode=m) for m in self.MODES}


# 兼容旧版 HybridRetriever 名称
class HybridRetriever(MultiRetriever):
    def rank(self, query_text: str, top_k: int = 10, mode: str = "hybrid_rrf") -> list[tuple[dict, float]]:
        return super().rank(query_text, top_k=top_k, mode=mode)
