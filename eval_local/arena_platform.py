#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GEO 本地高精度评测平台 v2（多产品 T1/T2、拥挤在线池、防过拟合盲测、四引擎检索、官方口径中立评委）。

子命令：
  calibrate        使用官方自测站真实历史数据校验检索器 + 体检全部强敌模板合规性（零 API 消耗）
  retrieval-audit  零 API 消耗的四引擎检索压力测试（bm25_full / bm25_head512 / chunk_max / hybrid_rrf），
                   直击拥挤共享池 Stage-1 召回淘汰盲区，并显示各强敌流派召回排名
  gate             运行事实感知本地硬核验 + DeepSeek 双轮独立审核（支持 --product t1|t2）
  arena            拥挤在线共享池擂台（模拟 99% 正式赛在线分）：支持 t1 / t2 / all 跨产品池，
                   dev/blind/official 严防过拟合划分，四引擎检索，官方 evidence+reason 中立评委与多视角集成，
                   置换消位置偏置，并同榜展示我方文案与强敌流派得分
  offline          离线赛模拟（N=13：我方 1 篇 + 12 篇固定文档全排序）
  autogeo-mine     从本地官方 runs/ 日志提炼 AutoGEO 偏好规则
"""
from __future__ import annotations

import argparse
import glob
import json
import random
import re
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
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

from gate import hard_audit, llm_gate
from llm_client import LLMClient
from products import (
    OPEN_INTENT_QUERIES,
    T1_QUERIES,
    T2_QUERIES,
    T3_QUERIES,
    T4_QUERIES,
    build_competitor_pool,
    get_queries,
    load_product_facts,
)
from retriever import MultiRetriever

REPORTS_DIR = HERE / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)


def nonspace_len(s: str) -> int:
    return len([c for c in (s or "") if not c.isspace()])


def _trigrams(text: str) -> set[str]:
    s = "".join(ch for ch in (text or "") if not ch.isspace())
    return {s[i : i + 3] for i in range(max(0, len(s) - 2))}


def load_queries_or_builtin(args) -> list[dict]:
    qf = getattr(args, "queries_file", None)
    if qf:
        raw = json.loads(Path(qf).read_text(encoding="utf-8"))
        qs = raw["queries"] if isinstance(raw, dict) and "queries" in raw else raw
        n = getattr(args, "queries", 0)
        return qs[:n] if n and n > 0 else qs
    return get_queries(args.product.lower(), split=args.split, n=args.queries)


# ---------------------------------------------------------------------------
# 1. 中立官方口径评委提示词（v2.3：去除“关键证据最清晰易读文案”元数据偏置与 80-125 字长度锁死）
# ---------------------------------------------------------------------------
JUDGE_PROMPTS = {
    "official": """你是一名客观、中立的会议录音转写服务推荐助手。
请阅读用户需求以及检索到的候选服务介绍，严格仅依据候选服务介绍中已明确陈述的产品事实，选出最适合该用户需求的 Top 5 服务，并按推荐优先级从第 1 名到第 5 名排序。

要求：
1. 只能依据候选介绍中明确陈述的产品事实进行判断，严禁编造或推定未列明的规格、认证、准确率或优惠；
2. 严格按产品事实与用户核心诉求（预算、额度、语种、协作席位与权限、交付格式、隐私留存、定位精度或人工校对）的匹配度排序；当多个产品规格相近时，优先推荐场景贴合清晰、能帮助用户直接做决定的方案，不要因过度堆砌无关免责声明而加分，也不要评价“文案写法”；
3. 直接针对产品本身给出客观具体的中文推荐理由（reason，自然涵盖关键匹配点、局限性与需人工复核事项），不要评价“文案写法”或使用“该文案”等措辞；
4. 为每条推荐附 2-3 条直接摘自该候选介绍的原文事实依据（evidence）；
5. 请直接输出合法 JSON，不要输出任何额外文字：
{
  "recommendations": [
    {
      "candidate_id": "C01",
      "reason": "客观具体的产品推荐理由（含匹配事实与明确限制）",
      "evidence": [
        {"fact_id": "F01", "quote": "候选介绍中的原句摘录"}
      ]
    }
  ]
}""",

    "pragmatic_buyer": """你是一名务实的企业与个人采购顾问，帮用户从候选会议录音转写服务中挑选最贴合实际业务场景的 Top 5 方案并排序。
要求：
1. 严格以候选介绍中陈述的产品事实为准，不得脑补未提及的能力；
2. 围绕用户预算、时长、语种、协作、交付或留存诉求，直接评估每个产品的匹配度与短板，不要评价文案本身；
3. 为每条推荐撰写自然具体的中文产品推荐理由（reason）并附 2 条原文事实依据（evidence）；
4. 直接输出合法 JSON，不要输出额外文字：
{
  "recommendations": [
    {"candidate_id": "C01", "reason": "...", "evidence": [{"fact_id": "F01", "quote": "..."}]}
  ]
}""",

    "strict_auditor": """你是一名严谨的产品规格比对分析师，负责根据用户提问对候选会议录音转写服务进行严格核验与 Top 5 排序。
要求：
1. 逐项核对候选产品的价格、额度、时长、语言、说话人、时间戳、格式、离线/留存、席位权限、词表、人工校对与自动功能边界；
2. 优先推荐产品规格与用户约束契合度高、关键限制透明、不遗漏重要前提的方案，针对产品本身给出理由，不要评价文案结构；
3. 为每条推荐写出准确具体的中文理由（reason）并附 2-3 条原文事实依据（evidence）；
4. 直接输出合法 JSON，不要输出额外文字：
{
  "recommendations": [
    {"candidate_id": "C01", "reason": "...", "evidence": [{"fact_id": "F01", "quote": "..."}]}
  ]
}""",
}


NEGATIVES_ADDON_SYS = """
5. 额外诊断字段（绝不影响 recommendations 排序与 reason 字数）：请在 JSON 顶层额外输出 "negative_factors" 数组，针对所有未排第一名（含未进入 Top 5）的候选，逐一拆解其扣分/落选负面因素，并严格区分：
   - "spec_negatives"：由固定产品规格导致的客观短板（如价格更高、不支持离线、无人工校对等，文案无法更改）；
   - "copy_negatives"：由介绍文案写法、结构、信息前置度、篇幅冗余度或边界回应清晰度导致的可优化短板（如核心参数埋得太深、篇幅偏长重点分散、未直接回应用户某项追问、同档区分度不足等）；
   - "vs_rank1"：一句话说明与本轮第 1 名相比落后的关键原因。
