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
    api_key = os.environ.get("DEEPSEEK_API_KEY") or cfg.get("api_key", "")
    base_url = (os.environ.get("DEEPSEEK_BASE_URL") or cfg.get("base_url", "")).rstrip("/")
    model = os.environ.get("DEEPSEEK_MODEL") or cfg.get("model", "deepseek-chat")
    if not api_key or not base_url:
        raise RuntimeError("缺少 DeepSeek 配置：请检查 .eval_env.json 或环境变量 DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL")
    return {"api_key": api_key, "base_url": base_url, "model": model}


class LLMClient:
    def __init__(self, timeout: int = 90, max_retries: int = 4):
        cfg = load_config()
        self.api_key = cfg["api_key"]
        self.base_url = cfg["base_url"]
        self.model = cfg["model"]
        self.timeout = timeout
        self.max_retries = max_retries
        self._lock = threading.Lock()
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def chat(self, messages: list, temperature: float = 0.0, max_tokens: int = 16384) -> str:
        url = self.base_url + "/v1/chat/completions"
        headers = {
            "Authorization": "Bearer " + self.api_key,
            "Content-Type": "application/json",
            "User-Agent": "curl/8.5.0",
        }
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max(8192, max_tokens),
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_err = None
        for attempt in range(self.max_retries):
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            try:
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
                if e.code in (429, 500, 502, 503, 504) or "拥挤" in body:
                    time.sleep(2.0 * (attempt + 1))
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
