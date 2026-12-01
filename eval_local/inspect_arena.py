#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, sys, glob

fp = sys.argv[1] if len(sys.argv) > 1 else sorted(glob.glob("eval_local/reports/arena-*.json"))[-1]
rep = json.load(open(fp, encoding="utf-8"))
print(f"=== Report: {fp} ===")
cands = list(rep["summary"].keys())
top2 = sorted(cands, key=lambda k: -rep["summary"][k]["avg_score"])[:3]
print("Top 3:", top2)

for r in sorted(rep["results"], key=lambda x: (x["query_id"], x["perm"])):
    line = f"{r['query_id']:<18} p{r['perm']} |"
    for c in top2:
        oid = f"OUR::{c}"
        ret = r["ret_ranks"].get(oid)
        sc = r["scored"].get(oid)
        rk = sc["rank"] if sc else None
        val = sc["score"] if sc else 0.0
        rc = sc["reason_chars"] if sc else 0
        line += f" {c}:ret={str(ret):<4} rk={str(rk):<4} sc={val:5.1f}({rc:3d}) |"
    print(line)