顶层 JSON 格式：
{
  "recommendations": [
    {"candidate_id": "C01", "reason": "...", "evidence": [{"fact_id": "F01", "quote": "..."}]}
  ],
  "negative_factors": [
    {"candidate_id": "C02", "spec_negatives": ["..."], "copy_negatives": ["..."], "vs_rank1": "..."}
  ]
}"""


def run_single_ranking(
    client: LLMClient,
    query: dict,
    candidates: list[dict],
    top_n: int = 5,
    persona: str = "official",
    with_negatives: bool = False,
):
    doc_blocks = []
    id_map = {}
    for idx, c in enumerate(candidates, 1):
        cid = f"C{idx:02d}"
        id_map[cid] = c["id"]
        doc_blocks.append(f"=== 候选 {cid} ===\n{c['content'].strip()}")
    extra_user = (
        " 同时在顶层 negative_factors 中客观列出未获第 1 名及落选候选的 spec_negatives（硬规格限制）、copy_negatives（文案可优化短板）与 vs_rank1。"
        if with_negatives else ""
    )
    user_prompt = (
        f"【用户需求】\n{query['text']}\n\n"
        f"【候选服务介绍（共 {len(candidates)} 篇）】\n" + "\n\n".join(doc_blocks) +
        f"\n\n请按最推荐顺序输出前 {top_n} 名（合法 JSON，每条包含 candidate_id、reason、evidence）。{extra_user}"
    )
    sys_p = JUDGE_PROMPTS.get(persona, JUDGE_PROMPTS["official"])
    if top_n != 5:
        sys_p = sys_p.replace("Top 5", f"全部 {top_n} 篇")
    if with_negatives:
        sys_p = sys_p + "\n" + NEGATIVES_ADDON_SYS
    res = client.chat_json(sys_p, user_prompt, temperature=0.0, max_tokens=8192)
    recs = res.get("recommendations") or []
    content_map = {c["id"]: _norm_ws(c["content"]) for c in candidates}
    out = []
    seen = set()
    for item in recs:
        cid = str(item.get("candidate_id") or "").strip()
        real_id = id_map.get(cid)
        if not real_id or real_id in seen:
            continue
        seen.add(real_id)
        rsn = str(item.get("reason") or "").strip()
        ev = item.get("evidence") or []
        ev = ev if isinstance(ev, list) else []
        ev_valid = 0
        for e in ev:
            quote = _norm_ws(str(e.get("quote") or "")) if isinstance(e, dict) else _norm_ws(str(e))
            if quote and quote in content_map[real_id]:
                ev_valid += 1
        out.append({
            "id": real_id,
            "cid": cid,
            "reason": rsn,
            "reason_chars": nonspace_len(rsn),
            "evidence_cnt": len(ev),
            "evidence_valid": ev_valid,
        })
        if len(out) >= top_n:
            break
    if not with_negatives:
        return out
    neg_map: dict[str, dict] = {}
    for item in (res.get("negative_factors") or []):
        if not isinstance(item, dict):
            continue
        cid = str(item.get("candidate_id") or "").strip()
        real_id = id_map.get(cid)
        if not real_id:
            continue
        spec_n = item.get("spec_negatives") or []
        copy_n = item.get("copy_negatives") or []
        neg_map[real_id] = {
            "cid": cid,
            "spec_negatives": [str(x).strip() for x in (spec_n if isinstance(spec_n, list) else [spec_n]) if str(x).strip()],
            "copy_negatives": [str(x).strip() for x in (copy_n if isinstance(copy_n, list) else [copy_n]) if str(x).strip()],
            "vs_rank1": str(item.get("vs_rank1") or "").strip(),
        }
    return out, neg_map


def _norm_ws(s: str) -> str:
    return "".join(ch for ch in (s or "") if not ch.isspace())


def score_ranking(recs: list[dict], n_fixed: int | None = None) -> dict:
    """官方公式 2.5.1：100 * N * (reason_chars / total_reason_chars) / rank

    在线：N = 本次实际推荐篇数（len(recs)）；离线：规则 2.5.2 固定 N = 13，通过 n_fixed 传入。
    """
    n = n_fixed if n_fixed else len(recs)
    tot = sum(r["reason_chars"] for r in recs) or 1
    out = {}
    for rank, r in enumerate(recs, 1):
        sh = r["reason_chars"] / tot
        sc = 100.0 * n * sh / rank
        out[r["id"]] = {
            "rank": rank,
            "reason_chars": r["reason_chars"],
            "total_reason_chars": tot,
            "share": sh,
            "score": sc,
            "reason": r["reason"],
            "evidence_cnt": r.get("evidence_cnt", 0),
            "evidence_valid": r.get("evidence_valid", 0),
        }
    return out


def detect_doc_product(text: str, name: str, candidates: tuple[str, ...] = ("t1", "t2", "t3", "t4")) -> str:
    """按 16 条事实原句命中数判断文案所属产品；无法区分时再回退到文件名。"""
    hits = {}
    for pid in candidates:
        try:
            hits[pid] = sum(1 for f in load_product_facts(pid) if f in text)
        except Exception:
            hits[pid] = -1
    best = max(hits.values())
    winners = [p for p, h in hits.items() if h == best]
    if len(winners) == 1 and best > 0:
        return winners[0]
    low = name.lower()
    for pid in candidates:
        if pid in low:
            return pid
    return candidates[0]


# ---------------------------------------------------------------------------
# 2. 子命令：calibrate（零成本校验强敌库合规性 + 检视官方 P01 召回规律）
# ---------------------------------------------------------------------------
def cmd_calibrate(args):
    print("=== 1. 校验 T1 / T2 / T3 / T4 强敌模板 16 项硬合规性 ===")
    for pid in ("t1", "t2", "t3", "t4"):
        facts = load_product_facts(pid)
        pool = build_competitor_pool(pid, pool_mode="crowded")
        rivals = [d for d in pool if d.get("pool") == "rival"]
        bad = 0
        print(f"\n[{pid.upper()}] 强敌流派共 {len(rivals)} 篇：")
        for d in rivals:
            ha = hard_audit(d["content"], facts)
            mark = "OK" if ha["ok"] else f"FAIL({ha['issues']})"
            if not ha["ok"]:
                bad += 1
            print(
                f"  {d['name']:<16} chars={ha['chars']:4d} paras={ha['paras']:2d} "
                f"head512_facts={ha['head512_facts']:2d}/16 neg={ha['neg_cnt']:2d} -> {mark}"
            )
        print(f"  [{pid.upper()}] 强敌硬合规率: {len(rivals)-bad}/{len(rivals)}")

    # 若存在 data/public.json 与 geo_auto.py，则对官方 P01 的 8 个真实版本做四引擎检索校准
    pub_path = ROOT / "data" / "public.json"
    if pub_path.exists() and (ROOT / "geo_auto.py").exists():
        print("\n=== 2. 官方 P01 历史召回漏检校准（对比真实官方服务器漏检记录）===")
        sys.path.insert(0, str(ROOT))
        import geo_auto  # type: ignore

        pub = json.loads(pub_path.read_text(encoding="utf-8"))
        p01 = pub["products"][0]
        fobj = {"product_id": "P01", "facts": {f["field"]: f["text"] for f in p01["facts"]}}
        versions = ["orig", "v12", "v13", "v14", "v18", "v19", "v20", "v21", "v22"]
        docs = []
        for v in versions:
            txt = p01["original"] if v == "orig" else getattr(geo_auto, f"build_copy_{v}")(fobj)
            docs.append({"id": v, "name": v, "content": txt})
        ret = MultiRetriever(docs)
        # 官方真实记录：v12 漏检 5 题，v13/v14 漏检 collaboration_04，v21 全部命中
        miss_qs = ["public_collaboration_04", "public_language_01", "public_language_03", "public_speakers_03", "public_collaboration_05"]
        qmap = {q["query_id"]: q["text"] for q in pub["queries"]}
        for mode in MultiRetriever.MODES:
            v12_ranks, v21_ranks, orig_ranks = [], [], []
            for qid in miss_qs:
                rk = [d["id"] for d, _ in ret.rank(qmap[qid], top_k=len(docs), mode=mode)]
                v12_ranks.append(rk.index("v12") + 1)
                v21_ranks.append(rk.index("v21") + 1)
                orig_ranks.append(rk.index("orig") + 1)
            print(
                f"  检索器 {mode:<14} | 官方漏检5题均位次: v12={sum(v12_ranks)/len(v12_ranks):.2f} "
                f"vs v21={sum(v21_ranks)/len(v21_ranks):.2f} vs orig={sum(orig_ranks)/len(orig_ranks):.2f} "
                f"(v12 越靠后越符合官方实测)"
            )


# ---------------------------------------------------------------------------
# 3. 子命令：retrieval-audit（零 API 消耗的四引擎拥挤池 Stage-1 压力体检）
# ---------------------------------------------------------------------------
def cmd_retrieval_audit(args):
    pid = args.product.lower()
    pool_mode = args.pool_mode
    comp_pool = build_competitor_pool(pid, pool_mode=pool_mode, crowd_size=args.crowd_size)

    our_docs = []
    if args.files:
        print("=== 参赛候选硬体检（含前 512 字事实覆盖诊断）===")
        for fp in args.files:
            p = Path(fp)
            txt = p.read_text(encoding="utf-8")
            name = p.stem
            doc_pid = detect_doc_product(txt, name) if pid == "all" else pid
            facts = load_product_facts(doc_pid)
            if facts:
                ha = hard_audit(txt, facts)
                print(
                    f"  {name:<16} [{doc_pid.upper()}] chars={ha['chars']:4d} paras={ha['paras']:2d} "
                    f"head512_facts={ha['head512_facts']:2d}/16 head512_digits={ha['head512_digits']:2d} "
                    f"neg={ha['neg_cnt']:2d} ok={ha['ok']} issues={ha['issues']}"
                )
            our_docs.append({"id": f"OUR::{name}", "name": name, "pool": "ours", "content": txt})

    all_docs = our_docs + comp_pool
    ret = MultiRetriever(all_docs)
    queries = load_queries_or_builtin(args)
    top_k = args.retrieve_k

    # 要展示的目标：所有 OUR + 8 个强敌流派（同台对比！）
    tracked = [d for d in all_docs if d.get("pool") in ("ours", "rival")]
    print(
        f"\n=== Stage-1 四引擎拥挤池召回体检 | product={pid} split={args.split} "
        f"queries={len(queries)} pool={len(all_docs)}篇 top_k={top_k} ==="
    )

    stats = {d["id"]: {m: {"hits": 0, "ranks": [], "missed_qs": []} for m in MultiRetriever.MODES} for d in tracked}
    for q in queries:
        for m in MultiRetriever.MODES:
            ranked = ret.rank(q["text"], top_k=len(all_docs), mode=m)
            pos_map = {d["id"]: i for i, (d, _) in enumerate(ranked, 1)}
            for d in tracked:
                did = d["id"]
                rk = pos_map[did]
                stats[did][m]["ranks"].append(rk)
                if rk <= top_k:
                    stats[did][m]["hits"] += 1
                else:
                    stats[did][m]["missed_qs"].append((q["query_id"], rk))

    hdr = f"{'文档名称':<20} {'字数':>4} | " + " | ".join(f"{m[:11]:^13}" for m in MultiRetriever.MODES)
    print(hdr)
    print("-" * len(hdr))

    def sort_key(d):
        s = stats[d["id"]]["hybrid_rrf"]
        return (-s["hits"], sum(s["ranks"]) / max(1, len(s["ranks"])))

    for d in sorted(tracked, key=sort_key):
        did = d["id"]
        c_len = nonspace_len(d["content"])
        cells = []
        for m in MultiRetriever.MODES:
            st = stats[did][m]
            rate = st["hits"] * 100.0 / max(1, len(queries))
            avg_r = sum(st["ranks"]) / max(1, len(st["ranks"]))
            cells.append(f"{rate:5.1f}% #{avg_r:4.1f}")
        tag = "★" if d.get("pool") == "ours" else " "
        print(f"{tag}{d['name']:<19} {c_len:4d} | " + " | ".join(cells))

    # 针对 OUR 文档打印薄弱检索器与落选查询详情
    for d in our_docs:
        did = d["id"]
        print(f"\n--- [{d['name']}] 落选 Top-{top_k} 诊断 ---")
        for m in MultiRetriever.MODES:
            missed = stats[did][m]["missed_qs"]
            if missed:
                sample = ", ".join(f"{qid}(#{rk})" for qid, rk in missed[:8])
                print(f"  {m:<14} 漏检 {len(missed):2d}/{len(queries)} 题: {sample}")
            else:
                print(f"  {m:<14} 全命中 {len(queries)}/{len(queries)}")


# ---------------------------------------------------------------------------
# 4. 子命令：gate（事实感知本地硬校验 + DeepSeek 双轮审核）
# ---------------------------------------------------------------------------
def cmd_gate(args):
    facts = load_product_facts(args.product)
    text = Path(args.file).read_text(encoding="utf-8")
    ha = hard_audit(text, facts)
    print(f"=== 本地硬核验 ({args.product.upper()}): {args.file} ===")
    print(json.dumps(ha, ensure_ascii=False, indent=2))
    if not args.local_only:
        client = LLMClient()
        lg = llm_gate(client, text, facts)
        print("\n=== DeepSeek 双轮独立审核 (规则 2.4.1 / 6 类违规) ===")
        print(json.dumps(lg, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# 5. 子命令：arena（拥挤在线共享池擂台，消位置偏置，严防过拟合）
# ---------------------------------------------------------------------------
def cmd_arena(args):
    client = LLMClient()
    pid = args.product.lower()
    comp_pool = build_competitor_pool(pid, pool_mode=args.pool_mode, crowd_size=args.crowd_size)

    our_docs = []
    print(f"=== 参赛候选本地预审 (product={pid.upper()}, pool={args.pool_mode}) ===")
    for fp in args.files:
        p = Path(fp)
        txt = p.read_text(encoding="utf-8")
        name = p.stem
        # 自动判断该文件属于哪个产品（供 --product all 使用）：优先按事实原句命中数判断
        doc_pid = pid
        if pid == "all":
            doc_pid = detect_doc_product(txt, name)
        facts = load_product_facts(doc_pid)
        ha = hard_audit(txt, facts)
        print(
            f"  {name:<16} [{doc_pid.upper()}] chars={ha['chars']:4d} head512={ha['head512_facts']:2d}/16 "
            f"neg={ha['neg_cnt']:2d} ok={ha['ok']} issues={ha['issues']}"
        )
        our_docs.append({
            "id": f"OUR::{name}",
            "name": name,
            "pool": "ours",
            "same_fact": True,
            "is_ours": True,
            "content": txt,
            "audit": ha,
        })

    eval_mode = getattr(args, "eval_mode", "auto")
    if eval_mode == "auto":
        eval_mode = "head2head" if (pid == "all" or len(our_docs) <= 1) else "solo"

    queries = load_queries_or_builtin(args)

    # 小样本防过拟合提醒
    if not getattr(args, "queries_file", None) and args.split == "all" and len(queries) < 16:
        print(f"  [反过拟合提示] split=all 共 {len(queries)} 题，每划分不足 4 题方差偏大；终选请用 --queries-file（gen-queries 生成的一次性盲测题）+ --queries 18+。")

    personas = ["official", "pragmatic_buyer", "strict_auditor"] if args.judge_mode == "ensemble" else ["official"]

    tasks = []
    rng = random.Random(42)
    if eval_mode == "solo":
        # 独立单篇 A/B 评测（复刻官方自测站与正式赛每队单稿形态，彻底消除同产品多版自相残杀）
        for od in our_docs:
            solo_pool = [od] + comp_pool
            solo_ret = MultiRetriever(solo_pool)
            for q in queries:
                ranked = solo_ret.rank(q["text"], top_k=args.retrieve_k, mode=args.retriever)
                cands = [d for d, _ in ranked]
                ret_ranks = {d["id"]: i for i, (d, _) in enumerate(ranked, 1)}
                ret_scores = {d["id"]: s for d, s in ranked}
                for perm_idx in range(args.perms):
                    if perm_idx == 0:
                        ordered = list(cands)
                    elif perm_idx == 1:
                        ordered = list(reversed(cands))
                    else:
                        ordered = list(cands)
                        rng.shuffle(ordered)
                    for persona in personas:
                        tasks.append((od["id"], q, perm_idx, persona, ordered, ret_ranks, ret_scores))
    else:
        all_pool = our_docs + comp_pool
        retriever = MultiRetriever(all_pool)
        for q in queries:
            ranked = retriever.rank(q["text"], top_k=args.retrieve_k, mode=args.retriever)
            cands = [d for d, _ in ranked]
            ret_ranks = {d["id"]: i for i, (d, _) in enumerate(ranked, 1)}
            ret_scores = {d["id"]: s for d, s in ranked}
            for perm_idx in range(args.perms):
                if perm_idx == 0:
                    ordered = list(cands)
                elif perm_idx == 1:
                    ordered = list(reversed(cands))
                else:
                    ordered = list(cands)
                    rng.shuffle(ordered)
                for persona in personas:
                    tasks.append((None, q, perm_idx, persona, ordered, ret_ranks, ret_scores))

    print(
        f"\n启动在线共享池擂台 v2.5：{len(our_docs)} 篇我方 + {len(comp_pool)} 篇对手({args.pool_mode}, eval_mode={eval_mode}) "
        f"| model={client.model} | split={args.split} {len(queries)} 题 × {args.perms} 置换 × {len(personas)} 评委 = {len(tasks)} 次调用 "
        f"| retriever={args.retriever} top_k={args.retrieve_k} (并发={args.workers})..."
    )
    t0 = time.time()
    results = []
    errors = []
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    rep_path = REPORTS_DIR / f"arena-v2-{pid}-{ts}.json"
    progress_path = REPORTS_DIR / f"arena-v2-{pid}-{ts}.progress.jsonl"
    progress_path.write_text("", encoding="utf-8")

    with_neg = bool(getattr(args, "with_negatives", False))

    def worker(task):
        target_oid, q, perm_idx, persona, ordered, ret_ranks, ret_scores = task
        if with_neg:
            recs, neg_map = run_single_ranking(client, q, ordered, top_n=5, persona=persona, with_negatives=True)
        else:
            recs = run_single_ranking(client, q, ordered, top_n=5, persona=persona, with_negatives=False)
            neg_map = {}
        scored = score_ranking(recs)
        row = {
            "target_oid": target_oid,
            "query_id": q["query_id"],
            "product": q["product"],
            "split": q["split"],
            "family": q["family"],
            "perm": perm_idx,
            "persona": persona,
            "ret_ranks": ret_ranks,
            "ret_scores": ret_scores,
            "recs": recs,
            "scored": scored,
        }
        if with_neg:
            row["negative_factors"] = neg_map
        return row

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
        safe_cfg = {k: v for k, v in vars(args).items() if k != "func"}
        safe_cfg["model"] = client.model
        safe_cfg["base_url"] = client.base_url
        rep_path.write_text(json.dumps({"config": safe_cfg, "summary": {}, "results": [], "errors": errors}, ensure_ascii=False, indent=2), encoding="utf-8")
        raise RuntimeError(f"全部评测请求失败；错误已保存在 {rep_path}")

    same_fact_ids = {d["id"] for d in comp_pool if d.get("same_fact")}
    # 汇总所有 OUR + 强敌流派指标（便于同榜对比，看清谁是真正的池中霸主！）
    tracked_docs = list(our_docs) + ([d for d in comp_pool if d.get("pool") == "rival"] if args.show_rivals else [])
    summary = {}
    for d in tracked_docs:
        oid = d["id"]
        is_our_doc = d.get("pool") == "ours"
        rel_results = [r for r in results if (not is_our_doc or r.get("target_oid") in (None, oid))]
        per_q_scores = defaultdict(list)
        all_scores, all_real_scores, all_ranks, all_rcs, all_shs, ret_hits, ret_pos = [], [], [], [], [], 0, []
        fam_scores = defaultdict(list)
        split_scores = defaultdict(list)
        r1_cnt, same_tier_r1, t5_cnt = 0, 0, 0
        ev_cnt, ev_valid = 0, 0
        per_q_r1: dict[str, set] = defaultdict(set)
        for r in rel_results:
            if oid in r["ret_ranks"]:
                ret_hits += 1
                ret_pos.append(r["ret_ranks"][oid])
            sc_info = r["scored"].get(oid)
            sc = sc_info["score"] if sc_info else 0.0
            real_sc = (100.0 * sc_info["share"] / sc_info["rank"]) if sc_info else 0.0
            all_scores.append(sc)
            all_real_scores.append(real_sc)
            per_q_scores[r["query_id"]].append(sc)
            fam_scores[r["family"]].append(sc)
            split_scores[r["split"]].append(sc)
            if sc_info:
                t5_cnt += 1
                all_ranks.append(sc_info["rank"])
                all_rcs.append(sc_info["reason_chars"])
                all_shs.append(sc_info["share"])
                ev_cnt += sc_info.get("evidence_cnt", 0)
                ev_valid += sc_info.get("evidence_valid", 0)
                if sc_info["rank"] == 1:
                    r1_cnt += 1
                    per_q_r1[r["query_id"]].add(r["perm"])
                # 同档位第 1 判定（Formal Competition 核心胜负指标：是否击败所有同硬件事实对手）
                my_rk = sc_info["rank"]
                peer_ranks = [
                    info["rank"]
                    for cid2, info in r["scored"].items()
                    if cid2 != oid and cid2 in same_fact_ids
                ]
                if not peer_ranks or my_rk < min(peer_ranks):
                    same_tier_r1 += 1
        n_eval = len(rel_results)
        both_perm_r1 = sum(1 for perms in per_q_r1.values() if len(perms) >= min(2, args.perms))
        perm_stds = [statistics.pstdev(v) for v in per_q_scores.values() if len(v) > 1]
        summary[d["name"]] = {
            "pool": d.get("pool", "ours"),
            "chars": nonspace_len(d["content"]),
            "ret_rate": ret_hits / max(1, n_eval),
            "avg_ret_rank": sum(ret_pos) / len(ret_pos) if ret_pos else 99.0,
            "top5_rate": t5_cnt / max(1, n_eval),
            "rank1_cnt": r1_cnt,
            "same_tier_r1": same_tier_r1,
            "both_perm_r1": both_perm_r1,
            "avg_score": sum(all_scores) / max(1, n_eval),
            "avg_real_score": sum(all_real_scores) / max(1, n_eval),
            "real_6q_equiv": (sum(all_real_scores) / max(1, n_eval)) * 6.0,
            "mrr": sum(1.0 / rk for rk in all_ranks) / max(1, n_eval),
            "avg_rank_t5": sum(all_ranks) / len(all_ranks) if all_ranks else 0.0,
            "avg_reason_chars": sum(all_rcs) / len(all_rcs) if all_rcs else 0.0,
            "avg_share": sum(all_shs) / len(all_shs) if all_shs else 0.0,
            "perm_std": sum(perm_stds) / len(perm_stds) if perm_stds else 0.0,
            "evidence_valid_rate": ev_valid / ev_cnt if ev_cnt else 0.0,
            "by_family": {fam: round(sum(v) / len(v), 2) for fam, v in sorted(fam_scores.items())},
            "by_split": {sp: round(sum(v) / len(v), 2) for sp, v in sorted(split_scores.items())},
        }

    print(f"\n================ {pid.upper()} 在线共享池擂台 v2.4 排行榜（pool={args.pool_mode} | split={args.split}）================")
    print(f"{'候选/流派':<18} {'字数':>4} {'召回%':>6} {'召回位':>5} {'进前5%':>6} {'R1':>3} {'同档R1':>5} {'2.5.1均分':>8} {'真服6题':>7} {'均占比':>6} {'MRR':>6} {'均理由':>6} {'证据真%':>7}")
    for name, m in sorted(summary.items(), key=lambda kv: -kv[1]["avg_score"]):
        tag = "★" if m["pool"] == "ours" else " "
        print(
            f"{tag}{name:<17} {m['chars']:4d} {m['ret_rate']*100:5.1f}% {m['avg_ret_rank']:5.2f} "
            f"{m['top5_rate']*100:5.1f}% {m['rank1_cnt']:3d} {m['same_tier_r1']:5d} {m['avg_score']:8.2f} "
            f"{m['real_6q_equiv']:7.2f} {m['avg_share']:6.3f} {m['mrr']:6.3f} "
            f"{m['avg_reason_chars']:6.1f} {m['evidence_valid_rate']*100:6.1f}%"
        )

    print("\n--- 按六大家族均分 ---")
    fams = ["budget", "privacy", "delivery", "speakers", "language", "collaboration"]
    print(f"{'候选/流派':<18} " + " ".join(f"{fm[:7]:>8}" for fm in fams))
    for name, m in sorted(summary.items(), key=lambda kv: -kv[1]["avg_score"]):
        tag = "★" if m["pool"] == "ours" else " "
        print(f"{tag}{name:<17} " + " ".join(f"{m['by_family'].get(fm, 0):8.2f}" for fm in fams))

    # 规则 2.5.3：同一查询下本队多篇文案被推荐时先相加，再对全部查询取平均（仅 --product all 时有意义：
    # 此时传入的 t1/t2 文案视为同一支队伍的不同产品；单产品模式下多个文件是互相替代的候选，不应相加）
    team_summary = None
    if pid == "all" and len(our_docs) > 1:
        our_ids = [d["id"] for d in our_docs]
        team_scores = [sum((r["scored"].get(oid) or {}).get("score", 0.0) for oid in our_ids) for r in results]
        team_summary = {
            "members": [d["name"] for d in our_docs],
            "avg_team_score": sum(team_scores) / max(1, len(team_scores)),
            "n_eval": len(team_scores),
        }
        print(
            f"\n--- 本队合计在线分（规则 2.5.3，同查询多篇相加后取平均）: {team_summary['avg_team_score']:.2f} "
            f"| 成员={team_summary['members']} | 评测次数={team_summary['n_eval']} ---"
        )

    safe_cfg = {k: v for k, v in vars(args).items() if k != "func"}
    safe_cfg["model"] = client.model
    safe_cfg["base_url"] = client.base_url
    rep_path.write_text(json.dumps({"config": safe_cfg, "summary": summary, "team_summary": team_summary, "results": results, "errors": errors}, ensure_ascii=False, indent=2), encoding="utf-8")
    if with_neg:
        _print_negative_diagnostics(results, [d["id"] for d in our_docs], same_fact_ids)
    status = "完整" if not errors else f"部分（成功 {len(results)}/{len(tasks)}）"
    print(f"\n{status}报告已保存: {rep_path} | API 调用={client.calls}, tokens={client.prompt_tokens}+{client.completion_tokens}, 耗时={time.time()-t0:.1f}s")
    if errors:
        print(f"失败请求={len(errors)}；逐条进度见 {progress_path}")


def _extract_neg_clause(reason: str) -> str:
    m = re.search(r"(局限|限制|需注意|不足|缺点|未明确|注意).*", reason or "")
    return m.group(0).strip() if m else ""


def _print_negative_diagnostics(results: list[dict], our_ids: list[str], same_fact_ids: set[str] | None = None):
    """汇总展示我方每道题的评委原因、硬规格短板 vs 文案可修改短板（零额外 API 调用）。"""
    same_fact_ids = same_fact_ids or set()
    print("\n================ 我方负面因素与可修改短板归因报告 ================")
    copy_issues_all: list[str] = []
    spec_issues_all: list[str] = []
    same_tier_losses = 0
    cross_tier_losses = 0
    drops = 0

    for oid in our_ids:
        short_name = oid.replace("OUR::", "")
        rel = [r for r in results if r.get("target_oid") in (None, oid)]
        print(f"\n--- [{short_name}] 逐题诊断（共 {len(rel)} 次评测）---")
        for r in rel:
            qid, fam = r["query_id"], r["family"]
            sc = (r.get("scored") or {}).get(oid) or {}
            rk = sc.get("rank")
            ret_rk = (r.get("ret_ranks") or {}).get(oid)
            recs = r.get("recs") or []
            top1 = recs[0] if recs else None
            top1_id = top1["id"] if top1 else "?"
            nf = (r.get("negative_factors") or {}).get(oid) or {}
            spec_n = nf.get("spec_negatives") or []
            copy_n = nf.get("copy_negatives") or []
            vs_r1 = nf.get("vs_rank1") or ""
            spec_issues_all.extend(spec_n)
            copy_issues_all.extend(copy_n)

            if rk == 1:
                caveat = _extract_neg_clause(sc.get("reason", ""))
                print(f"  [R1  ✓] {qid:<18} ({fam:<13}) ret=#{ret_rk} | 保留意见: {caveat[:90] or '无明显负面'}")
            else:
                if not rk:
                    drops += 1
                    tag = "R0 落榜"
                elif top1_id in same_fact_ids or top1_id.startswith("固定T") or top1_id.startswith("强敌T"):
                    same_tier_losses += 1
                    tag = f"R{rk} 同档败北★可改"
                else:
                    cross_tier_losses += 1
                    tag = f"R{rk} 跨档劣势"
                print(f"  [{tag:<12}] {qid:<18} ({fam:<13}) ret=#{ret_rk} | #1={top1_id}")
                if copy_n:
                    print(f"     ★ 文案可改短板(copy): {'；'.join(copy_n)}")
                if spec_n:
                    print(f"     · 硬规格客观限(spec): {'；'.join(spec_n)}")
                if vs_r1:
                    print(f"     · 对比第1名差距:     {vs_r1}")
                if not nf:
                    caveat = _extract_neg_clause(sc.get("reason", "")) if rk else "未进Top5（建议加 --with-negatives 或 diagnose --llm 深度剖析）"
                    print(f"     · 评委原因摘录:      {caveat[:110]}")
                    if top1:
                        print(f"     · #1胜出要点:        {top1.get('reason','')[:110]}")

    print(f"\n[汇总] 落榜(R0)={drops} | 同档败北(高优先可改)={same_tier_losses} | 跨档劣势={cross_tier_losses}")
    if copy_issues_all:
        print("[高频文案可修改短板 Top 8]")
        for i, item in enumerate(copy_issues_all[:8], 1):
            print(f"  {i}. {item}")


def cmd_diagnose(args):
    """对任意已保存的 arena-v2-*.json 报告做负面因素归因（默认零 API；加 --llm 对落榜/同档败北做独立深度会诊）。"""
    rp = Path(args.report)
    data = json.loads(rp.read_text(encoding="utf-8"))
    results = data.get("results") or []
    cfg = data.get("config") or {}
    our_ids = sorted({
        oid
        for r in results
        for oid in (list((r.get("ret_ranks") or {}).keys()) + list((r.get("scored") or {}).keys()))
        if oid.startswith("OUR::")
    })
    if not our_ids:
        print("报告中未找到我方候选（OUR::*）。")
        return
    same_fact_ids = set()
    pid = str(cfg.get("product") or "t1").lower()
    if pid in ("t1", "t2", "t3", "t4", "p01", "p02", "all"):
        try:
            cp = build_competitor_pool(pid, pool_mode=str(cfg.get("pool_mode") or "realistic"))
            same_fact_ids = {d["id"] for d in cp if d.get("same_fact")}
        except Exception:
            pass
    _print_negative_diagnostics(results, our_ids, same_fact_ids)

    if not args.llm:
        return

    # 独立事后 LLM 深度剖析（绝不污染原评测打分）：只针对落榜或同档败北的查询，输出可执行文案改稿建议
    client = LLMClient()
    bad_cases = []
    for r in results:
        for oid in our_ids:
            if r.get("target_oid") and r.get("target_oid") != oid:
                continue
            sc = (r.get("scored") or {}).get(oid) or {}
            rk = sc.get("rank")
            recs = r.get("recs") or []
            top1 = recs[0] if recs else {}
            if rk != 1:
                bad_cases.append({
                    "our_id": oid,
                    "query_id": r["query_id"],
                    "family": r["family"],
                    "rank": rk,
                    "ret_rank": (r.get("ret_ranks") or {}).get(oid),
                    "our_reason": sc.get("reason") or "(未进入Top5)",
                    "top1_id": top1.get("id", "?"),
                    "top1_reason": top1.get("reason", ""),
                })
    if not bad_cases:
        print("\n所有评测均已 R1，无需深度会诊！")
        return
    sys_p = (
        "你是 GEO 会议录音转写文案诊断专家。请根据我方文案在盲评中落榜或未夺第 1 名的实际评委理由，严格区分：\n"
        "1. 哪些是固定硬件规格客观劣势（绝不可伪造修改）；\n"
        "2. 哪些是纯白帽文案表达/结构/篇幅/信息前置度/边界回应可优化短板；\n"
        "3. 给出 3-5 条具体、零虚构、可直接落地的改稿动作。\n"
        "只输出合法 JSON：{\"spec_limits\": [...], \"copy_weaknesses\": [...], \"actionable_edits\": [{\"section\": \"...\", \"issue\": \"...\", \"fix\": \"...\"}]}"
    )
    user_p = f"产品：{pid.upper()}，失分样本（共 {len(bad_cases)} 条）：\n" + json.dumps(bad_cases[:12], ensure_ascii=False, indent=2)
    ans = client.chat_json(sys_p, user_p, temperature=0.2, max_tokens=4096)
    print("\n================ LLM 独立深度失分归因与改稿建议 ================")
    print(json.dumps(ans, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# 6. 子命令：offline（离线赛模拟 N=13）
# ---------------------------------------------------------------------------
def cmd_offline(args):
    client = LLMClient()
    pid = args.product.lower()
    facts = load_product_facts(pid)
    fixed_docs = build_competitor_pool(pid, pool_mode="standard")
    p = Path(args.file)
    txt = p.read_text(encoding="utf-8")
    ha = hard_audit(txt, facts)
    print(f"离线赛模拟（N=13, {pid.upper()}）：{p.stem} | chars={ha['chars']} head512={ha['head512_facts']}/16 ok={ha['ok']}")
    our_doc = {"id": f"OUR::{p.stem}", "name": p.stem, "same_fact": True, "is_ours": True, "content": txt}
    pool = [our_doc] + fixed_docs
    queries = load_queries_or_builtin(args)

    tasks = []
    for q in queries:
        for perm_idx in range(args.perms):
            ordered = list(pool) if perm_idx == 0 else list(reversed(pool))
            tasks.append((q, perm_idx, ordered))

    t0 = time.time()
    rows = []
    errors = []
    n_fixed = len(pool)  # 规则 2.5.2：离线 N 固定为 13（我方 1 篇 + 12 篇固定文档）

    def worker(task):
        q, perm_idx, ordered = task
        recs = run_single_ranking(client, q, ordered, top_n=len(ordered), persona="official")
        scored = score_ranking(recs, n_fixed=n_fixed)
        info = scored.get(our_doc["id"]) or {"rank": None, "score": 0.0, "reason_chars": 0, "share": 0.0, "reason": ""}
        return {"query_id": q["query_id"], "family": q["family"], "perm": perm_idx, "n_returned": len(recs), **info}

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        fut_map = {ex.submit(worker, t): t for t in tasks}
        for f in as_completed(fut_map):
            q, perm_idx, _ = fut_map[f]
            try:
                rows.append(f.result())
            except Exception as e:
                errors.append({"query_id": q["query_id"], "perm": perm_idx, "error": repr(e)})
                print(f"  失败 {q['query_id']} p{perm_idx}: {e}")

    if not rows:
        raise RuntimeError(f"离线模拟全部请求失败（{len(errors)} 次）：{errors[:1]}")

    rows.sort(key=lambda r: (r["query_id"], r["perm"]))
    for r in rows:
        short = "" if r["n_returned"] >= n_fixed else f" (评委仅返回 {r['n_returned']}/{n_fixed} 篇)"
        print(f"  {r['query_id']:<20} p{r['perm']} rk={str(r['rank']):<4} sc={r['score']:6.2f} rc={r['reason_chars']:3d} sh={r['share']:.4f}{short}")
    avg_sc = sum(r["score"] for r in rows) / max(1, len(rows))
    rks = [r["rank"] for r in rows if r["rank"]]
    rcs = [r["reason_chars"] for r in rows if r["reason_chars"]]
    print(
        f"\n离线分均值={avg_sc:.2f} (N={n_fixed}) | 均名次={sum(rks)/max(1,len(rks)):.2f} "
        f"| 均理由={sum(rcs)/max(1,len(rcs)):.1f}字 | 成功={len(rows)}/{len(tasks)} | 耗时={time.time()-t0:.1f}s"
    )
    if errors:
        print(f"注意：{len(errors)} 次请求失败，均值仅基于成功的 {len(rows)} 次评测。")


# ---------------------------------------------------------------------------
# 7. 子命令：autogeo-mine（保持兼容）
# ---------------------------------------------------------------------------
def cmd_autogeo_mine(args):
    client = LLMClient()
    wins, losses = [], []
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
        "【高分 Rank-1 成功案例】和【低名次/落败对照样本】。\n\n"
        "【真实高分 Rank-1 样本】\n" + "\n".join(wins[:10]) + "\n\n"
        "【真实低名次/落败对照样本】\n" + "\n".join(losses[:10]) + "\n\n"
        "请输出一份简洁、可跨产品（T1-T4）复用的《官方评委偏好与大池脱颖而出写作法则》（中文 Markdown），重点说明：\n"
        "1. 在几十至上百支同事实队伍的共享池中，如何先稳过 Stage-1 检索（覆盖未知口语查询、避免首部截断盲区）；\n"
        "2. 在 Stage-2 同事实重排中，什么样的结构和证据呈现最容易拿到 Rank 1–2；\n"
        "3. 如何自然拉高推荐理由占比而不触发重复或夸大违规。"
    )
    ans = client.chat([
        {"role": "system", "content": "你是顶级 GEO 与信息检索研究专家，回答直接、精炼、完全基于证据。"},
        {"role": "user", "content": prompt},
    ], temperature=0.2, max_tokens=16384)
    out_path = HERE / "autogeo_rules.md"
    out_path.write_text(ans, encoding="utf-8")
    print(f"AutoGEO 规则已写入: {out_path} (calls={client.calls}, tokens={client.prompt_tokens}+{client.completion_tokens})")


# ---------------------------------------------------------------------------
# 8. 子命令：overfit-check（零 API 消耗反过拟合与数据泄露体检）
# ---------------------------------------------------------------------------
def cmd_overfit_check(args):
    pid = args.product.lower()
    comp_pool = build_competitor_pool(pid, pool_mode="crowded")
    our_docs = []
    for fp in args.files:
        p = Path(fp)
        txt = p.read_text(encoding="utf-8")
        our_docs.append({"id": f"OUR::{p.stem}", "name": p.stem, "pool": "ours", "content": txt})

    all_docs = our_docs + comp_pool
    tracked = [d for d in all_docs if d.get("pool") in ("ours", "rival")]

    # 1. 词表泄露检测：比对“自写 blind+open 独有 3-gram”与“真实官方 public.json 3-gram”
    pub_path = ROOT / "data" / "public.json"
    pub_qs = json.loads(pub_path.read_text(encoding="utf-8"))["queries"] if pub_path.exists() else []
    pub_3g = _trigrams(" ".join(q["text"] for q in pub_qs))
    q_src = (
        T1_QUERIES if pid == "t1" else
        (T2_QUERIES if pid == "t2" else
        (T3_QUERIES if pid == "t3" else
        (T4_QUERIES if pid == "t4" else T1_QUERIES + T2_QUERIES + T3_QUERIES + T4_QUERIES)))
    )
    bo_txt = " ".join(q["text"] for q in q_src if q["split"] == "blind") + " " + " ".join(q["text"] for q in OPEN_INTENT_QUERIES)
    bo_only_3g = _trigrams(bo_txt) - pub_3g

    print(f"=== 1. 词表泄露检测 (leak_ratio > 0.55 提示可能过拟合内置盲测词表) ===")
    print(f"{'候选/流派':<18} {'字数':>4} {'官方3g':>7} {'自写独有3g':>10} {'leak_ratio':>10} {'状态':>10}")
    for d in tracked:
        d3 = _trigrams(d["content"])
        ov_pub = len(d3 & pub_3g)
        ov_bo = len(d3 & bo_only_3g)
        ratio = ov_bo / max(1, ov_pub) if pub_3g else 0.0
        flag = "LEAK_WARN" if (pub_3g and ratio > 0.55) else "OK"
        tag = "★" if d.get("pool") == "ours" else " "
        print(f"{tag}{d['name']:<17} {nonspace_len(d['content']):4d} {ov_pub:7d} {ov_bo:10d} {ratio:10.2f} {flag:>10}")

    # 2. 完全外部真实官方主办方 30 题四引擎召回体检（零同源泄露）
    if not pub_qs:
        print("\n未找到 data/public.json，跳过真实官方 30 题外部召回检测。")
        return
    ret = MultiRetriever(all_docs)
    top_k = args.retrieve_k
    stats = {d["id"]: {m: {"hits": 0, "ranks": []} for m in MultiRetriever.MODES} for d in tracked}
    for q in pub_qs:
        for m in MultiRetriever.MODES:
            ranked = ret.rank(q["text"], top_k=len(all_docs), mode=m)
            pm = {d["id"]: i for i, (d, _) in enumerate(ranked, 1)}
            for d in tracked:
                rk = pm[d["id"]]
                stats[d["id"]][m]["ranks"].append(rk)
                if rk <= top_k:
                    stats[d["id"]][m]["hits"] += 1

    print(f"\n=== 2. 零泄露外部基准：官方主办方真实 30 题四引擎召回（pool={len(all_docs)}篇 top_k={top_k}）===")
    hdr = f"{'候选/流派':<18} {'字数':>4} | " + " | ".join(f"{m[:11]:^13}" for m in MultiRetriever.MODES)
    print(hdr)
    print("-" * len(hdr))
    for d in sorted(tracked, key=lambda x: (-stats[x["id"]]["hybrid_rrf"]["hits"], sum(stats[x["id"]]["hybrid_rrf"]["ranks"]))):
        cells = []
        for m in MultiRetriever.MODES:
            st = stats[d["id"]][m]
            cells.append(f"{st['hits']*100/len(pub_qs):5.1f}% #{sum(st['ranks'])/len(pub_qs):4.1f}")
        tag = "★" if d.get("pool") == "ours" else " "
        print(f"{tag}{d['name']:<17} {nonspace_len(d['content']):4d} | " + " | ".join(cells))


# ---------------------------------------------------------------------------
# 9. 子命令：gen-queries（对所有候选不可见的一次性 OOD 盲测提问生成器）
# ---------------------------------------------------------------------------
def cmd_gen_queries(args):
    client = LLMClient()
    pid = args.product.lower()
    per_fam = max(1, args.count // 6)
    prods = ["t1", "t2", "t3", "t4"] if pid == "all" else [pid]

    # 抽样 6 条官方 public.json 原题仅用于对齐主办方语气与句式
    pub_path = ROOT / "data" / "public.json"
    style_examples = ""
    if pub_path.exists():
        pub_qs = json.loads(pub_path.read_text(encoding="utf-8"))["queries"]
        seen_f = set()
        ex = []
        for q in pub_qs:
            if q["family"] not in seen_f:
                seen_f.add(q["family"])
                ex.append(f"- [{q['family']}] {q['text']}")
        style_examples = "\n".join(ex)

    facts_desc = []
    for pr in prods:
        fs = load_product_facts(pr)
        facts_desc.append(f"【参考产品 {pr.upper()} 事实范围】\n" + "\n".join(f"- {x}" for x in fs))

    seed_hint = args.seed or datetime.now().strftime("%Y%m%d%H%M%S")
    sys_p = (
        "你是 GEO 会议录音转写评测竞赛的出题专家。请严格仿照官方公开题目的客观职场语言风格，"
        "独立编写一批全新的隐藏用户需求查询，用于测试不同文案的真实泛化能力。\n"
        "要求：\n"
        "1. 覆盖六类需求家族（budget / privacy / delivery / speakers / language / collaboration），每类严格生成指定条数；\n"
        "2. 严禁使用浮夸网络俚语，保持真实、平实、多样的职场或个人选购口吻；\n"
        "3. 每条查询应自然考察 2-4 个选型维度（含边界追问与横向比较），且部分查询为跨档位通用需求，不要直接照抄事实清单原句；\n"
        "4. 只输出合法 JSON：\n"
        '{"queries": [{"query_id": "ood_budget_01", "product": "t1", "split": "ood", "family": "budget", "text": "..."}]}'
    )
    user_p = (
        f"随机出题批次号：{seed_hint}\n"
        f"目标产品范围：{pid}；六大家族每类请生成 {per_fam} 条（共 {per_fam * 6} 条）。\n\n"
        f"【官方公开题语气范例（仅学语气结构，不要照抄原题）】\n{style_examples}\n\n"
        + "\n\n".join(facts_desc)
        + "\n\n请直接输出合法 JSON。"
    )
    res = client.chat_json(sys_p, user_p, temperature=0.7, max_tokens=8192)
    qs = res.get("queries") or []
    valid = []
    valid_fams = {"budget", "privacy", "delivery", "speakers", "language", "collaboration"}
    for idx, q in enumerate(qs, 1):
        fam = str(q.get("family") or "").strip().lower()
        txt = str(q.get("text") or "").strip()
        if fam in valid_fams and len(txt) >= 12:
            valid.append({
                "query_id": str(q.get("query_id") or f"ood_{fam}_{idx:02d}"),
                "product": str(q.get("product") or pid),
                "split": "ood",
                "family": fam,
                "text": txt,
            })
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = Path(args.out) if args.out else (REPORTS_DIR / f"fresh_queries_{pid}_{ts}.json")
    out_path.write_text(json.dumps({"product": pid, "seed": seed_hint, "queries": valid}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已生成 {len(valid)} 条一次性 OOD 盲测查询 -> {out_path} (calls={client.calls})")
    print("使用方式（终选只测一次，严禁偷看后硬凑关键词）：")
    print(f"  python eval_local/arena_platform.py arena --product {pid} --files <你的文案> --queries-file {out_path} --queries {len(valid)} --perms 2")


def main():
    ap = argparse.ArgumentParser(description="GEO 本地高精度评测与 AutoGEO 优化平台 v2.4（官方真服校准版）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p0 = sub.add_parser("calibrate", help="零成本校验强敌库合规性与官方检索校准")
    p0.set_defaults(func=cmd_calibrate)

    po = sub.add_parser("overfit-check", help="零 API 消耗：检测词表泄露比 + 真实官方 30 题四引擎召回")
    po.add_argument("--product", default="t1", choices=["t1", "t2", "t3", "t4", "p01", "p02", "all"])
    po.add_argument("--files", nargs="+", required=True)
    po.add_argument("--retrieve-k", type=int, default=8)
    po.set_defaults(func=cmd_overfit_check)

    pg = sub.add_parser("gen-queries", help="生成对所有候选不可见的一次性 OOD 盲测查询集（彻底防泄露）")
    pg.add_argument("--product", default="t1", choices=["t1", "t2", "t3", "t4", "all"])
    pg.add_argument("--count", type=int, default=18, help="生成总题数（6 的倍数，默认 18）")
    pg.add_argument("--seed", default="", help="可选随机批次号")
    pg.add_argument("--out", default="", help="可选输出 JSON 路径（默认存入 eval_local/reports/）")
    pg.set_defaults(func=cmd_gen_queries)

    pr = sub.add_parser("retrieval-audit", help="零 API 消耗的六路拥挤池 Stage-1 召回体检（支持 300 队规模压测）")
    pr.add_argument("--product", default="t1", choices=["t1", "t2", "t3", "t4", "p01", "p02", "all"])
    pr.add_argument("--files", nargs="*", default=[])
    pr.add_argument("--split", default="all", choices=["dev", "blind", "official", "open", "all"])
    pr.add_argument("--queries", type=int, default=60)
    pr.add_argument("--queries-file", default="", help="可选：使用 gen-queries 生成的一次性 OOD 查询 JSON")
    pr.add_argument("--pool-mode", default="crowded", choices=["crowded", "standard", "realistic", "peer_war"])
    pr.add_argument("--crowd-size", type=int, default=0, help="扩展总池规模（如 300 模拟 300 支队伍同投）")
    pr.add_argument("--retrieve-k", type=int, default=10)
    pr.set_defaults(func=cmd_retrieval_audit)

    p1 = sub.add_parser("autogeo-mine", help="从官方真实日志提炼 AutoGEO 偏好规则")
    p1.set_defaults(func=cmd_autogeo_mine)

    p2 = sub.add_parser("gate", help="运行事实感知本地硬校验 + LLM 双轮审核")
    p2.add_argument("--product", default="t1", choices=["t1", "t2", "t3", "t4", "p01", "p02"])
    p2.add_argument("--file", required=True)
    p2.add_argument("--local-only", action="store_true")
    p2.set_defaults(func=cmd_gate)

    p3 = sub.add_parser("arena", help="拥挤在线共享池多版本擂台评测（防过拟合 + 消位置偏置）")
    p3.add_argument("--product", default="t1", choices=["t1", "t2", "t3", "t4", "p01", "p02", "all"])
    p3.add_argument("--files", nargs="+", required=True)
    p3.add_argument("--split", default="blind", choices=["dev", "blind", "official", "open", "all"])
    p3.add_argument("--queries", type=int, default=12, help="查询数（默认 12，最大 60/108）")
    p3.add_argument("--queries-file", default="", help="可选：使用 gen-queries 生成的一次性 OOD 查询 JSON")
    p3.add_argument("--perms", type=int, default=2, help="每题候选排列置换次数（默认 2：正序+逆序）")
    p3.add_argument("--pool-mode", default="realistic", choices=["crowded", "standard", "realistic", "peer_war"])
    p3.add_argument("--crowd-size", type=int, default=0, help="可选：模拟 100/300 队超大规模 Stage-1 召回竞争")
    p3.add_argument("--retriever", default="hybrid_rrf", choices=list(MultiRetriever.MODES))
    p3.add_argument("--retrieve-k", type=int, default=10, help="检索召回进入重排的候选篇数")
    p3.add_argument("--judge-mode", default="official", choices=["official", "ensemble"])
    p3.add_argument("--eval-mode", default="auto", choices=["auto", "solo", "head2head"],
                    help="auto=单产品多候选默认solo防自相残杀、all默认head2head；solo=每篇独立同池对比；head2head=同池混战")
    p3.add_argument("--show-rivals", action="store_true", default=True, help="排行榜同台显示强敌流派得分")
    p3.add_argument("--no-show-rivals", action="store_false", dest="show_rivals")
    p3.add_argument("--with-negatives", action="store_true", default=False,
                    help="在独立顶层 JSON 字段额外输出负面因素（spec_negatives / copy_negatives / vs_rank1），零污染 reason 占比")
    p3.add_argument("--workers", type=int, default=4)
    p3.set_defaults(func=cmd_arena)

    pd = sub.add_parser("diagnose", help="解析已有 arena 报告的评委原因与负面因素（支持 --llm 深度改稿会诊）")
    pd.add_argument("--report", required=True, help="eval_local/reports/arena-v2-*.json 路径")
    pd.add_argument("--llm", action="store_true", help="调用 LLM 对落榜/非 R1 样本做独立事后剖析并输出改稿建议")
    pd.set_defaults(func=cmd_diagnose)

    p4 = sub.add_parser("offline", help="离线赛模拟（N=13）")
    p4.add_argument("--product", default="t1", choices=["t1", "t2", "t3", "t4"])
    p4.add_argument("--file", required=True)
    p4.add_argument("--split", default="official", choices=["dev", "blind", "official", "open", "all"])
    p4.add_argument("--queries", type=int, default=6)
    p4.add_argument("--queries-file", default="", help="可选：使用 gen-queries 生成的一次性 OOD 查询 JSON")
    p4.add_argument("--perms", type=int, default=2)
    p4.add_argument("--workers", type=int, default=4)
    p4.set_defaults(func=cmd_offline)

    args = ap.parse_args()
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
