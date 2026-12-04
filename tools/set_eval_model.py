"""切换 eval_local 的判分模型。

三种用法：
  python tools/set_eval_model.py --show
  python tools/set_eval_model.py --from-workbuddy kimi
  python tools/set_eval_model.py --base-url https://api.xxx.com --model kimi-k3.1prp --key sk-xxx

--from-workbuddy 从 ~/.workbuddy/models.json 里按关键字找模型条目，
读取它的 url 与 apiKey，自动换算成 llm_client 需要的 base_url。
密钥只在本地文件间搬运，不打印明文，也不写入 git。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG = ROOT / ".eval_env.json"
WB_MODELS = Path.home() / ".workbuddy" / "models.json"


def mask(key: str) -> str:
    if not key:
        return "(空)"
    return key[:4] + "..." + key[-2:] if len(key) > 8 else "***"


def to_base_url(url: str) -> str:
    """把 .../v1/chat/completions 或 .../chat/completions 还原成 base_url。"""
    u = url.rstrip("/")
    for suffix in ("/v1/chat/completions", "/chat/completions"):
        if u.endswith(suffix):
            return u[: -len(suffix)]
    return u


def load_cfg() -> dict:
    if CFG.exists():
        return json.loads(CFG.read_text(encoding="utf-8"))
    return {}


def show() -> int:
    cfg = load_cfg()
    if not cfg:
        print(f"{CFG} 不存在")
        return 1
    print(f"配置文件 : {CFG}")
    print(f"base_url : {cfg.get('base_url')}")
    print(f"model    : {cfg.get('model')}")
    print(f"api_key  : {mask(cfg.get('api_key', ''))}")
    return 0


def from_workbuddy(keyword: str, model_override: str | None) -> int:
    if not WB_MODELS.exists():
        print(f"找不到 {WB_MODELS}")
        return 1
    entries = json.loads(WB_MODELS.read_text(encoding="utf-8"))
    kw = keyword.lower()
    hits = [e for e in entries
            if kw in (e.get("id", "") + e.get("name", "") + e.get("vendor", "")).lower()]
    if not hits:
        print(f"没有匹配「{keyword}」的模型。现有条目：")
        for e in entries:
            print(f"  - id={e.get('id')} name={e.get('name')} vendor={e.get('vendor')}")
        return 1
    e = hits[-1]  # 新加的通常排在后面
    url = e.get("url") or ""
    if not url:
        print(f"条目缺少 url：{e.get('id')}")
        return 1
    cfg = {
        "api_key": e.get("apiKey", ""),
        "base_url": to_base_url(url),
        "model": model_override or e.get("id", ""),
    }
    CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已切换：{e.get('name')} ({e.get('vendor')})")
    print(f"  base_url : {cfg['base_url']}")
    print(f"  model    : {cfg['model']}")
    print(f"  api_key  : {mask(cfg['api_key'])}")
    return 0


def manual(base_url: str, model: str, key: str) -> int:
    old = load_cfg()
    cfg = {"api_key": key or old.get("api_key", ""), "base_url": base_url.rstrip("/"), "model": model}
    CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写入 {CFG}")
    print(f"  base_url : {cfg['base_url']}")
    print(f"  model    : {cfg['model']}")
    print(f"  api_key  : {mask(cfg['api_key'])}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="切换 eval_local 判分模型")
    ap.add_argument("--show", action="store_true", help="查看当前配置")
    ap.add_argument("--from-workbuddy", metavar="KEYWORD", help="从 models.json 按关键字导入（如 kimi）")
    ap.add_argument("--base-url")
    ap.add_argument("--model")
    ap.add_argument("--key", default="")
    a = ap.parse_args()

    if a.show:
        return show()
    if a.from_workbuddy:
        return from_workbuddy(a.from_workbuddy, a.model)
    if a.base_url and a.model:
        return manual(a.base_url, a.model, a.key)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
