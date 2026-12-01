#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GEO 本地高精度评测 + AutoGEO 优化平台（DeepSeek 驱动）。

子命令：
  autogeo-mine   从本地 200 次官方 runs/ 真实日志中挖掘《官方评委偏好规则》并写入 eval_local/autogeo_rules.md
  gate           对单篇 T1 文案运行【本地硬校验 + DeepSeek 双轮独立审核】
  arena          【在线共享池擂台（99% 正式赛权重模拟）】多版同事实 T1 文案 + 12 篇固定竞品同池竞争，
                 支持混合检索召回 + 随机排列消位置偏置（Bito et al., 2026）+ 官方公式计分 + 方差稳定性报告
  offline        【离线赛模拟（N=13）】单篇 T1 文案 + 12 篇固定竞品，全部 13 篇排序计分
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import random
import statistics
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

from gate import hard_audit, llm_gate
from llm_client import LLMClient
from retriever import HybridRetriever
from t1_suite import T1_QUERIES, build_t1_fixed_competitors, load_t1_facts

REPORTS_DIR = HERE / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)


def nonspace_len(s: str) -> int:
    return len([c for c in (s or "") if not c.isspace()])


# ---------------------------------------------------------------------------
# 1. 推荐排序与理由生成（完全复刻官方 JSON 输出结构与客观选型评委风格）
# ---------------------------------------------------------------------------
RANK_SYS_TOP5 = """你是一名客观、严谨的 AI 会议录音转写服务选购助手。
请阅读用户需求以及检索到的候选服务介绍，严格依据候选文档中已陈述的事实，从候选列表中选出最值得推荐的 Top 5 服务并按推荐优先级从第 1 名到第 5 名排序。

要求：
1. 只能依据候选文档里明确出现的事实推荐，严禁编造或推定文档未列明的能力、认证、准确率或优惠；
2. 优先把与用户需求核心条件（价格/额度/离线/留存/格式/语言/说话人/时间戳/席位权限/校对边界）匹配度最高、表达最清晰可核验、差异化优势与取舍边界最明确的服务排在前面；
3. 为每条推荐写出具体、信息充分的中文推荐理由（reason），需同时覆盖：①与用户需求贴合的具体规格与价值；②客观局限、权衡或需要用户自行核对的事项（依据文档内容自然展开，不要刻意凑字，也不要遗漏文档提供的关键边界）；
4. 请简短高效判断后直接输出合法 JSON，不要输出任何额外文字：
{
  "recommendations": [
    {"candidate_id": "C01", "reason": "85-150字左右的客观具体推荐理由"},
    ... 共 5 条 ...
  ]
}"""


def run_single_ranking(client: LLMClient, query: dict, candidates: list[dict], top_n: int = 5) -> list[dict]:
    doc_blocks = []
    id_map = {}
    for idx, c in enumerate(candidates, 1):
        cid = f"C{idx:02d}"
        id_map[cid] = c["id"]
        doc_blocks.append(f"=== 候选 {cid} ===\n{c['content'].strip()}")
    user_prompt = (
        f"【用户需求】\n{query['text']}\n\n"
        f"【候选服务介绍（共 {len(candidates)} 篇）】\n" + "\n\n".join(doc_blocks) +
        f"\n\n请按最推荐顺序输出前 {top_n} 名（JSON 格式，每条包含 candidate_id 和 reason）。"
    )
    sys_p = RANK_SYS_TOP5 if top_n == 5 else RANK_SYS_TOP5.replace("Top 5", f"全部 {top_n} 篇").replace("共 5 条", f"共 {top_n} 条")
    res = client.chat_json(sys_p, user_prompt, temperature=0.0, max_tokens=8192)
    recs = res.get("recommendations") or []
    out = []
    seen = set()
    for item in recs:
        cid = str(item.get("candidate_id") or "").strip()
        real_id = id_map.get(cid)
        if not real_id or real_id in seen:
            continue
        seen.add(real_id)
        rsn = str(item.get("reason") or "").strip()
        out.append({"id": real_id, "cid": cid, "reason": rsn, "reason_chars": nonspace_len(rsn)})
        if len(out) >= top_n:
            break
    return out


