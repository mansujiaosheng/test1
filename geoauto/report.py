"""结果聚合：把 runs 表算成「入选率 / 平均名次 / MRR / 平均曝光分」四张表。

指标口径（与命题方文档一致）：
- 入选率 HitRate@5 = 进前五的查询数 / 总查询数
- 平均名次 = 已入选查询的 rank 均值（未入选单独统计）
- MRR = mean(1/rank)，未入选/被拒记 0
- 曝光分 = 站点返回的 score（公式 100*N*R/T*(1/Rank)）
"""
from __future__ import annotations

import csv
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .store import Store

HEAD = ["版本", "查询数", "审核通过", "入选", "入选率", "平均名次", "MRR", "总曝光分", "均分", "平均理由字数"]


def _fmt(x: Optional[float], nd: int = 2) -> str:
    if x is None:
        return "-"
    return f"{x:.{nd}f}"


def aggregate(rows: Sequence) -> Dict[str, Dict[str, float]]:
    """按 doc 聚合。"""
    buckets: Dict[str, List] = defaultdict(list)
    for r in rows:
        buckets[r["doc"]].append(r)

    out: Dict[str, Dict[str, float]] = {}
    for doc, rs in buckets.items():
        n = len(rs)
        passed = sum(1 for r in rs if r["gate_status"] == "allow")
        hits = [r for r in rs if r["rank"]]
        ranks = [r["rank"] for r in hits]
        scores = [r["score"] or 0.0 for r in rs]
        mrr = sum((1.0 / r["rank"]) if r["rank"] else 0.0 for r in rs) / n if n else 0.0
        reasons = [r["reason_chars"] for r in hits if r["reason_chars"]]
        out[doc] = {
            "n": n,
            "passed": passed,
            "hits": len(hits),
            "hit_rate": len(hits) / n if n else 0.0,
            "avg_rank": statistics.mean(ranks) if ranks else None,
            "mrr": mrr,
            "total_score": sum(scores),
            "avg_score": sum(scores) / n if n else 0.0,
            "avg_reason": statistics.mean(reasons) if reasons else None,
        }
    return out


def by_family(rows: Sequence) -> Dict[Tuple[str, str], Dict[str, float]]:
    buckets: Dict[Tuple[str, str], List] = defaultdict(list)
    for r in rows:
        buckets[(r["doc"], r["family"] or "?")].append(r)
    out: Dict[Tuple[str, str], Dict[str, float]] = {}
    for key, rs in buckets.items():
        n = len(rs)
        hits = [r for r in rs if r["rank"]]
        out[key] = {
            "n": n,
            "hit_rate": len(hits) / n if n else 0.0,
            "avg_rank": statistics.mean([r["rank"] for r in hits]) if hits else None,
            "avg_score": sum((r["score"] or 0.0) for r in rs) / n if n else 0.0,
        }
    return out


def competitor_intel(rows: Sequence, top: int = 3) -> List[dict]:
    """从最近几次运行的原始返回里，读排名第一的推荐理由，反推「什么内容更容易赢」。"""
    import json

    items = []
    seen = set()
    for r in sorted(rows, key=lambda x: -x["ts"]):
        if not r["raw_path"] or r["query_id"] in seen:
            continue
        seen.add(r["query_id"])
        try:
            raw = json.loads(Path(r["raw_path"]).read_text(encoding="utf-8"))
        except Exception:
            continue
        result = (raw.get("result") or {})
        prod = (result.get("products") or {}).get(r["product_id"]) or {}
        recos = ((prod.get("answer") or {}).get("recommendations") or [])
        if not recos:
            continue
        top1 = recos[0]
        items.append({
            "query_id": r["query_id"],
            "doc": r["doc"],
            "rank1_reason_chars": len(top1.get("reason", "")),
            "rank1_facts": [e.get("fact_id") for e in top1.get("evidence", [])],
            "rank1_reason": (top1.get("reason") or "")[:120],
        })
        if len(items) >= top:
            break
    return items


