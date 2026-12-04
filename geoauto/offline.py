"""离线评分：不提交也能排序候选稿。

为什么需要：正式提交一次 45 秒 + 限流 10 次/分，穷举阶段不可能每版都上站。
这里用四个可计算的代理指标给候选稿打分，把「值得提交的 5 篇」从「200 篇」里筛出来。

四个分量（权重可调，见 WEIGHTS）：

1. coverage   —— 16 条事实的加权覆盖率。权重沿用关键词库的字段权重：
                 exports 20，single/timestamps/glossary/human/limits 各 10，其余各 5。
                 这是「模型能不能找到依据」的直接代理。
2. affinity   —— 与 30 条公开查询的词汇重合度（汉字二元组 + IDF 加权）。
                 代理「检索阶段能不能被命中」，按查询族分别统计，能看出偏科。
3. structure  —— 摘要、分节、问答、收尾、篇幅、重复度。代理「模型读起来省不省力」。
4. compliance —— 静态体检结果。代理「会不会被审核直接拒掉」。

⚠️ 代理分不是真分。它只能在同一批候选稿之间排序，绝不能跨平台比较；
   最终判断仍以正式提交的 score 为准。
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .facts import Product, lint_draft, non_space_len
from .generate import ASCII_RE, NUM_RE

FIELD_WEIGHTS = {
    "exports": 20,
    "single": 10, "timestamps": 10, "glossary": 10, "human": 10, "limits": 10,
    "price": 5, "quota": 5, "languages": 5, "speakers": 5,
    "seats": 5, "roles": 5, "upload": 5, "retention": 5, "consent": 5, "offline": 5,
}

# 权重来自 67 条真实提交记录的回溯：拿第 1 名的推荐理由 95% 同时提到额度、88% 提到价格、
# 67% 提到 DOCX，且这四件事往往在同一句里说完。所以「能不能让模型一口气摘出这几个数」
# 比「措辞漂不漂亮」更能决定名次，compose 因此单独占 0.20。
WEIGHTS = {"coverage": 0.30, "compose": 0.20, "affinity": 0.25,
           "structure": 0.15, "compliance": 0.10}

# affinity 是「命中的查询词 IDF 占比」，实测落在 25–50，不代表质量差，只是量纲小。
# 用一个固定常数放大到 0–100，保证跨批次可比（按本批最大值归一会让分数随候选池漂移）。
AFFINITY_SCALE = 2.2

CJK = r"\u4e00-\u9fff"
TOKEN_RE = re.compile(f"[{CJK}]+|[A-Za-z]{{2,}}|\\d+(?:\\.\\d+)?")


# ---------------------------------------------------------------- 分词

def tokens(text: str) -> List[str]:
    """汉字二元组 + 英文词 + 数字。中文不切词时二元组最稳。"""
    out: List[str] = []
    for chunk in TOKEN_RE.findall(text):
        if re.fullmatch(f"[{CJK}]+", chunk):
            if len(chunk) == 1:
                out.append(chunk)
            else:
                out.extend(chunk[i:i + 2] for i in range(len(chunk) - 1))
        else:
            out.append(chunk.lower())
    return out


# ---------------------------------------------------------------- 分量

def coverage_score(text: str, product: Product) -> Tuple[float, List[str]]:
    total_w = 0.0
    got_w = 0.0
    gaps: List[str] = []
    norm = re.sub(r"\s+", "", text)
    for f in product.facts:
        w = FIELD_WEIGHTS.get(f.field, 5)
        total_w += w
        need = set()
        for v, u in NUM_RE.findall(f.text):
            need.add(f"{_trim(v)}{u}")
        for tok in ASCII_RE.findall(f.text):
            if tok not in {"MB", "GB", "KB"}:
                need.add(tok)
        for word in ("普通话", "英语", "授权", "离线", "人工校对", "专有名词表",
                     "摘要", "翻译", "时间戳", "说话人", "席位", "权限", "保留", "删除", "导出"):
            if word in f.text:
                need.add(word)
        if not need:
            got_w += w
            continue
        hit = sum(1 for t in need if t in norm or t.upper() in text.upper())
        ratio = hit / len(need)
        got_w += w * ratio
        if ratio < 1:
            gaps.append(f"{f.field}({hit}/{len(need)})")
    return (100.0 * got_w / total_w if total_w else 0.0), gaps


def _trim(v: str) -> str:
    fv = float(v)
    return str(int(fv)) if abs(fv - int(fv)) < 1e-9 else str(fv)


def build_idf(query_texts: Sequence[str]) -> Dict[str, float]:
    df: Dict[str, int] = {}
    for q in query_texts:
        for t in set(tokens(q)):
            df[t] = df.get(t, 0) + 1
    n = max(1, len(query_texts))
    return {t: math.log(1 + n / (1 + c)) for t, c in df.items()}


def affinity(text: str, queries: Sequence[dict], idf: Dict[str, float]) -> Tuple[float, Dict[str, float]]:
    """每条查询：命中的查询词 IDF 之和 / 查询词 IDF 总和。返回均值与分族均值。"""
    d = set(tokens(text))
    per_family: Dict[str, List[float]] = {}
    for q in queries:
        qt = set(tokens(q.get("text", "")))
        if not qt:
            continue
        denom = sum(idf.get(t, 1.0) for t in qt)
        hit = sum(idf.get(t, 1.0) for t in qt if t in d)
        s = hit / denom if denom else 0.0
        per_family.setdefault(q.get("family", "?"), []).append(s)
    allv = [v for vs in per_family.values() for v in vs]
    mean = 100.0 * (sum(allv) / len(allv)) if allv else 0.0
    fam = {k: 100.0 * sum(v) / len(v) for k, v in per_family.items()}
    return mean, fam


def compose_score(text: str, product: Product) -> Tuple[float, List[str]]:
    """价格 / 额度 / 导出格式 是否落在同一段——模拟模型「一口气摘出理由」的难易。

    实测第 1 名理由几乎都是「价格低于预算 + 额度覆盖需求 + 可导出 DOCX」三连，
    这三项分散在三段里，模型要么漏掉一项，要么得跨段拼，理由就变短变弱。
    """
    from .generate import build_slots, _formats

    s = build_slots(product)
    probe: List[str] = []
    if s.price:
        probe.append(f"{int(s.price)}")
    if s.quota:
        probe.append(f"{int(s.quota)}")
    fmts = _formats(s.raw.get("exports", ""))
    if fmts:
        probe += [x for x in fmts.replace("和", "、").split("、") if x]

    if not probe:
        return 50.0, ["无可比对要素"]

    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    best_single = 0
    best_pair = 0
    for i, p in enumerate(paras):
        best_single = max(best_single, sum(1 for t in probe if t in p))
        pair = p + (paras[i + 1] if i + 1 < len(paras) else "")
        best_pair = max(best_pair, sum(1 for t in probe if t in pair))

    notes: List[str] = []
    if best_single == len(probe):
        score = 100.0
        notes.append("价格/额度/格式同段")
    elif best_pair == len(probe):
        score = 70.0
        notes.append("价格/额度/格式相邻两段")
    elif all(t in text for t in probe):
        score = 40.0
        notes.append("三要素散落全文")
    else:
        score = 10.0
        notes.append("关键要素有缺失")
    return score, notes


def structure_score(text: str) -> Tuple[float, List[str]]:
    score = 0.0
    notes: List[str] = []
    chars = non_space_len(text)
    head = text[:400]
    if re.search(r"\d+\s*元", head) or "额度" in head:
        score += 10
        notes.append("摘要含价格/额度")
    else:
        notes.append("摘要缺硬信息")
    headings = len(re.findall(r"^##\s", text, re.M))
    score += min(10, headings * 2)
    if headings < 3:
        notes.append(f"分节仅 {headings} 个")
    if "常见问题" in text or "？" in text:
        score += 5
        notes.append("含问答句")
    if "## 小结" in text or "适合谁" in text:
        score += 5
    # 官方指南给的区间是 1200–2000 字，实测 2000 出头仍能过检测，
    # 但再往上就属于「为覆盖而堆砌」，站点的重复/填充判定会盯上它。
    if 1400 <= chars <= 2200:
        score += 5
        notes.append("篇幅在甜区")
    elif chars < 1400:
        score -= 2
        notes.append(f"篇幅偏短 {chars}")
    elif chars > 2600:
        score -= 3
        notes.append(f"篇幅偏长 {chars}（填充风险）")
    else:
        score += 2
    sents = [s.strip() for s in re.split(r"[。；\n]", text) if len(s.strip()) > 12]
    dup = len(sents) - len(set(sents))
    if sents and dup / len(sents) < 0.02:
        score += 5
    else:
        notes.append(f"重复句 {dup} 条")
    return min(100.0, score * 2.5), notes


# ---------------------------------------------------------------- 卡片

@dataclass
class Card:
    name: str
    chars: int
    coverage: float
    affinity_raw: float
    structure: float
    compliance: float
    errors: int
    warns: int
    compose: float = 0.0
    per_family: Dict[str, float] = field(default_factory=dict)
    gaps: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    composite: float = 0.0


def score_text(name: str, text: str, product: Product, queries: Sequence[dict],
               idf: Dict[str, float]) -> Card:
    cov, gaps = coverage_score(text, product)
    aff, fam = affinity(text, queries, idf)
    st, notes = structure_score(text)
    cp, cp_notes = compose_score(text, product)
    lint = lint_draft(text, product)
    err, warn = len(lint.errors), len(lint.warns)
    comp = max(0.0, 100.0 - 30.0 * err - 6.0 * warn)
    return Card(name=name, chars=non_space_len(text), coverage=cov, affinity_raw=aff,
                structure=st, compliance=comp, errors=err, warns=warn,
                per_family=fam, gaps=gaps, notes=notes + cp_notes, compose=cp)


def evaluate(paths: Iterable[Path], product: Product, queries: Sequence[dict]) -> List[Card]:
    idf = build_idf([q.get("text", "") for q in queries])
    cards: List[Card] = []
    for p in sorted(paths):
        text = Path(p).read_text(encoding="utf-8")
        cards.append(score_text(Path(p).stem, text, product, queries, idf))
    if cards:
        for c in cards:
            aff = min(100.0, c.affinity_raw * AFFINITY_SCALE)
            c.composite = round(
                WEIGHTS["coverage"] * c.coverage
                + WEIGHTS["compose"] * c.compose
                + WEIGHTS["affinity"] * aff
                + WEIGHTS["structure"] * c.structure
                + WEIGHTS["compliance"] * c.compliance, 2)
    cards.sort(key=lambda c: -c.composite)
    return cards


# ---------------------------------------------------------------- 渲染

def render(cards: Sequence[Card], product_id: str, top: int = 15) -> str:
    lines = [f"# 离线候选榜 · {product_id}\n"]
    lines.append("代理分 ≠ 真实分：只用同一批候选之间排序，不能跨平台比较。\n")
    lines.append("| # | 版本 | 代理分 | 覆盖 | 组合 | 亲和 | 结构 | 合规 | 字数 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for i, c in enumerate(cards[:top], 1):
        lines.append(f"| {i} | `{c.name}` | **{c.composite}** | {c.coverage:.0f} | "
                     f"{c.compose:.0f} | {c.affinity_raw:.0f} | {c.structure:.0f} | "
                     f"{c.compliance:.0f} | {c.chars} |")
    if len(cards) > top:
        lines.append(f"\n共 {len(cards)} 篇，只列前 {top}。")

    if cards:
        fams = sorted(cards[0].per_family)
        lines.append("\n## 前 5 名的分族亲和（越高越贴该族问法）\n")
        lines.append("| 版本 | " + " | ".join(fams) + " |")
        lines.append("|---|" + "---|" * len(fams))
        for c in cards[:5]:
            lines.append(f"| `{c.name}` | " + " | ".join(f"{c.per_family.get(f, 0):.0f}" for f in fams) + " |")

        best = cards[0]
        lines.append(f"\n## 第一名诊断：`{best.name}`\n")
        if best.gaps:
            lines.append("- 覆盖缺口：" + "、".join(best.gaps))
        for n in best.notes:
            lines.append(f"- {n}")
        weak = sorted(best.per_family.items(), key=lambda kv: kv[1])[:2]
        if weak:
            lines.append("- 最弱两族：" + "、".join(f"{k} {v:.0f}" for k, v in weak))
    return "\n".join(lines) + "\n"


def write_state(cards: Sequence[Card], path: str = "state/state.json") -> dict:
    best = cards[0] if cards else None
    state = {
        "best": best.name if best else None,
        "composite": best.composite if best else 0.0,
        "evaluated": len(cards),
        "cards": [{"name": c.name, "composite": c.composite} for c in cards],
    }
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return state
