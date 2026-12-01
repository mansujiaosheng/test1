#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本地仓库内容通过 GitHub REST API 发布成一个 PR。

为什么不用 `git push`：本机到 github.com:443 不通（Connection reset），
但 api.github.com 可达。所以整条链路走 REST：blob -> tree -> commit -> ref -> pull。

用法：
    GH_TOKEN=ghp_xxx python tools/publish_github.py \
        --repo mansujiaosheng/test1 --branch feat/geo-auto --title "feat: ..."

令牌只从环境变量或 --token 读，不落盘、不进日志。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"


class Gh:
    def __init__(self, token: str, verbose: bool = True):
        self.token = token
        self.verbose = verbose

    def call(self, method: str, path: str, body: dict | None = None, ok404: bool = False):
        url = API + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", "Bearer " + self.token)
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("User-Agent", "geoauto-publish")
        if data:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read().decode()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            payload = e.read().decode("utf-8", "replace")
            if e.code == 404 and ok404:
                return None
            raise SystemExit(f"GitHub API {method} {path} -> {e.code}\n{payload[:800]}")


def tracked_files() -> list[str]:
    out = subprocess.check_output(["git", "ls-files"], text=True)
    return [line for line in out.splitlines() if line.strip()]


def build_tree(gh: Gh, owner: str, repo: str, base_tree: str | None) -> str:
    entries = []
    for path in tracked_files():
        raw = open(path, "rb").read()
        blob = gh.call("POST", f"/repos/{owner}/{repo}/git/blobs", {
            "content": base64.b64encode(raw).decode(),
            "encoding": "base64",
        })
        entries.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        if gh.verbose:
            print(f"  blob {path} ({len(raw)} B)")
    body = {"tree": entries}
    if base_tree:
        body["base_tree"] = base_tree
    tree = gh.call("POST", f"/repos/{owner}/{repo}/git/trees", body)
    return tree["sha"]


def current_head(gh: Gh, owner: str, repo: str, branch: str) -> str | None:
    ref = gh.call("GET", f"/repos/{owner}/{repo}/git/ref/heads/{branch}", ok404=True)
    return ref["object"]["sha"] if ref else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="mansujiaosheng/test1")
    ap.add_argument("--branch", default="feat/geo-auto")
    ap.add_argument("--base", default="main")
    ap.add_argument("--title", default="feat: GEO 自测站自动化提交与评分采集工具链")
    ap.add_argument("--body-file", default=".github-pr-body.md")
    ap.add_argument("--token", default=None)
    ap.add_argument("--mode", choices=["pr", "direct"], default="pr")
    ap.add_argument("--stub-base", action="store_true",
                    help="仓库为空时，先用一个 README 占位提交建立 base 分支，再开 PR")
    args = ap.parse_args()

    token = args.token or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise SystemExit("缺少令牌：设置 GH_TOKEN 或传 --token")

    owner, repo = args.repo.split("/", 1)
    gh = Gh(token)

    head_sha = current_head(gh, owner, repo, args.base)
    if head_sha is None and args.mode == "pr":
        if not args.stub_base:
            raise SystemExit(
                f"仓库 {args.repo} 还是空的（没有 {args.base} 分支）。\n"
                "空仓库无法直接开 PR，加 --stub-base 先建一个占位提交，或用 --mode direct 直接推主干。"
            )
        stub = gh.call("POST", f"/repos/{owner}/{repo}/git/blobs", {
            "content": base64.b64encode(
                "# test1\n\nGEO 文案自测实验仓库。\n".encode()).decode(),
            "encoding": "base64",
        })
        tree = gh.call("POST", f"/repos/{owner}/{repo}/git/trees", {
            "tree": [{"path": "README.md", "mode": "100644", "type": "blob", "sha": stub["sha"]}],
        })
        commit = gh.call("POST", f"/repos/{owner}/{repo}/git/commits", {
            "message": "chore: init repository", "tree": tree["sha"],
        })
        gh.call("POST", f"/repos/{owner}/{repo}/git/refs", {
            "ref": f"refs/heads/{args.base}", "sha": commit["sha"],
        })
        head_sha = commit["sha"]
        print(f"已建立 {args.base} = {head_sha[:8]}（占位提交）")

    print("上传文件 ...")
    tree_sha = build_tree(gh, owner, repo, head_sha)
    commit = gh.call("POST", f"/repos/{owner}/{repo}/git/commits", {
        "message": args.title, "tree": tree_sha,
        "parents": [head_sha] if head_sha else [],
    })
    print(f"commit {commit['sha'][:8]}")

    target = args.branch if args.mode == "pr" else args.base
    existing = current_head(gh, owner, repo, target)
    if existing:
        gh.call("PATCH", f"/repos/{owner}/{repo}/git/refs/heads/{target}", {
            "sha": commit["sha"], "force": True,
        })
    else:
        gh.call("POST", f"/repos/{owner}/{repo}/git/refs", {
            "ref": f"refs/heads/{target}", "sha": commit["sha"],
        })
    print(f"分支 {target} -> {commit['sha'][:8]}")

    if args.mode == "direct":
        print(f"已直接推送到 {args.base}：https://github.com/{args.repo}")
        return 0

    body = ""
    try:
        body = open(args.body_file, encoding="utf-8").read()
    except FileNotFoundError:
        pass
    pr = gh.call("POST", f"/repos/{owner}/{repo}/pulls", {
        "title": args.title, "head": target, "base": args.base, "body": body,
    })
    print(f"PR #{pr['number']}: {pr['html_url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