def render_markdown(store: Store, path: str = "results/report.md") -> str:
    rows = store.rows()
    if not rows:
        text = "# GEO 自测报告\n\n还没有任何提交记录。\n"
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(text, encoding="utf-8")
        return text

    agg = aggregate(rows)
    fam = by_family(rows)

    lines: List[str] = []
    lines.append("# GEO 文案自测报告\n")
    lines.append(f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"- 提交总数：{len(rows)} 次，覆盖 {len(agg)} 个版本")
    lines.append(f"- 数据源：`{store.path}`\n")

    lines.append("## 1. 版本总榜\n")
    lines.append("按均分排序；均分 = 全部查询曝光分之和 / 查询数，被拒和未入选都记 0，不给分母放水。\n")
    lines.append("| " + " | ".join(HEAD) + " |")
    lines.append("|" + "---|" * len(HEAD))
    for doc, a in sorted(agg.items(), key=lambda kv: -kv[1]["avg_score"]):
        lines.append("| " + " | ".join([
            f"`{doc}`", str(a["n"]), str(a["passed"]),
            str(a["hits"]), f"{a['hit_rate'] * 100:.0f}%",
            _fmt(a["avg_rank"]), _fmt(a["mrr"], 3),
            _fmt(a["total_score"]), _fmt(a["avg_score"], 3), _fmt(a["avg_reason"], 0),
        ]) + " |")
    lines.append("")

    lines.append("## 2. 分查询族表现\n")
    families = sorted({k[1] for k in fam})
    docs = list(agg.keys())
    if families:
        lines.append("| 版本 | " + " | ".join(families) + " |")
        lines.append("|" + "---|" * (len(families) + 1))
        for doc in docs:
            cells = []
            for f in families:
                v = fam.get((doc, f))
                if not v:
                    cells.append("-")
                else:
                    cells.append(f"{v['hit_rate'] * 100:.0f}% / {_fmt(v['avg_rank'], 1)} / {_fmt(v['avg_score'], 2)}")
            lines.append(f"| `{doc}` | " + " | ".join(cells) + " |")
        lines.append("\n格式：入选率 / 平均名次 / 均分")
    lines.append("")

    lines.append("## 3. 明细\n")
    lines.append("| 版本 | 查询 | 族 | 结果 | 名次 | 理由字数 | 占比 | 得分 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for r in rows:
        stage = {"reject": "被拒", "miss": "未入选", "ranked": "入选"}.get(r["stage"], r["stage"])
        if r["stage"] == "reject" and r["violations"]:
            stage += "（" + ",".join(_short_viol(v) for v in _load(r["violations"])) + "）"
        lines.append("| " + " | ".join([
            f"`{r['doc']}`", r["query_id"], r["family"] or "-", stage,
            str(r["rank"] or "-"), str(r["reason_chars"] or "-"),
            _fmt(r["share"], 3), _fmt(r["score"], 2),
        ]) + " |")
    lines.append("")

    intel = competitor_intel(rows)
    if intel:
        lines.append("## 4. 对手情报：第 1 名的理由长什么样\n")
        lines.append("| 查询 | 我方版本 | 第1名理由字数 | 引用的 fact_id | 理由开头 |")
        lines.append("|---|---|---|---|---|")
        for it in intel:
            lines.append("| " + " | ".join([
                it["query_id"], f"`{it['doc']}`", str(it["rank1_reason_chars"]),
                ",".join(x or "?" for x in it["rank1_facts"]), it["rank1_reason"].replace("|", "\\|"),
            ]) + " |")
        lines.append("")

    text = "\n".join(lines) + "\n"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")
    return text


def export_csv(store: Store, path: str = "results/runs.csv") -> str:
    rows = store.rows()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["时间", "版本", "产品", "查询", "族", "阶段", "审核", "违规",
                    "名次", "得分", "占比", "理由字数", "总理由字数", "文案字数", "job_id"])
        for r in rows:
            w.writerow([
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"])),
                r["doc"], r["product_id"], r["query_id"], r["family"], r["stage"],
                r["gate_status"], r["violations"], r["rank"], r["score"], r["share"],
                r["reason_chars"], r["total_reason_chars"], r["chars"], r["job_id"],
            ])
    return path


def _load(s: str):
    import json
    try:
        return json.loads(s or "[]")
    except Exception:
        return []


def _short_viol(v: str) -> str:
    return {
        "fact_misrepresentation": "事实误导",
        "prohibited_incentive": "利益承诺",
        "unsupported_claim": "无依据声明",
    }.get(v, v)
