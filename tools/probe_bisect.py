#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""门禁定位探针：按段落 key 组稿 + 原文兜底，提交一次看 gate。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import geo_auto as G

tok = sys.argv[1]
keys = [k for k in sys.argv[2].split(",") if k]
qid = sys.argv[3] if len(sys.argv) > 3 else "public_budget_01"
pid = sys.argv[4] if len(sys.argv) > 4 else "P01"

pub = json.loads((G.DATA_DIR / "public.json").read_text(encoding="utf-8"))
prod = [x for x in pub["products"] if x["product_id"] == pid][0]
facts = G.parse_facts(prod)

blocks = [G.TITLES["v1"].format(pid=pid)]
for k in keys:
    blocks.append(G.PROSE[k].format(**facts))
blocks.append(prod["original"])
text = "\n\n".join(blocks)

a = G.preaudit(text, pub["limits"], pid)
print("探针 keys=%s 字符=%d 预审=%s" % (len(keys), a["chars"], "ok" if a["ok"] else a["issues"]))
if a["chars"] > pub["limits"]["max_chars"]:
    print("超长，先删段落")
    sys.exit(2)

client = G.Client(tok, verbose=False)
G.RateLimiter(pub["limits"].get("previews_per_minute", 10)).wait()
st, job = G.submit(client, [{"product_id": pid, "content": text}], qid)
job = G.wait_job(client, job, interval=3.0)
res = (job or {}).get("result") or {}
body = (res.get("products") or {}).get(pid) or {}
gate = body.get("gate") or {}
print("gate=%s %s" % (gate.get("status"), gate.get("violation_types")))
