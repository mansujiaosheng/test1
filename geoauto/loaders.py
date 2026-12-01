"""数据加载：站点 public.json、赛题事实清单（多套 schema）、草稿目录。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .facts import Fact, Product

# 赛题 zip 里的「项目」→ 站点 field 名，用于把事实清单接进同一套体检规则
FIELD_BY_LABEL = {
    "价格与有效期": "price",
    "转写额度": "quota",
    "支持语言": "languages",
    "最大区分说话人数": "speakers",
    "时间戳间隔": "timestamps",
    "导出格式": "exports",
    "离线能力": "offline",
    "原始音频留存": "retention",
    "录音转写授权": "consent",
    "协作席位": "seats",
    "权限角色": "roles",
    "上传格式与单文件大小": "upload",
    "人工校对": "human",
    "单段音频时长": "single",
    "专有名词表": "glossary",
    "自动功能与边界": "limits",
}


def load_public(path: str = "data/public.json") -> Tuple[Dict[str, Product], List[dict], dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    products: Dict[str, Product] = {}
    for p in data.get("products", []):
        facts = [Fact(f["fact_id"], f["field"], f["text"]) for f in p.get("facts", [])]
        products[p["product_id"]] = Product(p["product_id"], facts, p.get("original", ""))
    return products, data.get("queries", []), data.get("limits", {})


def load_facts_any(path: str) -> Product:
    """兼容三种格式：
    1. 站点 /api/public 的单个 product 对象
    2. 赛题 zip 的 {"事实清单": "...", "固定事实": [{"编号","项目","内容"}]}
    3. 裸列表 [{fact_id/编号, field/项目, text/内容}]
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    pid = "P01"
    raw_items: List[dict] = []

    if isinstance(data, dict):
        if "固定事实" in data:
            raw_items = data["固定事实"]
            pid = data.get("产品编号") or data.get("事实清单") or "SET"
        elif "products" in data and data["products"]:
            p = data["products"][0]
            pid = p["product_id"]
            raw_items = p.get("facts", [])
        elif "facts" in data:
            pid = data.get("product_id", "P01")
            raw_items = data["facts"]
        else:
            raise ValueError(f"无法识别的 facts 文件结构：{path}")
    elif isinstance(data, list):
        raw_items = data

    facts: List[Fact] = []
    for i, it in enumerate(raw_items, 1):
        fid = str(it.get("fact_id") or it.get("编号") or f"F{i:02d}")
        if not fid.startswith("F"):
            fid = f"F{int(fid):02d}"
        field = it.get("field")
        if not field:
            label = str(it.get("项目", "")).strip()
            field = FIELD_BY_LABEL.get(label, re.sub(r"\W+", "_", label) or f"field{i}")
        text = it.get("text") or it.get("内容") or ""
        facts.append(Fact(fid, field, str(text).strip()))

    return Product(str(pid), facts, data.get("original", "") if isinstance(data, dict) else "")


def load_drafts(path: str) -> List[Tuple[str, str, str]]:
    """返回 [(doc_name, variant, content)]，doc_name 去扩展名。"""
    p = Path(path)
    files = sorted(p.glob("*.txt")) if p.is_dir() else [p]
    out = []
    for f in files:
        content = f.read_text(encoding="utf-8")
        stem = f.stem
        variant = stem
        out.append((stem, variant, content))
    return out


def pick_queries(queries: List[dict], spec: str = "all") -> List[dict]:
    """spec: all | 某个 family | 逗号分隔的 query_id / 前缀。"""
    if not spec or spec == "all":
        return queries
    parts = [s.strip() for s in spec.split(",") if s.strip()]
    picked: List[dict] = []
    seen = set()
    for q in queries:
        for part in parts:
            if q["query_id"] == part or q.get("family") == part or q["query_id"].startswith(part):
                if q["query_id"] not in seen:
                    picked.append(q)
                    seen.add(q["query_id"])
                break
    return picked
