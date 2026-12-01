#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 GitHub REST API 把这个目录发布成仓库分支并发起 PR。

为什么不用 git push：本机 git 走 schannel + 本地代理时握手失败，而 curl 走同一代理正常，
所以全部改用 REST API（blobs -> trees -> commits -> refs -> pulls）。

用法：
    python scripts/open_pr.py --token <PAT> [--repo owner/name] [--branch 分支名]

PAT 需要 repo 权限。仓库为空时会先在默认分支打一个初始化提交，再从该提交拉分支。
"""

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com"
ROOT = Path(__file__).resolve().parent.parent

INCLUDE = [
    "geo_auto.py", "geo_capture.py", "README.md", ".gitignore",
    "tools/probe_bisect.py", "tools/probe_raw.py", "tools/poll_job.py",
    "data/public.json",
]
INCLUDE_DIRS = [("docs", (".md",)), ("runs", (".md", ".json", ".csv", ".jsonl"))]
EXCLUDE_PARTS = ("__pycache__", ".git", "probe_", "u1.txt", "u2.txt", "u3.txt")


def call(token, method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "User-Agent": "geo-auto-publisher",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


def collect():
    files = []
    for name in INCLUDE:
        p = ROOT / name
        if p.exists():
            files.append(p)
    for d, exts in INCLUDE_DIRS:
        base = ROOT / d
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.suffix not in exts:
                continue
            rel = p.relative_to(ROOT).as_posix()
            if any(x in rel for x in EXCLUDE_PARTS):
                continue
            files.append(p)
    uniq = {}
    for p in files:
        uniq[p.relative_to(ROOT).as_posix()] = p
    return uniq


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--token", required=True)
    ap.add_argument("--repo", default="mansujiaosheng/test1")
    ap.add_argument("--branch", default="feat/geo-auto-submit")
    ap.add_argument("--base", default="")
    ap.add_argument("--title", default="GEO 自测站：自动提交 / 审核 / 评分采集脚本与实测报告")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    owner, name = args.repo.split("/")
    st, repo = call(args.token, "GET", "/repos/%s" % args.repo)
    if st != 200:
        print("读取仓库失败：%s %s" % (st, repo))
        return 1
    base = args.base or repo.get("default_branch") or "main"

    st, head = call(args.token, "GET", "/repos/%s/git/ref/heads/%s" % (args.repo, base))
    if st == 404:
        print("默认分支还没有提交，先打初始化提交……")
        st, blob = call(args.token, "POST", "/repos/%s/git/blobs" % args.repo,
                        {"content": "# geo\n\nGEO 白盒练习与自动化提交工具仓库。\n",
                         "encoding": "utf-8"})
        st, tree = call(args.token, "POST", "/repos/%s/git/trees" % args.repo,
                        {"tree": [{"path": "README.md", "mode": "100644", "type": "blob",
                                   "sha": blob["sha"]}]})
        st, commit = call(args.token, "POST", "/repos/%s/git/commits" % args.repo,
                          {"message": "chore: 初始化仓库", "tree": tree["sha"]})
        st, ref = call(args.token, "POST", "/repos/%s/git/refs" % args.repo,
                       {"ref": "refs/heads/" + base, "sha": commit["sha"]})
        if st not in (200, 201):
            print("初始化失败：%s %s" % (st, ref))
            return 1
        base_sha = commit["sha"]
    else:
        base_sha = head["object"]["sha"]

    print("基线 %s = %s" % (base, base_sha[:10]))

    files = collect()
    print("待提交文件 %d 个：" % len(files))
    for rel in files:
        print("  ", rel)

    if args.dry_run:
        print("\n--dry-run：只列出文件，不写入")
        return 0

    tree = []
    for rel, p in files.items():
        raw = p.read_bytes()
        try:
            content = raw.decode("utf-8")
            encoding = "utf-8"
        except UnicodeDecodeError:
            content = base64.b64encode(raw).decode("ascii")
            encoding = "base64"
        st, blob = call(args.token, "POST", "/repos/%s/git/blobs" % args.repo,
                        {"content": content, "encoding": encoding})
        if st != 201:
            print("写入 blob 失败 %s：%s %s" % (rel, st, blob))
            return 1
        tree.append({"path": rel, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        print("  blob %s ok" % rel)

    st, newtree = call(args.token, "POST", "/repos/%s/git/trees" % args.repo,
                       {"tree": tree, "base_tree": None})
    if st != 201:
        print("建 tree 失败：%s %s" % (st, newtree))
        return 1

    msg = "feat(geo): 自动提交/审核/评分采集脚本与实测报告\n\n" \
          "- geo_auto.py：组稿、预审、批量提交、轮询、解析、汇总\n" \
          "- tools/：门禁二分探针与任务轮询工具\n" \
          "- docs/：抓包报告、关键词库、写作指南\n" \
          "- runs/：实测记录与 SUMMARY.md\n"
    st, commit = call(args.token, "POST", "/repos/%s/git/commits" % args.repo,
                      {"message": msg, "tree": newtree["sha"], "parents": [base_sha]})
    if st != 201:
        print("建提交失败：%s %s" % (st, commit))
        return 1
    print("提交 %s" % commit["sha"][:10])

    st, ref = call(args.token, "POST", "/repos/%s/git/refs" % args.repo,
                   {"ref": "refs/heads/" + args.branch, "sha": commit["sha"]})
    if st not in (200, 201):
        st, ref = call(args.token, "PATCH", "/repos/%s/git/refs/heads/%s" % (args.repo, args.branch),
                       {"sha": commit["sha"], "force": True})
        if st not in (200, 201):
            print("建分支失败：%s %s" % (st, ref))
            return 1
    print("分支 %s -> %s" % (args.branch, commit["sha"][:10]))

    st, pr = call(args.token, "POST", "/repos/%s/pulls" % args.repo,
                  {"title": args.title, "head": args.branch, "base": base,
                   "body": "自动化产出：GEO 自测站的自动提交、自动审核与评分采集脚本，附实测报告。\n\n"
                           "详见 README.md。"})
    if st == 201:
        print("\nPR 已创建：%s" % pr.get("html_url"))
        return 0
    if st == 422 and "already exists" in json.dumps(pr, ensure_ascii=False):
        st, pulls = call(args.token, "GET", "/repos/%s/pulls?state=open&head=%s:%s"
                         % (args.repo, owner, args.branch))
        if pulls:
            print("\nPR 已存在：%s" % pulls[0].get("html_url"))
            return 0
    print("\n建 PR 失败：%s %s" % (st, pr))
    return 1


if __name__ == "__main__":
    sys.exit(main())
