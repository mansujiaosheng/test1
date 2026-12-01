#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, os

q6 = [
    "public_budget_04",
    "public_speakers_01",
    "public_language_01",
    "public_collaboration_01",
    "public_delivery_01",
    "public_privacy_01",
]

sources = {
    "v12": ["runs/solo-20261201-140127/records.jsonl"],
    "v13": ["runs/solo-20261201-141606/records.jsonl"],
    "v14": ["runs/solo-20261201-145037/records.jsonl", "runs/solo-20261201-170421/records.jsonl"],
    "v18": ["runs/solo-20261201-170827/records.jsonl", "runs/solo-20261201-170827/partial.json"],
    "v19": ["runs/solo-20261201-171421/records.jsonl", "runs/solo-20261201-171421/partial.json"],
}

for name, paths in sources.items():
    by_q = {}
    for p in paths:
        if not os.path.exists(p):
            continue
        if p.endswith(".jsonl"):
            rows = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
        else:
            rows = json.load(open(p, encoding="utf-8"))
        for r in rows:
            if r.get("gate_status") == "allow" and r["query_id"] in q6:
                by_q[r["query_id"]] = r
    print(f"=== {name} (covered {len(by_q)}/6) ===")
    tot_sc, top5, rs_list, sh_list = 0.0, 0, [], []
    for q in q6:
        r = by_q.get(q)
        if not r:
            print(f"  {q:<24} MISSING")
            continue
        sc = r.get("score") or 0.0
        tot_sc += sc
        rk = r.get("rank")
        rs = r.get("reason_chars")
        sh = r.get("share") or 0.0
        if rk:
            top5 += 1
            rs_list.append(rs or 0)
            sh_list.append(sh)
        print(f"  {q:<24} rank={str(rk):<4} score={sc:6.2f} reason={str(rs):<3} share={sh:.3f}")
    avg_sc = tot_sc / max(1, len(by_q))
    avg_rs = sum(rs_list) / len(rs_list) if rs_list else 0.0
    avg_sh = sum(sh_list) / len(sh_list) if sh_list else 0.0
    print(f"  --> sum={tot_sc:.2f} avg={avg_sc:.2f} top5={top5}/{len(by_q)} avg_reason={avg_rs:.1f} avg_share={avg_sh:.3f}")
