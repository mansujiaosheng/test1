"""结果存储：SQLite + 原始返回落盘。

- 结构化字段进 SQLite，便于聚合；
- 每次运行的完整 job JSON 落到 results/raw/<run_id>.json，便于事后复盘
  （对手的推荐理由、evidence 引句都在里面，是最有价值的情报）。
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .normalize import Outcome

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    doc TEXT NOT NULL,
    variant TEXT,
    product_id TEXT NOT NULL,
    query_id TEXT NOT NULL,
    family TEXT,
    stage TEXT,
    gate_status TEXT,
    violations TEXT,
    rank INTEGER,
    score REAL,
    share REAL,
    reason_chars INTEGER,
    total_reason_chars INTEGER,
    appearance REAL,
    retrieval_hit REAL,
    chars INTEGER,
    sha TEXT,
    job_id TEXT,
    raw_path TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_doc ON runs(doc, query_id);
CREATE INDEX IF NOT EXISTS idx_runs_query ON runs(query_id);
CREATE INDEX IF NOT EXISTS idx_runs_sha ON runs(sha);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


class Store:
    def __init__(self, path: str = "results/results.sqlite3", raw_dir: str = "results/raw"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.raw_dir = Path(raw_dir)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---------------------------------------------------------------- 写入
    def save(
        self,
        *,
        doc: str,
        variant: Optional[str],
        product_id: str,
        query_id: str,
        family: Optional[str],
        outcome: Outcome,
        chars: int,
        sha: str,
        job: Optional[Dict[str, Any]],
    ) -> str:
        run_id = uuid.uuid4().hex[:12]
        raw_path = ""
        if job is not None:
            fp = self.raw_dir / f"{run_id}.json"
            fp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
            raw_path = str(fp)

        self.conn.execute(
            """INSERT INTO runs (id, ts, doc, variant, product_id, query_id, family, stage,
                                 gate_status, violations, rank, score, share, reason_chars,
                                 total_reason_chars, appearance, retrieval_hit, chars, sha,
                                 job_id, raw_path)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, time.time(), doc, variant, product_id, query_id, family,
                outcome.stage, outcome.gate_status,
                json.dumps(outcome.violations, ensure_ascii=False),
                outcome.rank, outcome.score, outcome.share, outcome.reason_chars,
                outcome.total_reason_chars, outcome.appearance, outcome.retrieval_hit,
                chars, sha, (job or {}).get("id", ""), raw_path,
            ),
        )
        self.conn.commit()
        return run_id

    def set_meta(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )
        self.conn.commit()

    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    # ---------------------------------------------------------------- 查询
    def already_done(self, doc: str, query_id: str, sha: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM runs WHERE doc=? AND query_id=? AND sha=? LIMIT 1",
            (doc, query_id, sha),
        ).fetchone()
        return row is not None

    def rows(self, where: str = "", params: Iterable = ()) -> List[sqlite3.Row]:
        sql = "SELECT * FROM runs"
        if where:
            sql += " WHERE " + where
        sql += " ORDER BY ts"
        return list(self.conn.execute(sql, tuple(params)))

    def docs(self) -> List[str]:
        return [r["doc"] for r in self.conn.execute("SELECT DISTINCT doc FROM runs ORDER BY doc")]

    def close(self) -> None:
        self.conn.close()
