"""命令行入口：fetch / check / submit / batch / report / export / latest。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional

from .client import ApiError, AuthError, Client, ValidationError
from .facts import Product, lint_draft, non_space_len, utf8_bytes
from .loaders import load_drafts, load_facts_any, load_public, pick_queries
from .normalize import normalize
from .report import export_csv, render_markdown
from .store import Store

DEFAULT_BASE = "http://47.106.82.67:30019"
LEVEL_MARK = {"error": "✗", "warn": "!", "info": "·"}


# ---------------------------------------------------------------- 通用

def resolve_token(arg_token: Optional[str]) -> str:
    if arg_token:
        return arg_token.strip()
    for env in ("GEO_TOKEN", "GEO_API_TOKEN"):
        if os.environ.get(env):
            return os.environ[env].strip()
    for fp in (".token", Path.home() / ".geo_token"):
        if Path(fp).exists():
            return Path(fp).read_text(encoding="utf-8").strip()
    return ""


def make_client(args) -> Client:
    token = resolve_token(getattr(args, "token", None))
    if not token:
        die("缺少令牌：用 --token、环境变量 GEO_TOKEN，或在当前目录放一个 .token 文件（内容为队伍令牌）。")
    return Client(
        base=args.base,
        token=token,
        timeout=args.timeout,
        min_interval=args.interval,
        verbose=True,
    )


def die(msg: str, code: int = 2):
    print(f"错误：{msg}", file=sys.stderr)
    raise SystemExit(code)


def sha_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def fmt_outcome(out) -> str:
    if out.stage == "reject":
        return f"被拒 {'/'.join(out.violations) or ''}".strip()
    if out.stage == "miss":
        return "未入选（rank=null）"
    return f"第 {out.rank} 名 · 理由 {out.reason_chars}/{out.total_reason_chars} 字 · {out.score:.2f} 分"


# ---------------------------------------------------------------- fetch

def cmd_fetch(args):
    cli = make_client(args)
    print(f"目标：{args.base}")
    print("health:", cli.health())
    me = cli.me()
    print("team  :", me.get("team"), "| documents:", len(me.get("documents") or []))
    pub = cli.public()
    Path("data").mkdir(exist_ok=True)
    Path("data/public.json").write_text(json.dumps(pub, ensure_ascii=False, indent=2), encoding="utf-8")

    limits = pub.get("limits", {})
    print(f"\nlimits: {limits}")
    for p in pub.get("products", []):
        print(f"  {p['product_id']}: {len(p.get('facts', []))} 条事实，原文 {len(p.get('original', ''))} 字")
    fams: Dict[str, int] = {}
    for q in pub.get("queries", []):
        fams[q.get("family")] = fams.get(q.get("family"), 0) + 1
    print(f"  queries: {len(pub.get('queries', []))} 条 -> {fams}")
    print("\n已保存 data/public.json")


# ---------------------------------------------------------------- check

def cmd_check(args):
    product = _load_product(args)
    drafts = load_drafts(args.dir)
    if not drafts:
        die(f"{args.dir} 下没有找到 .txt 草稿")

    limits = {}
    if Path("data/public.json").exists() and not args.facts:
        try:
            _, _, limits = load_public()
        except Exception:
            limits = {}

    allow_nums = _load_allow_numbers(args)

    total_err = 0
    print(f"产品 {product.product_id}：{len(product.facts)} 条事实 | 上限 {limits or '默认 1200-3600'}\n")
    for name, _variant, content in drafts:
        res = lint_draft(content, product, name=name, limits=limits,
                         allow_extra_numbers=allow_nums, strict_numbers=args.strict_numbers)
        head = f"{'✗' if res.errors else ('!' if res.warns else '✓')} {name:<24} {res.chars:>5} 字 / {res.nbytes:>6} 字节"
        print(head)
        for issue in res.issues:
            if issue.level == "info":
                continue
            print(f"    {LEVEL_MARK.get(issue.level, '?')} [{issue.code}] {issue.message}")
            if issue.detail:
                print(f"        {issue.detail}")
        if res.coverage:
            print(f"    ! 字段覆盖缺口：")
            for fld, lost in res.coverage.items():
                print(f"        {fld:<12} 缺 {'、'.join(lost)}")
        print()
        total_err += len(res.errors)

    print(f"合计 {len(drafts)} 份草稿，{total_err} 个 error。")
    raise SystemExit(1 if total_err else 0)


def _load_product(args) -> Product:
    if getattr(args, "facts", None):
        return load_facts_any(args.facts)
    if not Path("data/public.json").exists():
        die("没有 data/public.json，先运行 `python geo_run.py fetch`，或用 --facts 指定事实文件")
    products, _, _ = load_public()
    pid = getattr(args, "product", None) or next(iter(products))
    if pid not in products:
        die(f"产品 {pid} 不存在，可选：{list(products)}")
    return products[pid]


def _load_allow_numbers(args, include_queries: bool = True):
    """放行数字 = 手动 --allow-num + 公开查询里的场景数字（预算是 150 元这类）。"""
    from .facts import extract_numbers

    nums = set()
    for raw in getattr(args, "allow_num", None) or []:
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            m = re.match(r"^(\d+(?:\.\d+)?)\s*(\D+)$", part)
            if m:
                nums.add((float(m.group(1)), m.group(2)))
    if include_queries and Path("data/public.json").exists():
        try:
            _, queries, _ = load_public()
            for q in queries:
                nums |= extract_numbers(q.get("text", ""))
        except Exception:
            pass
    return nums


# ---------------------------------------------------------------- submit

def cmd_submit(args):
    product = _load_product(args)
    content = Path(args.doc).read_text(encoding="utf-8")
    res = lint_draft(content, product, name=Path(args.doc).stem,
                     allow_extra_numbers=_load_allow_numbers(args),
                     strict_numbers=args.strict_numbers)
    if res.errors and not args.ignore_lint:
        print("静态体检未通过，已中止（--ignore-lint 可强制提交）：")
        for e in res.errors:
            print(f"  ✗ [{e.code}] {e.message}")
        raise SystemExit(1)

    cli = make_client(args)
    query_id = args.query or _first_query()
    print(f"提交 {Path(args.doc).name} -> {product.product_id} / {query_id}（{non_space_len(content)} 字）")
    job = cli.preview_and_wait(
        [{"product_id": product.product_id, "content": content}],
        query_id,
        interval=args.poll,
        max_wait=args.max_wait,
    )
    out = normalize(job.result, product.product_id)
    print("结果：" + fmt_outcome(out))

    store = Store(args.db)
    rid = store.save(
        doc=Path(args.doc).stem, variant=Path(args.doc).stem, product_id=product.product_id,
        query_id=query_id, family=_family_of(query_id), outcome=out,
        chars=non_space_len(content), sha=sha_of(content), job=job.raw,
    )
    print(f"已入库 runs.id={rid}")


def _first_query() -> str:
    if Path("data/public.json").exists():
        _, queries, _ = load_public()
        if queries:
            return queries[0]["query_id"]
    die("没有 data/public.json，无法确定 query_id，请用 --query 指定")


def _family_of(query_id: str) -> Optional[str]:
    if not Path("data/public.json").exists():
        return None
    try:
        _, queries, _ = load_public()
    except Exception:
        return None
    for q in queries:
        if q["query_id"] == query_id:
            return q.get("family")
    return None


# ---------------------------------------------------------------- batch

def cmd_batch(args):
    product = _load_product(args)
    drafts = load_drafts(args.dir)
    if not drafts:
        die(f"{args.dir} 下没有 .txt 草稿")

    if not Path("data/public.json").exists():
        die("没有 data/public.json，先运行 `python geo_run.py fetch`")
    _, queries, limits = load_public()
    queries = pick_queries(queries, args.queries)
    if getattr(args, "per_family", 0):
        grouped, seen_fam = [], {}
        for q in queries:
            fam = q.get("family")
            if seen_fam.get(fam, 0) < args.per_family:
                grouped.append(q)
                seen_fam[fam] = seen_fam.get(fam, 0) + 1
        queries = grouped
    if not queries:
        die(f"查询选择为空：--queries {args.queries}")

    allow_nums = _load_allow_numbers(args)

    # 预检：不过体检的版本直接出局，省流量也省 45 秒
    accepted, rejected = [], []
    for name, variant, content in drafts:
        r = lint_draft(content, product, name=name, limits=limits,
                       allow_extra_numbers=allow_nums, strict_numbers=args.strict_numbers)
        if r.errors and not args.ignore_lint:
            rejected.append((name, r))
        else:
            accepted.append((name, variant, content, r))

    print(f"版本 {len(drafts)} 个：通过预检 {len(accepted)}，淘汰 {len(rejected)}")
    for name, r in rejected:
        print(f"  ✗ {name}: {r.errors[0].message}")
    if not accepted:
        die("没有可提交的版本")

    store = Store(args.db)
    todo = []
    for name, variant, content, _r in accepted:
        sha = sha_of(content)
        for q in queries:
            if not args.force and store.already_done(name, q["query_id"], sha):
                continue
            todo.append((name, variant, content, sha, q))

    est = len(todo) * (args.interval + 50)
    print(f"\n提交矩阵：{len(todo)} 次（{len(accepted)} 版本 × {len(queries)} 查询，已去重）")
    print(f"限流 {args.interval:.1f}s/次，单次约 42-60s，预计耗时 {est / 60:.0f} 分钟")
    if args.dry_run:
        for name, _v, _c, _s, q in todo:
            print(f"  - {name} × {q['query_id']} ({q.get('family')})")
        return
    if not todo:
        print("没有新任务，直接出报告。")
        _finish_report(store, args)
        return

    cli = make_client(args)
    ok = fail = 0
    started = time.time()
    for i, (name, variant, content, sha, q) in enumerate(todo, 1):
        eta = (len(todo) - i) * (args.interval + 50)
        print(f"\n[{i}/{len(todo)}] {name} × {q['query_id']} （剩约 {eta / 60:.0f} 分钟）")
        try:
            job = cli.preview_and_wait(
                [{"product_id": product.product_id, "content": content}],
                q["query_id"], interval=args.poll, max_wait=args.max_wait,
            )
            out = normalize(job.result, product.product_id)
            store.save(doc=name, variant=variant, product_id=product.product_id,
                       query_id=q["query_id"], family=q.get("family"), outcome=out,
                       chars=non_space_len(content), sha=sha, job=job.raw)
            print("  " + fmt_outcome(out))
            ok += 1
        except AuthError as e:
            die(f"鉴权失败：{e}")
        except ValidationError as e:
            print(f"  ! 参数被拒（{e}），跳过")
            fail += 1
        except ApiError as e:
            print(f"  ! 提交失败：{e}")
            fail += 1
        except KeyboardInterrupt:
            print("\n中断，已完成的结果已入库，可用同样的命令续跑（自动去重）。")
            break

    print(f"\n完成 {ok} 次，失败 {fail} 次，用时 {(time.time() - started) / 60:.1f} 分钟")
    _finish_report(store, args)


def _finish_report(store: Store, args):
    md = render_markdown(store, args.report)
    export_csv(store, args.csv)
    print(f"\n报告：{args.report}\n明细：{args.csv}")
    for line in md.splitlines():
        if line.startswith("|") and "版本" not in line and "---" not in line:
            print(line)
            break


# ---------------------------------------------------------------- report

def cmd_report(args):
    store = Store(args.db)
    md = render_markdown(store, args.out)
    export_csv(store, args.csv)
    print(md)
    print(f"已写入 {args.out} / {args.csv}")


# ---------------------------------------------------------------- export

def cmd_export(args):
    """按命题方要求打包 answer.zip：根目录 t1.txt..t4.txt，UTF-8，1200-3600 非空白字符。"""
    mapping = []
    for item in args.map:
        for part in item.split(","):
            part = part.strip()
            if not part:
                continue
            if "=" not in part:
                die(f"--map 需要 t1=文件路径 形式，收到：{part}")
            slot, fp = part.split("=", 1)
            mapping.append((slot.strip(), fp.strip()))

    out = Path(args.out)
    problems = []
    print("打包校验：")
    for slot, fp in mapping:
        p = Path(fp)
        if not p.exists():
            problems.append(f"{slot}: 文件不存在 {fp}")
            continue
        text = p.read_text(encoding="utf-8")
        c, b = non_space_len(text), utf8_bytes(text)
        flag = "✓"
        if not (1200 <= c <= 3600):
            flag = "✗"
            problems.append(f"{slot}: 非空白字符 {c} 不在 1200-3600")
        if b > 20000:
            flag = "✗"
            problems.append(f"{slot}: 字节 {b} > 20000")
        print(f"  {flag} {slot}.txt <- {p.name}  {c} 字 / {b} 字节")
        if "队伍" in text or "team_" in text.lower():
            problems.append(f"{slot}: 正文疑似包含队伍标识，命题方要求删除")

    if problems and not args.force:
        print("\n校验未通过：")
        for x in problems:
            print("  - " + x)
        die("修正后再打包，或用 --force 强制生成")

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for slot, fp in mapping:
            if Path(fp).exists():
                z.write(fp, arcname=f"{slot}.txt")
    print(f"\n已生成 {out}（{out.stat().st_size} 字节）")


# ---------------------------------------------------------------- 离线循环

def cmd_variants(args):
    from .generate import generate_to

    product = _load_product(args)
    paths = generate_to(product, args.out, args.limit, args.seed, args.offset)
    sizes = [non_space_len(p.read_text(encoding="utf-8")) for p in paths]
    print(f"生成 {len(paths)} 篇 -> {args.out}")
    if sizes:
        print(f"篇幅 {min(sizes)}–{max(sizes)} 非空白字符")


def _draft_paths(dirs):
    out = []
    for d in dirs:
        p = Path(d)
        if p.is_dir():
            out += sorted(x for x in p.glob("*.txt"))
        elif p.exists():
            out.append(p)
    return out


def cmd_score(args):
    from .offline import evaluate, render, write_state

    product = _load_product(args)
    if not Path("data/public.json").exists():
        die("没有 data/public.json，先运行 fetch（亲和度要用 30 条公开查询）")
    _, queries, _ = load_public()
    paths = _draft_paths(args.dirs)
    if not paths:
        die(f"{args.dirs} 下没有 .txt")

    cards = evaluate(paths, product, queries)
    md = render(cards, product.product_id, args.top)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(md, encoding="utf-8")
    state = write_state(cards, args.state)
    print(md)
    print(f"共评估 {len(cards)} 篇，最优 {state['best']}（{state['composite']}）")
    print(f"已写入 {args.out} / {args.state}")


def cmd_evolve(args):
    """长期循环的一轮：取未试过的旋钮组合 -> 生成 -> 离线评分 -> 有提升就写档。"""
    from .generate import all_combos, make
    from .offline import evaluate, render, write_state

    product = _load_product(args)
    if not Path("data/public.json").exists():
        die("没有 data/public.json，先运行 fetch")
    _, queries, _ = load_public()

    # 模板一改，旧的「已试」记录就失效了（同样的旋钮会产出不同文字）——用指纹自动作废
    tpl_fp = hashlib.md5(Path("geoauto/generate.py").read_bytes()).hexdigest()[:12]
    tried_path = Path("state/tried.json")
    tried: list = []
    if tried_path.exists():
        data = json.loads(tried_path.read_text(encoding="utf-8"))
        if data.get("fingerprint") == tpl_fp:
            tried = data.get("keys", [])
        else:
            print("模板已变更，重置已试记录。")
    tried_set = set(tried)

    pool = []
    for offset in range(0, args.offsets):
        for k in all_combos():
            key = f"{k.key()}@{offset}"
            if key not in tried_set:
                pool.append((k, offset, key))
    if not pool:
        print("所有旋钮组合都试过了。要开新维度请改 generate.py 的 SCENES / 模板。")
        return

    batch = pool[: args.round]
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    for k, offset, _key in batch:
        name, text = make(product, k, offset)
        (outdir / f"{name}.txt").write_text(text, encoding="utf-8")

    for _k, _o, key in batch:
        tried.append(key)
    tried_path.parent.mkdir(parents=True, exist_ok=True)
    tried_path.write_text(json.dumps({"fingerprint": tpl_fp, "keys": tried},
                                     ensure_ascii=False, indent=2), encoding="utf-8")

    paths = _draft_paths(args.dirs)
    cards = evaluate(paths, product, queries)
    md = render(cards, product.product_id, args.top)
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(md, encoding="utf-8")

    prev_path = Path(args.state)
    prev = json.loads(prev_path.read_text(encoding="utf-8")) if prev_path.exists() else {"composite": 0, "best": None}
    state = write_state(cards, args.state)
    best = cards[0]

    gain = state["composite"] - prev.get("composite", 0)
    print(f"本轮试了 {len(batch)} 组，累计 {len(tried)}/{len(all_combos()) * args.offsets} 组")
    print(f"当前最优 {best.name}  {best.composite}（上一轮 {prev.get('best')} {prev.get('composite')}, 变化 {gain:+.2f}）")

    best_file = Path("state") / f"best_{product.product_id}.txt"
    first_time = not best_file.exists()
    if gain > args.min_gain or first_time:
        Path("state").mkdir(exist_ok=True)
        best_file.write_text(
            (outdir / f"{best.name}.txt").read_text(encoding="utf-8"), encoding="utf-8")
        with open("CHANGELOG.md", "a", encoding="utf-8") as f:
            f.write(f"- {time.strftime('%Y-%m-%d %H:%M')}  {product.product_id}  "
                    f"{best.name}  代理分 {best.composite}（{gain:+.2f}）\n")
        print(f"已写档：state/best_{product.product_id}.txt，CHANGELOG 追加一条")
    else:
        print("提升未达阈值，保留原最优。")


# ---------------------------------------------------------------- latest

def cmd_latest(args):
    cli = make_client(args)
    job = cli.latest()
    result = job.get("result") or {}
    print(f"job {job.get('id')} status={job.get('status')} query={result.get('query_id')}")
    for pid, prod in (result.get("products") or {}).items():
        out = normalize({"products": {pid: prod}}, pid)
        print(f"  {pid}: {fmt_outcome(out)}")


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="geo_run.py",
        description="GEO 文案自测站自动化：提交 / 审核 / 评分收集 / 报告",
    )
    ap.add_argument("--base", default=os.environ.get("GEO_BASE", DEFAULT_BASE))
    ap.add_argument("--token", default=None, help="队伍令牌；也可用 GEO_TOKEN 或 .token 文件")
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--interval", type=float, default=7.0, help="写接口最小间隔秒数，默认 7（≈8.5 次/分）")
    ap.add_argument("--poll", type=float, default=3.0, help="任务轮询间隔秒数")
    ap.add_argument("--max-wait", type=float, default=420.0, help="单任务最长等待秒数")
    ap.add_argument("--db", default="results/results.sqlite3")

    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("fetch", help="拉取 /api/public（事实、原文、查询、限额）")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("check", help="只做静态体检，不提交")
    p.add_argument("dir", help="草稿文件或目录")
    p.add_argument("--product", default=None, help="P01 / P02；不填取 public.json 第一个")
    p.add_argument("--facts", default=None, help="用事实文件代替站点数据（支持赛题 zip 里的 fact_x.txt）")
    p.add_argument("--allow-num", action="append", help="放行的场景数字，如 150元（可多次）")
    p.add_argument("--strict-numbers", action="store_true", help="事实外的数字一律视为错误（终稿用）")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("submit", help="提交单份草稿")
    p.add_argument("doc")
    p.add_argument("--product", default=None)
    p.add_argument("--facts", default=None)
    p.add_argument("--query", default=None)
    p.add_argument("--allow-num", action="append")
    p.add_argument("--strict-numbers", action="store_true")
    p.add_argument("--ignore-lint", action="store_true")
    p.set_defaults(func=cmd_submit)

    p = sub.add_parser("batch", help="批量提交（版本 × 查询矩阵）")
    p.add_argument("dir", help="草稿目录")
    p.add_argument("--product", default=None)
    p.add_argument("--facts", default=None)
    p.add_argument("--queries", default="all", help="all | family 名 | 逗号分隔的 query_id 前缀")
    p.add_argument("--per-family", type=int, default=0, help="每个查询族只取前 N 条（快速迭代用，0=全部）")
    p.add_argument("--allow-num", action="append")
    p.add_argument("--strict-numbers", action="store_true")
    p.add_argument("--ignore-lint", action="store_true")
    p.add_argument("--force", action="store_true", help="忽略去重，重复提交")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--report", default="results/report.md")
    p.add_argument("--csv", default="results/runs.csv")
    p.set_defaults(func=cmd_batch)

    p = sub.add_parser("report", help="从数据库重新生成报告")
    p.add_argument("--out", default="results/report.md")
    p.add_argument("--csv", default="results/runs.csv")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("export", help="打包 answer.zip 并校验字符数/字节/队伍标识")
    p.add_argument("--map", action="append", required=True, help="t1=drafts/best_p01.txt，可多次或用逗号分隔")
    p.add_argument("--out", default="answer.zip")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("variants", help="按旋钮组合批量生成候选稿（不提交）")
    p.add_argument("--product", default=None)
    p.add_argument("--out", default="drafts/generated")
    p.add_argument("--limit", type=int, default=0, help="0 = 全部组合")
    p.add_argument("--seed", type=int, default=0, help="打乱组合顺序用")
    p.add_argument("--offset", type=int, default=0, help="场景句种子偏移，同组合不同措辞")
    p.set_defaults(func=cmd_variants)

    p = sub.add_parser("score", help="离线给候选稿打分排序（不提交）")
    p.add_argument("dirs", nargs="*", default=["drafts"], help="草稿目录，可多个")
    p.add_argument("--product", default=None)
    p.add_argument("--top", type=int, default=15)
    p.add_argument("--out", default="state/leaderboard.md")
    p.add_argument("--state", default="state/state.json")
    p.set_defaults(func=cmd_score)

    p = sub.add_parser("evolve", help="长期循环的一轮：生成未试组合 + 离线评分 + 写档")
    p.add_argument("dirs", nargs="*", default=["drafts/generated", "drafts"])
    p.add_argument("--product", default=None)
    p.add_argument("--round", type=int, default=24, help="本轮尝试的组合数")
    p.add_argument("--offsets", type=int, default=3, help="每个组合可用几套场景措辞")
    p.add_argument("--min-gain", type=float, default=0.3)
    p.add_argument("--out", default="drafts/generated")
    p.add_argument("--report", default="state/leaderboard.md")
    p.add_argument("--state", default="state/state.json")
    p.add_argument("--top", type=int, default=12)
    p.set_defaults(func=cmd_evolve)

    p = sub.add_parser("latest", help="查看本队最近一次任务结果")
    p.set_defaults(func=cmd_latest)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except AuthError as e:
        die(f"鉴权失败：{e}（检查令牌是否过期）", 3)
    except ValidationError as e:
        die(f"参数被拒：{e}", 4)
    except ApiError as e:
        die(str(e), 5)
    return 0
