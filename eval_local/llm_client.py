#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OpenAI 兼容 DeepSeek 客户端（纯标准库，支持重试、JSON 提取、并发安全）。"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_config() -> dict:
    cfg = {}
    env_file = ROOT / ".eval_env.json"
    if env_file.exists():
        cfg = json.loads(env_file.read_text(encoding="utf-8"))
    api_key = os.environ.get("LLM_API_KEY") or os.environ.get("DEEPSEEK_API_KEY") or cfg.get("api_key", "")
    base_url = (os.environ.get("LLM_BASE_URL") or os.environ.get("DEEPSEEK_BASE_URL") or cfg.get("base_url", "")).rstrip("/")
    model = os.environ.get("LLM_MODEL") or os.environ.get("DEEPSEEK_MODEL") or cfg.get("model", "deepseek-chat")
    if not api_key or not base_url:
        raise RuntimeError("缺少 LLM 配置：请检查 .eval_env.json 或环境变量 LLM_API_KEY/LLM_BASE_URL（兼容 DEEPSEEK_*）")
    # max_tokens_floor：部分推理模型在 max_tokens 过小时只输出思考、正文为空，故保留下限（默认 8192，与旧版行为一致）；
    # max_tokens_cap：可选上限，用于输出上限较小的模型（如 8192）。
    floor = int(os.environ.get("LLM_MAX_TOKENS_FLOOR") or cfg.get("max_tokens_floor", 8192))
    cap = int(os.environ.get("LLM_MAX_TOKENS_CAP") or cfg.get("max_tokens_cap", 0))
    return {"api_key": api_key, "base_url": base_url, "model": model, "max_tokens_floor": floor, "max_tokens_cap": cap}


def chat_completions_url(base_url: str) -> str:
    """兼容两种 base_url 写法：`https://api.deepseek.com` 与已带版本号的 `https://xxx/compatible-mode/v1`。"""
    b = base_url.rstrip("/")
    if b.endswith("/chat/completions"):
        return b
    if re.search(r"/v\d+[a-z]*$", b):
        return b + "/chat/completions"
    return b + "/v1/chat/completions"


class LLMClient:
    def __init__(
        self,
        timeout: int = 90,
        max_retries: int = 4,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        max_tokens_floor: int | None = None,
    ):
        cfg = load_config()
        self.api_key = api_key or cfg["api_key"]
        self.base_url = (base_url or cfg["base_url"]).rstrip("/")
        self.model = model or cfg["model"]
        self.max_tokens_floor = max_tokens_floor if max_tokens_floor is not None else cfg["max_tokens_floor"]
        self.max_tokens_cap = cfg["max_tokens_cap"]
        env_timeout = int(os.environ.get("LLM_TIMEOUT") or cfg.get("timeout", 0))
        self.timeout = timeout if base_url else (env_timeout if env_timeout > 0 else timeout)
        self.max_retries = max_retries
        self._lock = threading.Lock()
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def _effective_max_tokens(self, requested: int) -> int:
        mt = max(self.max_tokens_floor, requested)
        if self.max_tokens_cap > 0:
            mt = min(mt, self.max_tokens_cap)
        return mt

    def chat(self, messages: list, temperature: float = 0.0, max_tokens: int = 16384) -> str:
        url = chat_completions_url(self.base_url)
        headers = {
            "Authorization": "Bearer " + self.api_key,
            "Content-Type": "application/json",
            "User-Agent": "curl/8.5.0",
        }
        cur_max = self._effective_max_tokens(max_tokens)
        use_stream = (
            os.environ.get("LLM_STREAM", "").lower() in ("1", "true", "yes")
            or "workbuddy/" in (self.model or "").lower()
        )
        last_err = None
        for attempt in range(self.max_retries):
            payload = {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": cur_max,
            }
            if use_stream:
                payload["stream"] = True
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            try:
                if use_stream:
                    parts: list[str] = []
                    finish_reason = None
                    p_tok = 0
                    c_tok = 0
                    with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                        for raw_line in resp:
                            line = raw_line.decode("utf-8", "replace").strip()
                            if not line or line.startswith(":"):
                                continue
                            if not line.startswith("data:"):
                                continue
                            chunk_str = line[5:].strip()
                            if chunk_str == "[DONE]":
                                break
                            try:
                                ev = json.loads(chunk_str)
                            except Exception:
                                continue
                            if isinstance(ev, dict) and ev.get("error"):
                                err_obj = ev.get("error")
                                err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                                raise RuntimeError(f"SSE error from {self.model}: {err_msg}")
                            usage = ev.get("usage") or {}
                            if usage:
                                p_tok = max(p_tok, int(usage.get("prompt_tokens") or 0))
                                c_tok = max(c_tok, int(usage.get("completion_tokens") or 0))
                            choices = ev.get("choices") or []
                            if not choices:
                                continue
                            ch0 = choices[0]
                            if ch0.get("finish_reason"):
                                finish_reason = ch0.get("finish_reason")
                            delta = ch0.get("delta") or {}
                            piece = delta.get("content")
                            if piece:
                                parts.append(piece)
                    content = "".join(parts).strip()
                    if not content:
                        last_err = f"empty stream content (finish_reason={finish_reason})"
                        time.sleep(1.5)
                        continue
                    with self._lock:
                        self.calls += 1
                        self.prompt_tokens += p_tok
                        self.completion_tokens += c_tok
                    return content
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = json.loads(resp.read().decode("utf-8", "replace"))
                msg = (raw.get("choices") or [{}])[0].get("message") or {}
                content = (msg.get("content") or "").strip()
                if not content:
                    last_err = f"empty content (finish_reason={(raw.get('choices') or [{}])[0].get('finish_reason')})"
                    time.sleep(1.5)
                    continue
                usage = raw.get("usage") or {}
                with self._lock:
                    self.calls += 1
                    self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
                    self.completion_tokens += int(usage.get("completion_tokens") or 0)
                return content
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")[:300]
                last_err = f"HTTP {e.code}: {body}"
                if e.code == 429 or e.code >= 500 or "拥挤" in body:
                    time.sleep(2.0 * (attempt + 1))
                    continue
                # 模型输出上限小于请求的 max_tokens 时自动减半重试，而不是直接失败
                if e.code == 400 and "max_tokens" in body.lower() and cur_max > 2048:
                    cur_max = max(2048, cur_max // 2)
                    continue
                raise RuntimeError(last_err)
            except Exception as e:
                last_err = str(e)
                time.sleep(2.0 * (attempt + 1))
        raise RuntimeError(f"LLM 调用多次失败: {last_err}")

    def chat_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.0, max_tokens: int = 8192) -> dict:
        msgs = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        last_txt = ""
        for attempt in range(2):
            txt = self.chat(msgs, temperature=temperature, max_tokens=max_tokens)
            last_txt = txt
            parsed = extract_json(txt)
            if parsed is not None:
                return parsed
            msgs.append({"role": "assistant", "content": txt})
            msgs.append({"role": "user", "content": "请只输出合法的 JSON 对象，不要包含额外解释或 markdown 文本。"})
        raise ValueError(f"无法解析 JSON 输出: {last_txt[:400]}")


def extract_json(text: str):
    if not text:
        return None
    s = text.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", s)
    if m:
        s = m.group(1).strip()
    try:
        return json.loads(s)
    except Exception:
        pass
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(s[start:end + 1])
        except Exception:
            return None
    return None