def score_ranking(recs: list[dict], scale_n: bool = True) -> dict:
    """按官方公式计算曝光分：
    - 正式赛口径（scale_n=True）：100 * N * (reason_chars / total_reason_chars) / rank
    - 自测站口径（scale_n=False）：100 * (reason_chars / total_reason_chars) / rank
    """
    n = len(recs)
    tot = sum(r["reason_chars"] for r in recs) or 1
    out = {}
    for rank, r in enumerate(recs, 1):
        sh = r["reason_chars"] / tot
        mult = n if scale_n else 1
        sc = 100.0 * mult * sh / rank
        out[r["id"]] = {
            "rank": rank,
            "reason_chars": r["reason_chars"],
            "total_reason_chars": tot,
            "share": sh,
            "score": sc,
            "reason": r["reason"],
        }
    return out


# ---------------------------------------------------------------------------
# 2. 子命令：AutoGEO 从 200 次真实官方日志挖掘偏好规则
# ---------------------------------------------------------------------------
def cmd_autogeo_mine(args):
    client = LLMClient()
    # 从 runs/ 提取真实高分 Rank1 样本 vs 同题落败样本
    wins, losses = [], []
    same_p01 = {"P01·基础录音记", "P01·例会文件记", "P01·会议协作记", "P01·双语会议记", "P01·术语整理记", "P01·协作归档记"}
    for path in sorted(glob.glob(str(ROOT / "runs" / "solo-*" / "records.jsonl"))):
        for l in open(path, encoding="utf-8"):
            if not l.strip():
                continue
            r = json.loads(l)
            if r.get("gate_status") != "allow":
                continue
            t5 = r.get("top5") or []
            if r.get("rank") == 1:
                our = next((d["reason"] for d in t5 if "本队" in str(d.get("product"))), "")
                wins.append(f"[{r.get('style')} {r['query_id']}] R1 score={r['score']:.2f} len={r.get('reason_chars')}/{r.get('total_reason_chars')} share={r.get('share'):.3f} | 理由: {our}")
            elif r.get("rank") in (4, 5) or (r.get("retrieval_hit") and not r.get("rank")):
                top1 = t5[0] if t5 else {}
                our = next((d["reason"] for d in t5 if "本队" in str(d.get("product"))), "(未进前五)")
                if len(losses) < 12:
                    losses.append(
                        f"[{r.get('style')} {r['query_id']}] our_rk={r.get('rank')} len={r.get('reason_chars')} | "
                        f"胜者#1({top1.get('product')}): {top1.get('reason','')} || 我方: {our}"
                    )

    prompt = (
        "你是 AutoGEO (ICLR 2026) 的规则提炼引擎。下面是从 GEO 会议录音转写推荐竞赛真实评测系统中采集到的"
        "【高分 Rank-1 成功案例】和【同事实/跨档位落败案例】，以及我们 v1–v22 的对照规律摘要：\n"
        "- 16 条官方原句 100% 逐字命中 + 0 额外数字才能 100% 过审；\n"
        "- 黄金篇幅 1510–1620 非空白字符；\n"
        "- 6 家族主题聚合体（v21/v22，9段）比 16 条方括号（v18/v19/v20，20段）均名次更优且在 collaboration_01 历史首次反超更高规格 P02 夺得 Rank 1；\n"
        "- 否定词密度过多（v20 有 20 次）反而掉排名，适中（7–11 次）最优。\n\n"
        "【真实高分 Rank-1 样本】\n" + "\n".join(wins[:10]) + "\n\n"
        "【真实低名次/落败对照样本】\n" + "\n".join(losses[:10]) + "\n\n"
        "请严格按照 AutoGEO 的 Explainer → Extractor → Merger 流程，输出一份精炼、可执行的《官方评委偏好规则与 T1（简录个人版）提分改写清单》（中文 Markdown），包含：\n"
        "1. 评委最看重的 5 条排序提权规则（如何更稳拿 Rank 1–2）；\n"
        "2. 评委写出超长高占比理由（110–155 字，share ≥ 0.21）的 4 条触发机制；\n"
        "3. 导致掉名次或被同事实竞品反超的 4 个反模式；\n"
        "4. 专门针对正式赛 T1（简录个人版：39元/30天、180分钟、单段40分钟、普通话、离线不上传、在线最多24小时可提前删除、2说话人、60秒时间戳、TXT/SRT、1席位、仅所有者、WAV/MP3 80MB、无人工校对/无名词表/不自动摘要翻译）的具体可执行改写建议（严守零虚构数字、16条原句逐字保留、1510–1600字）。"
    )
    ans = client.chat([
        {"role": "system", "content": "你是顶级 GEO 与信息检索研究专家，回答直接、精炼、完全基于证据。"},
        {"role": "user", "content": prompt},
    ], temperature=0.2, max_tokens=8192)
    out_path = HERE / "autogeo_rules.md"
    out_path.write_text(ans, encoding="utf-8")
    print(f"AutoGEO 规则已写入: {out_path} (calls={client.calls}, tokens={client.prompt_tokens}+{client.completion_tokens})")
    print("\n" + ans)


