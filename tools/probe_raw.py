#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给定纯文本文件直接提交，看 gate。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import geo_auto as G

tok, path = sys.argv[1], sys.argv[2]
qid = sys.argv[3] if len(sys.argv) > 3 else "public_budget_01"
pid = sys.argv[4] if len(sys.argv) > 4 else "P01"

pub = json.loads((G.DATA_DIR / "public.json").read_text(encoding="utf-8"))
text = Path(path).read_text(encoding="utf-8").strip()
a = G.preaudit(text, pub["limits"], pid)
print("chars=%d preaudit=%s" % (a["chars"], "ok" if a["ok"] else a["issues"]))
if a["chars"] > pub["limits"]["max_chars"]:
    sys.exit(2)

client = G.Client(tok, verbose=False)
G.RateLimiter(pub["limits"].get("previews_per_minute", 10)).wait()
st, resp = G.submit(client, [{"product_id": pid, "content": text}], qid)
job = (resp or {}).get("active_job") if st == 409 else resp
job = G.wait_job(client, job if isinstance(job, dict) else {})
body = (((job or {}).get("result") or {}).get("products") or {}).get(pid) or {}
gate = body.get("gate") or {}
print("gate=%s %s" % (gate.get("status"), gate.get("violation_types")))
