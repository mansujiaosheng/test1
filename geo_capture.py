#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GEO 文案自测网站 —— 最小化抓包脚本

用法:
    python geo_capture.py --token 你的队伍令牌            # 只抓读接口
    python geo_capture.py --token 你的队伍令牌 --preview  # 额外跑一次完整提交并抓返回

输出:
    capture.log   人类可读的请求/响应流水（请求体、响应体、状态码、关键头）
    capture.json  结构化记录，便于后续比对
"""
import argparse
import json
import time
import urllib.request
import urllib.error
import uuid

BASE = "http://47.106.82.67:30019"
LOG_PATH = "capture.log"  # 兼容旧引用，实际由 --out 决定
JSON_PATH = "capture.json"

records = []


def mask(token):
    if not token:
        return "<none>"
    return token[:2] + "*" * max(0, len(token) - 4) + token[-2:] if len(token) > 4 else "***"


def call(method, path, token=None, body=None, timeout=25):
    url = BASE + path
    data = None
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            status, resp_headers = resp.status, dict(resp.headers)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        status, resp_headers = e.code, dict(e.headers)
    except Exception as e:  # 连接层错误
        raw, status, resp_headers = "", -1, {"error": str(e)}
    cost = time.time() - started

    try:
        parsed = json.loads(raw)
    except Exception:
        parsed = None

    rec = {
        "method": method,
        "path": path,
        "request_headers": {
            "Authorization": "Bearer " + mask(token) if token else None,
            "Content-Type": headers.get("Content-Type"),
        },
        "request_body": body,
        "status": status,
        "elapsed_s": round(cost, 2),
        "response_headers": {k: v for k, v in resp_headers.items()
                             if k.lower() in ("content-type", "content-length", "cache-control", "server")},
        "response_body": parsed if parsed is not None else raw,
    }
    records.append(rec)

    # 控制台摘要
    print(f"\n{'='*70}\n>>> {method} {path}  (token={mask(token)})")
    if body is not None:
        print("  ↑ 上传:", json.dumps(body, ensure_ascii=False)[:400])
    print(f"<<< {status}  {rec['elapsed_s']}s")
    preview = json.dumps(parsed, ensure_ascii=False) if parsed is not None else raw
    print("  ↓ 返回:", preview[:600])
    return parsed


def wait_job(job_id, token, max_wait=360):
    deadline = time.time() + max_wait
    last = None
    while time.time() < deadline:
        job = call("GET", f"/api/jobs/{job_id}", token)
        if not job:
            return last
        last = job
        print(f"  · job.status = {job.get('status')}")
        if job.get("status") not in ("queued", "running"):
            return job
        time.sleep(3)
    print(f"  ! 等待超时，任务仍在后台运行，可稍后用 id={job_id} 取回结果")
    return last


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--token", default="")
    ap.add_argument("--preview", action="store_true", help="真正提交一次练习，抓取完整返回")
    ap.add_argument("--query-id", default="", help="指定 query_id，默认取列表第一个")
    ap.add_argument("--product", default="", help="只提交某个产品（如 P01），默认全部")
    ap.add_argument("--content-file", default="", help="用该文件内容替换文案（UTF-8）")
    ap.add_argument("--out", default="capture", help="输出文件前缀，默认 capture")
    args = ap.parse_args()
    log_path = args.out + ".log"
    json_path = args.out + ".json"

    me = call("GET", "/api/me", args.token)
    public = call("GET", "/api/public", args.token)
    call("GET", "/api/jobs/latest", args.token)

    if args.preview and public and me:
        products = public.get("products", [])
        limits = public.get("limits", {})
        queries = public.get("queries", [])
        query_id = args.query_id or (queries[0]["query_id"] if queries else "")
        custom = ""
        if args.content_file:
            with open(args.content_file, encoding="utf-8") as cf:
                custom = cf.read().strip()
        docs = []
        for p in products:
            if args.product and p["product_id"] != args.product:
                continue
            content = custom or p.get("original", "")
            docs.append({"product_id": p["product_id"], "content": content})
        payload = {"documents": docs, "query_id": query_id}
        envelope = {"request_id": str(uuid.uuid4()), "payload": payload}
        print(f"\n[limits] {limits}")
        job = call("POST", "/api/jobs/preview", args.token, envelope)
        if job and job.get("id"):
            wait_job(job["id"], args.token)

    with open(log_path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(f"{r['method']} {r['path']} -> {r['status']} ({r['elapsed_s']}s)\n")
            f.write("  request_headers: " + json.dumps(r["request_headers"], ensure_ascii=False) + "\n")
            if r["request_body"] is not None:
                f.write("  request_body:\n" + json.dumps(r["request_body"], ensure_ascii=False, indent=2) + "\n")
            f.write("  response_headers: " + json.dumps(r["response_headers"], ensure_ascii=False) + "\n")
            f.write("  response_body:\n" + json.dumps(r["response_body"], ensure_ascii=False, indent=2) + "\n\n")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)
    print(f"\n已写入 {log_path} / {json_path}（共 {len(records)} 次请求）")


if __name__ == "__main__":
    main()
