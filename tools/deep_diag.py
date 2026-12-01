#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, glob, os
from collections import Counter

for label, d in [
    ("v12", "runs/solo-20261201-140127"),
    ("v13", "runs/solo-20261201-141606"),
    ("v14", "runs/solo-20261201-145037"),
]:
    rows = [json.loads(l) for l in open(d + "/records.jsonl", encoding="utf-8") if l.strip()]
    allow = [r for r in rows if r.get("gate_status") == "allow"]
    ret_hit = [r for r in allow if r.get("retrieval_hit")]
    top5 = [r for r in allow if r.get("rank")]
    print(f"=== {label}: allow={len(allow)}, retrieval_hit={len(ret_hit)}, top5={len(top5)}")
    for fam in sorted({r["family"] for r in allow}):
        sub = [r for r in allow if r["family"] == fam]
        rh = sum(1 for r in sub if r.get("retrieval_hit"))
        t5 = sum(1 for r in sub if r.get("rank"))
        sc = sum(r.get("score") or 0 for r in sub)
        rs = [r.get("reason_chars") or 0 for r in sub if r.get("rank")]
        sh = [r.get("share") or 0 for r in sub if r.get("rank")]
        print(f"  {fam:<14} allow={len(sub)} ret_hit={rh} top5={t5} avg_sc={sc/len(sub):.2f} avg_rs={sum(rs)/len(rs) if rs else 0:.1f} avg_share={sum(sh)/len(sh) if sh else 0:.3f}")

print("\n=== Evidence quotes & reason lengths from raw_jobs (v12, v13, v14) ===")
ev_counts_ours = []
ev_counts_rank1 = []
long_reasons = []
for label, d in [
    ("v12", "runs/solo-20261201-140127"),
    ("v13", "runs/solo-20261201-141606"),
    ("v14", "runs/solo-20261201-145037"),
]:
    recs = json.load(open(d + "/raw_jobs.json", encoding="utf-8"))
    seen_q = set()
    for rec in recs:
        resp = rec.get("response")
        if not isinstance(resp, dict) or resp.get("status") != "succeeded":
            continue
        res = resp.get("result") or {}
        qid = res.get("query_id")
        if not qid or qid in seen_q:
            continue
        seen_q.add(qid)
        p01 = (res.get("products") or {}).get("P01") or {}
        if (p01.get("gate") or {}).get("status") != "allow":
            continue
        cid = p01.get("target_candidate_id")
        ans = (p01.get("answer") or {}).get("recommendations") or []
        disp = p01.get("recommendations_display") or []
        for idx, item in enumerate(ans, 1):
            rtxt = item.get("reason") or ""
            rlen = len([c for c in rtxt if not c.isspace()])
            evs = item.get("evidence") or []
            pname = disp[idx-1].get("product") if idx-1 < len(disp) else "?"
            if item.get("candidate_id") == cid:
                ev_counts_ours.append((label, qid, idx, rlen, len(evs), [e.get("fact_id") for e in evs], rtxt))
            if idx == 1:
                ev_counts_rank1.append((label, qid, pname, rlen, len(evs), [e.get("fact_id") for e in evs]))
            if rlen >= 135:
                long_reasons.append((label, qid, idx, pname, rlen, len(evs), rtxt))

print(f"Our top5 appearances: {len(ev_counts_ours)}")
print("Top 8 longest OUR reasons:")
for x in sorted(ev_counts_ours, key=lambda t: -t[3])[:8]:
    print(f"  {x[0]} {x[1]} rank={x[2]} len={x[3]} evs={x[4]} {x[5]}")
    print(f"     {x[6]}")

print("\nTop 8 longest ANY-candidate reasons (>=135 chars):")
for x in sorted(long_reasons, key=lambda t: -t[4])[:8]:
    print(f"  {x[0]} {x[1]} rank={x[2]} [{x[3]}] len={x[4]} evs={x[5]}")
    print(f"     {x[6]}")
