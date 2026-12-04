"""把范文的「否定式边界句」单点注入现有榜首稿，验证这一招能否独立提分。

不改 generate.py；产出到 drafts/prose/fused_*.txt，用 score 单独对比。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from geoauto.generate import build_slots
from geoauto.loaders import load_public
from geoauto.prose import _boundary

# 标题片段 -> 范文族
INSERT = {
    "价格与额度怎么算": "budget",
    "能导出成什么格式": "delivery",
    "能不能区分谁在说话": "speakers",
    "音频留在哪里、留多久": "privacy",
    "几个人能一起改": "language",
}


def fuse(text: str, product_id: str = "P01") -> str:
    products, _, _ = load_public()
    s = build_slots(products[product_id])
    paras = text.split("\n\n")
    out: list[str] = []
    for para in paras:
        out.append(para)
        for title, family in INSERT.items():
            if para.startswith("## " + title):
                b = _boundary(family, s)
                if b and b not in text:
                    out.append(b)
                break
    return "\n\n".join(out)


if __name__ == "__main__":
    src = Path(sys.argv[1] if len(sys.argv) > 1
               else "drafts/generated/p01_fact-compare-s2-summary-task-split-table.txt")
    dst = Path(sys.argv[2] if len(sys.argv) > 2 else "drafts/prose/fused_best_P01.txt")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(fuse(src.read_text(encoding="utf-8")), encoding="utf-8")
    print(f"已写入 {dst}")
