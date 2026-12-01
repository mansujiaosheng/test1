"""把站点返回的三种分支（通过 / 未进前五 / 审核拒绝）统一成一个结构。

实测三种返回：
1. 通过并进前五：result.products[pid] 含 gate+metrics+answer
2. 通过但未进前五：metrics.rank = null, score = 0, 有 answer
3. 审核拒绝：只有 gate+note+score，没有 metrics / answer
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Outcome:
    product_id: str
    gate_status: str = "unknown"          # allow | reject
    violations: List[str] = field(default_factory=list)
    violation_types: List[str] = field(default_factory=list)
    note: str = ""
    # metrics
    appearance: Optional[float] = None
    retrieval_hit: Optional[float] = None
    rank: Optional[int] = None
    reason_chars: Optional[int] = None
    total_reason_chars: Optional[int] = None
    share: Optional[float] = None
    score: float = 0.0
    # 对手情报
    recommendations: List[Dict[str, Any]] = field(default_factory=list)
    target_candidate_id: Optional[str] = None

    @property
    def passed_gate(self) -> bool:
        return self.gate_status == "allow"

    @property
    def hit(self) -> bool:
        return bool(self.rank)

    @property
    def stage(self) -> str:
        if not self.passed_gate:
            return "reject"
        if self.rank:
            return "ranked"
        return "miss"

    def cited_fact_ids(self, top_n: int = 5) -> List[str]:
        """被推荐理由引用的 fact_id（默认只看前 5 条里我方那条）。"""
        for reco in self.recommendations[:top_n]:
            if reco.get("candidate_id") == self.target_candidate_id:
                return [e.get("fact_id", "") for e in reco.get("evidence", [])]
        return []


def normalize(job_result: Optional[Dict[str, Any]], product_id: str) -> Outcome:
    if not job_result or "products" not in job_result:
        return Outcome(product_id=product_id, gate_status="error", note="返回结果缺失 products")

    prod = job_result["products"].get(product_id)
    if not prod:
        return Outcome(product_id=product_id, gate_status="error", note=f"返回结果缺少 {product_id}")

    gate = prod.get("gate") or {}
    out = Outcome(
        product_id=product_id,
        gate_status=gate.get("status", "unknown"),
        violations=list(gate.get("violations") or []),
        violation_types=list(gate.get("violation_types") or []),
        note=prod.get("note", ""),
        score=float(prod.get("score") or 0.0),
        target_candidate_id=prod.get("target_candidate_id"),
    )

    m = prod.get("metrics")
    if isinstance(m, dict):
        out.appearance = m.get("appearance")
        out.retrieval_hit = m.get("retrieval_hit")
        out.rank = m.get("rank")
        out.reason_chars = m.get("reason_chars")
        out.total_reason_chars = m.get("total_reason_chars")
        out.share = m.get("share")

    ans = prod.get("answer")
    if isinstance(ans, dict):
        out.recommendations = ans.get("recommendations") or []

    return out


def guess_product_id(job_result: Optional[Dict[str, Any]]) -> Optional[str]:
    if isinstance(job_result, dict) and isinstance(job_result.get("products"), dict):
        keys = list(job_result["products"].keys())
        if len(keys) == 1:
            return keys[0]
    return None
