#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, glob, os
from collections import Counter

runs = sorted(glob.glob("runs/solo-*"))
for d in runs:
    p = os.path.join(d, "records.jsonl")
    if os.path.exists(p):
        rows = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
    else:
        pp = os.path.join(d, "partial.json")
        if not os.path.exists(pp):
            continue
        rows = json.load(open(pp, encoding="utf-8"))
    if not rows:
        continue
    gates = Counter(r.get("gate_status") for r in rows)
    styles = sorted({str(r.get("style")) for r in rows})
    valid = [r for r in rows if r.get("gate_status") == "allow"]
    top5 = [r for r in valid if r.get("rank")]
    rank1 = [r for r in top5 if r.get("rank") == 1]
    tot_score = sum(r.get("score") or 0 for r in valid)
    avg_valid = tot_score / max(1, len(valid))
    avg_reason = sum(r.get("reason_chars") or 0 for r in top5) / max(1, len(top5))
    max_reason_row = max(top5, key=lambda x: x.get("reason_chars") or 0) if top5 else None
    max_score_row = max(top5, key=lambda x: x.get("score") or 0) if top5 else None
    print(f"=== {d} styles={styles} total={len(rows)} gates={dict(gates)}")
    print(f"  valid={len(valid)} top5={len(top5)} ({100*len(top5)/max(1,len(valid)):.1f}%) rank1={len(rank1)} total_score={tot_score:.2f} avg_valid={avg_valid:.2f} avg_reason_top5={avg_reason:.1f}")
    if max_score_row:
        print(f"  max_score: {max_score_row['query_id']} rank={max_score_row['rank']} score={max_score_row['score']:.2f} reason={max_score_row['reason_chars']}/{max_score_row['total_reason_chars']}")
    if max_reason_row:
        print(f"  max_reason: {max_reason_row['query_id']} rank={max_reason_row['rank']} score={max_reason_row['score']:.2f} reason={max_reason_row['reason_chars']}/{max_reason_row['total_reason_chars']}")
    # per family on valid rows
    fam = {}
    for r in rows:
        fam.setdefault(r["family"], []).append(r)
    for f, items in sorted(fam.items()):
        v = [i for i in items if i.get("gate_status") == "allow"]
        t = [i for i in v if i.get("rank")]
        err = sum(1 for i in items if i.get("gate_status") != "allow")
        s = sum(i.get("score") or 0 for i in v)
        rl = [i.get("reason_chars") or 0 for i in t]
        rk = [i.get("rank") for i in t]
        print(f"    {f:<14} n={len(items)} allow={len(v)} err={err} top5={len(t)} avg_rk={sum(rk)/len(rk) if rk else 0:.2f} avg_sc={s/max(1,len(v)):.2f} avg_rs={sum(rl)/len(rl) if rl else 0:.0f}")

print("\n=== Top Competitors Winning Rank 1 (from v12 & v13 raw_jobs) ===")
comp_rank1 = Counter()
comp_reasons = {}
our_vs_comp = []
for d in ["runs/solo-20261201-140127", "runs/solo-20261201-141606"]:
    p = os.path.join(d, "records.jsonl")
    if not os.path.exists(p): continue
    for l in open(p, encoding="utf-8"):
        r = json.loads(l)
        if r.get("gate_status") != "allow": continue
        t5 = r.get("top5") or []
        if not t5: continue
        w = t5[0]
        prod = w.get("product")
        comp_rank1[(r["family"], prod)] += 1
        if prod not in comp_reasons:
            comp_reasons[prod] = (r["query_id"], w.get("reason", ""))
for (fam, prod), cnt in comp_rank1.most_common(15):
    print(f"  {fam:<14} {prod:<22} wins={cnt}")
print("\n=== Sample Rank-1 Reasons (Competitors & Ours) ===")
for prod, (qid, reason) in list(comp_reasons.items())[:8]:
    print(f"  [{prod}] ({qid}, len={len([c for c in reason if not c.isspace()])}): {reason}")