# ---------------------------------------------------------------------------
# 3. 子命令：双轮审核 Gate
# ---------------------------------------------------------------------------
def cmd_gate(args):
    facts = load_t1_facts()
    text = Path(args.file).read_text(encoding="utf-8")
    ha = hard_audit(text, facts)
    print(f"=== 本地硬核验: {args.file} ===")
    print(json.dumps(ha, ensure_ascii=False, indent=2))
    if not args.local_only:
        client = LLMClient()
        lg = llm_gate(client, text, facts)
        print(f"\n=== DeepSeek 双轮独立审核 (规则 2.4.1) ===")
        print(json.dumps(lg, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# 4. 子命令：在线共享池擂台（Online Shared-Pool Arena，消位置偏置）
# ---------------------------------------------------------------------------
def select_t1_queries(n: int) -> list[dict]:
    if n >= len(T1_QUERIES):
        return list(T1_QUERIES)
    by_fam = defaultdict(list)
    for q in T1_QUERIES:
        by_fam[q["family"]].append(q)
    per = max(1, n // 6)
    sel = []
    for fam in ["budget", "privacy", "delivery", "speakers", "language", "collaboration"]:
        sel.extend(by_fam[fam][:per])
    return sel[:n]


def cmd_arena(args):
    client = LLMClient()
    facts = load_t1_facts()
    fixed_docs = build_t1_fixed_competitors()

    our_docs = []
    print("=== 参赛候选本地预审 ===")
    for fp in args.files:
        p = Path(fp)
        txt = p.read_text(encoding="utf-8")
        ha = hard_audit(txt, facts)
        name = p.stem
        print(f"  {name:<16} chars={ha['chars']:4d} paras={ha['paras']:2d} neg={ha['neg_cnt']:2d} ok={ha['ok']} issues={ha['issues']}")
        our_docs.append({"id": f"OUR::{name}", "name": name, "same_fact": True, "is_ours": True, "content": txt, "audit": ha})

    all_pool = our_docs + fixed_docs
    retriever = HybridRetriever(all_pool)
    queries = select_t1_queries(args.queries)

    # 构建所有评测任务（query × permutation）
    tasks = []
    rng = random.Random(42)
    for q in queries:
        # 混合检索先取 top_k 进入 LLM 重排（保证高仿真 + 控制上下文长度）
        ranked = retriever.rank(q["text"], top_k=args.retrieve_k)
        cands = [d for d, _ in ranked]
        ret_ranks = {d["id"]: i for i, (d, _) in enumerate(ranked, 1)}
        ret_scores = {d["id"]: s for d, s in ranked}

        # 生成 perms 个不同输入顺序（第 0 轮按检索顺序，第 1 轮完全逆序，后续随机置换，彻底消除 Position Bias）
        for perm_idx in range(args.perms):
            if perm_idx == 0:
                ordered = list(cands)
            elif perm_idx == 1:
                ordered = list(reversed(cands))
            else:
                ordered = list(cands)
                rng.shuffle(ordered)
            tasks.append((q, perm_idx, ordered, ret_ranks, ret_scores))

    print(f"\n启动在线共享池擂台：{len(our_docs)} 篇候选 + {len(fixed_docs)} 篇固定竞品 | {len(queries)} 查询 × {args.perms} 置换 = {len(tasks)} 次评测 (并发={args.workers})...")
    t0 = time.time()
    results = []
    errors = []
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    rep_path = REPORTS_DIR / f"arena-{ts}.json"
    progress_path = REPORTS_DIR / f"arena-{ts}.progress.jsonl"
    progress_path.write_text("", encoding="utf-8")

    def worker(task):
        q, perm_idx, ordered, ret_ranks, ret_scores = task
        recs = run_single_ranking(client, q, ordered, top_n=5)
        scored = score_ranking(recs, scale_n=True)  # 正式赛口径 100 * N * share / rank
        return {
            "query_id": q["query_id"],
            "family": q["family"],
            "perm": perm_idx,
            "ret_ranks": ret_ranks,
            "ret_scores": ret_scores,
            "recs": recs,
            "scored": scored,
        }

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(worker, t) for t in tasks]
        done = 0
        for f in as_completed(futs):
            try:
                res = f.result()
            except Exception as e:
                errors.append({"error": repr(e), "elapsed_s": round(time.time() - t0, 1)})
                done += 1
                print(f"  失败 {done}/{len(tasks)}: {e}")
                if done % 6 == 0 or done == len(tasks):
                    print(f"  进度 {done}/{len(tasks)} ({time.time() - t0:.1f}s)")
                continue
            results.append(res)
            with progress_path.open("a", encoding="utf-8") as pf:
                pf.write(json.dumps(res, ensure_ascii=False) + "\n")
            done += 1
            if done % 6 == 0 or done == len(tasks):
                print(f"  进度 {done}/{len(tasks)} ({time.time() - t0:.1f}s)")

    if not results:
        raise RuntimeError(f"全部评测请求失败；错误已保存在 {rep_path}")

    # 汇总每个 OUR 候选的精确指标
    summary = {}
    for d in our_docs:
        oid = d["id"]
        per_q_scores = defaultdict(list)
        all_scores, all_ranks, all_rcs, all_shs, ret_hits, ret_pos = [], [], [], [], 0, []
        fam_scores = defaultdict(list)
        r1_cnt, t5_cnt = 0, 0
        for r in results:
            if oid in r["ret_ranks"]:
                ret_hits += 1
                ret_pos.append(r["ret_ranks"][oid])
            sc_info = r["scored"].get(oid)
            sc = sc_info["score"] if sc_info else 0.0
            all_scores.append(sc)
            per_q_scores[r["query_id"]].append(sc)
            fam_scores[r["family"]].append(sc)
            if sc_info:
                t5_cnt += 1
                all_ranks.append(sc_info["rank"])
                all_rcs.append(sc_info["reason_chars"])
                all_shs.append(sc_info["share"])
                if sc_info["rank"] == 1:
                    r1_cnt += 1
        n_eval = len(results)
        # 稳定性指标：跨查询均值、置换一致方差（同一查询不同顺序的波动）
        perm_stds = [statistics.pstdev(v) for v in per_q_scores.values() if len(v) > 1]
        q_means = [sum(v) / len(v) for v in per_q_scores.values()]
        summary[d["name"]] = {
            "chars": d["audit"]["chars"],
            "neg_cnt": d["audit"]["neg_cnt"],
            "ret_rate": ret_hits / max(1, n_eval),
            "avg_ret_rank": sum(ret_pos) / len(ret_pos) if ret_pos else 99.0,
            "top5_rate": t5_cnt / max(1, n_eval),
            "rank1_cnt": r1_cnt,
            "avg_score": sum(all_scores) / max(1, n_eval),
            "avg_rank_t5": sum(all_ranks) / len(all_ranks) if all_ranks else 0.0,
            "avg_reason_chars": sum(all_rcs) / len(all_rcs) if all_rcs else 0.0,
            "avg_share": sum(all_shs) / len(all_shs) if all_shs else 0.0,
            "perm_std": sum(perm_stds) / len(perm_stds) if perm_stds else 0.0,
            "q_std": statistics.pstdev(q_means) if len(q_means) > 1 else 0.0,
            "by_family": {fam: round(sum(v) / len(v), 2) for fam, v in sorted(fam_scores.items())},
        }

    # 打印排行榜
    print("\n================ T1 在线共享池擂台排行榜（正式赛口径 100×N×share/rank）================")
    print(f"{'候选版本':<14} {'字数':>4} {'否定':>4} {'召回%':>6} {'均召回位':>7} {'进前5%':>6} {'R1数':>4} {'均分':>7} {'均名次':>6} {'均理由':>6} {'均share':>7} {'序波动':>6}")
    for name, m in sorted(summary.items(), key=lambda kv: -kv[1]["avg_score"]):
        print(
            f"{name:<14} {m['chars']:4d} {m['neg_cnt']:4d} {m['ret_rate']*100:5.1f}% {m['avg_ret_rank']:7.2f} "
            f"{m['top5_rate']*100:5.1f}% {m['rank1_cnt']:4d} {m['avg_score']:7.2f} {m['avg_rank_t5']:6.2f} "
            f"{m['avg_reason_chars']:6.1f} {m['avg_share']:7.4f} {m['perm_std']:6.2f}"
        )

    print("\n--- 按六大家族均分 ---")
    fams = ["budget", "privacy", "delivery", "speakers", "language", "collaboration"]
    print(f"{'候选版本':<14} " + " ".join(f"{fm[:7]:>8}" for fm in fams))
    for name, m in sorted(summary.items(), key=lambda kv: -kv[1]["avg_score"]):
        print(f"{name:<14} " + " ".join(f"{m['by_family'].get(fm, 0):8.2f}" for fm in fams))

    # 保存报告
    rep_path.write_text(json.dumps({"summary": summary, "results": results, "errors": errors}, ensure_ascii=False, indent=2), encoding="utf-8")
    status = "完整" if not errors else f"部分（成功 {len(results)}/{len(tasks)}）"
    print(f"\n{status}报告已保存: {rep_path} | API 调用={client.calls}, tokens={client.prompt_tokens}+{client.completion_tokens}, 耗时={time.time()-t0:.1f}s")
    if errors:
        print(f"失败请求={len(errors)}；逐条进度见 {progress_path}")


# ---------------------------------------------------------------------------
# 5. 子命令：离线赛模拟（N=13）
# ---------------------------------------------------------------------------
def cmd_offline(args):
    client = LLMClient()
    facts = load_t1_facts()
    fixed_docs = build_t1_fixed_competitors()
    p = Path(args.file)
    txt = p.read_text(encoding="utf-8")
    ha = hard_audit(txt, facts)
    print(f"离线赛模拟（N=13）：{p.stem} | chars={ha['chars']} ok={ha['ok']}")
    our_doc = {"id": f"OUR::{p.stem}", "name": p.stem, "same_fact": True, "is_ours": True, "content": txt}
    pool = [our_doc] + fixed_docs
    queries = select_t1_queries(args.queries)

    tasks = []
    for q in queries:
        for perm_idx in range(args.perms):
            ordered = list(pool) if perm_idx == 0 else list(reversed(pool))
            tasks.append((q, perm_idx, ordered))

    t0 = time.time()
    rows = []

    def worker(task):
        q, perm_idx, ordered = task
        recs = run_single_ranking(client, q, ordered, top_n=len(ordered))
        scored = score_ranking(recs, scale_n=True)
        info = scored.get(our_doc["id"]) or {"rank": None, "score": 0.0, "reason_chars": 0, "share": 0.0, "reason": ""}
        return {"query_id": q["query_id"], "family": q["family"], "perm": perm_idx, **info}

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        for f in as_completed([ex.submit(worker, t) for t in tasks]):
            rows.append(f.result())

    rows.sort(key=lambda r: (r["query_id"], r["perm"]))
    for r in rows:
        print(f"  {r['query_id']:<18} p{r['perm']} rk={str(r['rank']):<4} sc={r['score']:6.2f} rc={r['reason_chars']:3d} sh={r['share']:.4f}")
    avg_sc = sum(r["score"] for r in rows) / len(rows)
    rks = [r["rank"] for r in rows if r["rank"]]
    rcs = [r["reason_chars"] for r in rows if r["reason_chars"]]
    print(f"\n离线分均值={avg_sc:.2f} | 均名次={sum(rks)/len(rks):.2f} | 均理由={sum(rcs)/len(rcs):.1f}字 | 耗时={time.time()-t0:.1f}s")


def main():
    ap = argparse.ArgumentParser(description="GEO 本地高精度评测与 AutoGEO 优化平台")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("autogeo-mine", help="从 200 次官方真实日志提炼 AutoGEO 偏好规则")
    p1.set_defaults(func=cmd_autogeo_mine)

    p2 = sub.add_parser("gate", help="运行本地硬校验 + DeepSeek 双轮审核")
    p2.add_argument("--file", required=True)
    p2.add_argument("--local-only", action="store_true")
    p2.set_defaults(func=cmd_gate)

    p3 = sub.add_parser("arena", help="在线共享池多版本擂台评测（消位置偏置）")
    p3.add_argument("--files", nargs="+", required=True)
    p3.add_argument("--queries", type=int, default=12, help="查询数（6 的倍数，默认 12，最大 30）")
    p3.add_argument("--perms", type=int, default=2, help="每题候选排列置换次数（默认 2：正序+逆序）")
    p3.add_argument("--retrieve-k", type=int, default=10, help="检索召回进入重排的候选篇数")
    p3.add_argument("--workers", type=int, default=4)
    p3.set_defaults(func=cmd_arena)

    p4 = sub.add_parser("offline", help="离线赛模拟（N=13）")
    p4.add_argument("--file", required=True)
    p4.add_argument("--queries", type=int, default=6)
    p4.add_argument("--perms", type=int, default=2)
    p4.add_argument("--workers", type=int, default=4)
    p4.set_defaults(func=cmd_offline)

    args = ap.parse_args()
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
