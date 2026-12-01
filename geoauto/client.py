"""HTTP 客户端：鉴权、限流、重试、异步任务轮询。

站点特征（2026-12-01 实测）：
- HTTP/1.0，纯 JSON，无 cookie / CSRF / 文件上传
- 所有接口 Bearer 鉴权，未知路径也返回 401
- POST /api/jobs/preview -> 202 + job id；GET /api/jobs/{id} 轮询到 succeeded
- 限流 10 次 / 分钟 / 队（仅 preview 计数）
"""
from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


class ApiError(Exception):
    def __init__(self, status: int, message: str, body: Any = None):
        super().__init__(f"[{status}] {message}")
        self.status = status
        self.body = body


class AuthError(ApiError):
    pass


class ValidationError(ApiError):
    pass


@dataclass
class Job:
    id: str
    status: str
    result: Optional[Dict[str, Any]]
    raw: Dict[str, Any]

    @property
    def done(self) -> bool:
        return self.status not in ("queued", "running")


class RateLimiter:
    """最小间隔限流：保证任意两次写操作间隔 >= interval 秒。"""

    def __init__(self, interval: float = 7.0):
        self.interval = max(0.0, interval)
        self._last = 0.0

    def wait(self) -> float:
        now = time.monotonic()
        delta = now - self._last
        if delta < self.interval:
            time.sleep(self.interval - delta)
        self._last = time.monotonic()
        return self._last


class Client:
    def __init__(
        self,
        base: str,
        token: str,
        timeout: float = 30.0,
        min_interval: float = 7.0,
        retries: int = 2,
        verbose: bool = True,
    ):
        self.base = base.rstrip("/")
        self.token = token.strip()
        self.timeout = timeout
        self.retries = retries
        self.verbose = verbose
        self.limiter = RateLimiter(min_interval)
        self.calls = 0

    # ---------------------------------------------------------------- 基础
    def _raw(self, method: str, path: str, body: Optional[dict]) -> Tuple[int, Any, Dict[str, str]]:
        url = self.base + path
        data = None
        headers = {"Accept": "application/json", "User-Agent": "geoauto/1.0"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            status = resp.status
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
        self.calls += 1
        try:
            return status, json.loads(raw), hdrs
        except json.JSONDecodeError:
            return status, raw, hdrs

    def request(self, method: str, path: str, body: Optional[dict] = None,
                throttle: bool = False) -> Any:
        if throttle:
            self.limiter.wait()
        last_exc: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                status, parsed, _ = self._raw(method, path, body)
                if status >= 400:
                    msg = parsed.get("error") if isinstance(parsed, dict) else str(parsed)[:200]
                    if status == 401:
                        raise AuthError(status, msg or "令牌无效", parsed)
                    if status == 400:
                        raise ValidationError(status, msg or "参数校验失败", parsed)
                    if status == 429:
                        wait = float((parsed or {}).get("retry_after", 20)) if isinstance(parsed, dict) else 20
                        if self.verbose:
                            print(f"  ! 触发限流，等待 {wait:.0f}s")
                        time.sleep(wait)
                        continue
                    raise ApiError(status, msg or "请求失败", parsed)
                return parsed
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as exc:
                last_exc = exc
                if attempt < self.retries:
                    backoff = 3 * (attempt + 1)
                    if self.verbose:
                        print(f"  ! 网络异常（{exc}），{backoff}s 后重试 {attempt + 1}/{self.retries}")
                    time.sleep(backoff)
        raise ApiError(-1, f"网络不可达：{last_exc}")

    # ---------------------------------------------------------------- 读接口
    def health(self) -> dict:
        return self.request("GET", "/health")

    def me(self) -> dict:
        return self.request("GET", "/api/me")

    def public(self) -> dict:
        return self.request("GET", "/api/public")

    def latest(self) -> dict:
        return self.request("GET", "/api/jobs/latest")

    # ---------------------------------------------------------------- 写接口
    def submit(self, documents: List[Dict[str, str]], query_id: str) -> Job:
        envelope = {
            "request_id": str(uuid.uuid4()),
            "payload": {"documents": documents, "query_id": query_id},
        }
        body = self.request("POST", "/api/jobs/preview", envelope, throttle=True)
        if not isinstance(body, dict) or "id" not in body:
            raise ApiError(-1, f"建单返回异常：{str(body)[:200]}", body)
        return Job(id=body["id"], status=body.get("status", "queued"), result=None, raw=body)

    def job(self, job_id: str) -> Job:
        body = self.request("GET", f"/api/jobs/{job_id}")
        if not isinstance(body, dict):
            raise ApiError(-1, f"轮询返回异常：{str(body)[:200]}", body)
        return Job(
            id=body.get("id", job_id),
            status=body.get("status", "unknown"),
            result=body.get("result"),
            raw=body,
        )

    def wait(self, job_id: str, interval: float = 3.0, max_wait: float = 420.0,
             on_tick=None) -> Job:
        deadline = time.monotonic() + max_wait
        last: Optional[Job] = None
        while time.monotonic() < deadline:
            last = self.job(job_id)
            if on_tick:
                on_tick(last)
            if last.done:
                return last
            time.sleep(interval)
        if last is None:
            last = self.job(job_id)
        last.status = last.status + "（轮询超时，可用 id 重新取回）"
        return last

    def preview_and_wait(self, documents: List[Dict[str, str]], query_id: str,
                         interval: float = 3.0, max_wait: float = 420.0,
                         on_tick=None) -> Job:
        job = self.submit(documents, query_id)
        if self.verbose:
            print(f"  · 已建单 {job.id}")
        return self.wait(job.id, interval=interval, max_wait=max_wait, on_tick=on_tick)
