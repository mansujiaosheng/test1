#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从真实提交记录里挖规律。

数据来源：仓库另一条分支 feat/geo-auto-submit 的 runs/*/records.jsonl
每条记录含：query_id / family / product_id / rank / score / reason_chars / top5（含第 1 名理由原文）

能回答的问题：
1. 我们输在哪一族、平均名次多少；
2. 第 1 名的理由总在说什么（数字、格式、限制），即「什么事实最值钱」；
3. 理由字数和名次有没有关系。

用法：
    python tools/mine_real.py --ref origin/feat/geo-auto-submit --out docs/real_data.md
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
from collections import Counter, defaultdict
from typing import Dict, List

# 特征词：命中即说明该事实被写进了第 1 名的推荐理由
FEATURES = {
    "价格(元)": r"\d+\s*元",
    "额度(分钟)": r"\d+\s*分钟",
    "额度倍数/余量": r"(倍|余量|充足|宽裕)",
    "导出 DOCX": r"DOCX|Word",
    "导出 CSV": r"CSV|表格",
    "导出 SRT": r"SRT|字幕",
    "协作席位": r"席位|协作人数|几人",
    "人工核对": r"核对|复核|校对",
    "时间戳": r"时间戳|时间点|回听",
    "说话人": r"说话人|发言人|人物区分",
    "授权": r"授权",
    "留存/删除": r"保留|留存|删除",
    "联网限制": r"联网|离线",
    "预算对照": r"预算",
}


def git_show(ref: str, path: str) -> str:
    return subprocess.check_output(["git", "show", f"{ref}:{path}"], text=True)


def list_runs(ref: str) -> List[str]:
    out = subprocess.check_output(["git", "ls-tree", "--name-only", ref, "runs/"], text=True)
    return [line.strip().rstrip("/") for line in out.splitlines() if line.strip()]


def load_records(ref: str) -> List[dict]:
    recs: List[dict] = []
    for run_dir in list_runs(ref):
        try:
            raw = git_show(ref, f"{run_dir}/records.jsonl")
        except subprocess.CalledProcessError:
            continue
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            r["_run"] = run_dir.split("/")[-1]
            recs.append(r)
    return recs


def analyse(recs: List[dict]) -> dict:
    by_family: Dict[str, List[dict]] = defaultdict(list)
    ranks: List[int] = []
    scores: List[float] = []
    feat_hit: Counter = Counter()
    feat_total = 0
    rank_reason: Dict[int, List[int]] = defaultdict(list)
    rejected = 0

    for r in recs:
        if r.get("gate_status") != "allow":
            rejected += 1
            continue
        fam = r.get("family") or "?"
        by_family[fam].append(r)
        if r.get("rank"):
            ranks.append(int(r["rank"]))
        scores.append(float(r.get("score") or 0))
        if r.get("reason_chars"):
            rank_reason[int(r.get("rank") or 0)].append(int(r["reason_chars"]))
        top5 = r.get("top5") or []
        if top5:
            first = top5[0].get("reason", "")
            feat_total += 1
            for name, pat in FEATURES.items():
                if re.search(pat, first):
                    feat_hit[name] += 1

    fam_stats = {}
    for fam, rs in by_family.items():
        rr = [int(r["rank"]) for r in rs if r.get("rank")]
        fam_stats[fam] = {
            "n": len(rs),
            "hit_rate": len(rr) / len(rs) if rs else 0,
            "avg_rank": statistics.mean(rr) if rr else None,
            "avg_score": statistics.mean(float(r.get("score") or 0) for r in rs) if rs else 0,
            "rank1": sum(1 for x in rr if x == 1),
        }

    return {
        "total": len(recs),
        "rejected": rejected,
        "families": fam_stats,
        "mean_rank": statistics.mean(ranks) if ranks else None,
        "mean_score": statistics.mean(scores) if scores else 0,
        "total_score": sum(scores),
        "feature_rate": {k: feat_hit[k] / feat_total for k in FEATURES} if feat_total else {},
        "feature_total": feat_total,
        "reason_by_rank": {k: round(statistics.mean(v), 1) for k, v in sorted(rank_reason.items()) if v},
    }


def render(a: dict) -> str:
    L = ["# 真实提交数据里的规律\n"]
    L.append(f"- 有效记录 {a['total']} 条，审核被拒 {a['rejected']} 条")
    L.append(f"- 平均名次 {a['mean_rank']:.2f}，平均分 {a['mean_score']:.2f}，累计 {a['total_score']:.1f}\n")

    L.append("## 1. 分族表现\n")
    L.append("| 族 | 记录 | 入选率 | 平均名次 | 平均分 | 拿过第1 |")
    L.append("|---|---|---|---|---|---|")
    for fam, s in sorted(a["families"].items(), key=lambda kv: -(kv[1]["avg_score"])):
        rank = f"{s['avg_rank']:.2f}" if s["avg_rank"] else "-"
        L.append(f"| {fam} | {s['n']} | {s['hit_rate']*100:.0f}% | {rank} | {s['avg_score']:.2f} | {s['rank1']} |")

    L.append("\n## 2. 第 1 名理由里出现了什么（n=%d）\n" % a["feature_total"])
    L.append("| 特征 | 出现率 |")
    L.append("|---|---|")
    for k, v in sorted(a["feature_rate"].items(), key=lambda kv: -kv[1]):
        L.append(f"| {k} | {v*100:.0f}% |")

    L.append("\n## 3. 理由字数 vs 名次\n")
    L.append("| 名次 | 平均理由字数 |")
    L.append("|---|---|")
    for k, v in a["reason_by_rank"].items():
        L.append(f"| {k} | {v} |")
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="origin/feat/geo-auto-submit")
    ap.add_argument("--out", default="docs/real_data.md")
    args = ap.parse_args()

    recs = load_records(args.ref)
    if not recs:
        raise SystemExit("没读到记录，检查分支是否存在")
    a = analyse(recs)
    md = render(a)
    print(md)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"已写入 {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
