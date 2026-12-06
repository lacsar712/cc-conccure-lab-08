# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("CONCCURE_DATA") or "/data")
DB_PATH = DATA / "conccure.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS cast_batch(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cast_no TEXT NOT NULL,
  mix TEXT NOT NULL,
  cubes REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS demold_mark(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  demold_no TEXT NOT NULL,
  cast_no TEXT NOT NULL,
  mark_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS std_pool(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pool_no TEXT NOT NULL,
  demold_no TEXT NOT NULL,
  pool_c REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS field_cure(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  field_no TEXT NOT NULL,
  pool_no TEXT NOT NULL,
  site_c REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS break_test(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  break_no TEXT NOT NULL,
  field_no TEXT NOT NULL,
  kn REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS strength_grade(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  grade_no TEXT NOT NULL,
  break_no TEXT NOT NULL,
  mpa REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS age_ledger(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  age_no TEXT NOT NULL,
  grade_no TEXT NOT NULL,
  days REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS report_issue(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  report_no TEXT NOT NULL,
  age_no TEXT NOT NULL,
  doc_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
-- 签章记录：签发事务内落下的正式签章（“签章”本体）
CREATE TABLE IF NOT EXISTS report_seal(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  seal_no TEXT NOT NULL UNIQUE,
  report_no TEXT NOT NULL,
  age_no TEXT,
  grade_no TEXT,
  seal_hash TEXT NOT NULL,
  seal_mark TEXT,
  status TEXT NOT NULL,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
-- 二维码包：核码时读取的码包（含核验码、规范载荷与包哈希）
CREATE TABLE IF NOT EXISTS report_qr_pack(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pack_no TEXT NOT NULL UNIQUE,
  report_no TEXT NOT NULL,
  age_no TEXT,
  grade_no TEXT,
  qr_token TEXT NOT NULL,
  qr_code TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  pack_hash TEXT NOT NULL,
  status TEXT NOT NULL,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
-- 正文摘要：报告正文摘要与摘要值（核验时与码包内摘要值对账）
CREATE TABLE IF NOT EXISTS report_summary(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  summary_no TEXT NOT NULL UNIQUE,
  report_no TEXT NOT NULL UNIQUE,
  age_no TEXT,
  grade_no TEXT,
  body_text TEXT NOT NULL,
  digest TEXT NOT NULL,
  source_json TEXT,
  status TEXT NOT NULL,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
-- 正式签发集合：只有 签章+码包+摘要 同事务齐套的签发才进此集合；
-- sign_key 为评定键（grade_no 优先，缺则 age_no），UNIQUE 兜底“同评定双签发只一路”。
CREATE TABLE IF NOT EXISTS report_formal_signing(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sign_no TEXT NOT NULL UNIQUE,
  report_no TEXT NOT NULL UNIQUE,
  age_no TEXT,
  grade_no TEXT,
  sign_key TEXT NOT NULL UNIQUE,
  report_id INTEGER,
  seal_id INTEGER,
  pack_id INTEGER,
  summary_id INTEGER,
  status TEXT NOT NULL,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
-- 乙路径旁路账册：签发意图 + 双轨影子签票（intent / shadow），正式 reports 零改
CREATE TABLE IF NOT EXISTS sign_shadow_ledger(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ticket_no TEXT NOT NULL,
  track TEXT NOT NULL,
  report_no TEXT,
  age_no TEXT,
  grade_no TEXT,
  intent_json TEXT,
  seal_hash TEXT,
  pack_code TEXT,
  summary_digest TEXT,
  ready INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  promoted_report_no TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT,
  UNIQUE(ticket_no, track)
);
-- 空签只读归档：缺码包/缺摘要的空签（历史半修态、未升正影子票）沉此账册
CREATE TABLE IF NOT EXISTS sign_archive(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  archive_no TEXT NOT NULL UNIQUE,
  source_kind TEXT NOT NULL,
  source_ref TEXT NOT NULL,
  report_no TEXT,
  age_no TEXT,
  reason TEXT NOT NULL,
  snapshot_json TEXT,
  status TEXT NOT NULL,
  actor TEXT,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_rp_report ON report_qr_pack(report_no);
CREATE INDEX IF NOT EXISTS idx_rs_report ON report_summary(report_no);
CREATE INDEX IF NOT EXISTS idx_rseal_report ON report_seal(report_no);
CREATE INDEX IF NOT EXISTS idx_formal_key ON report_formal_signing(sign_key);
CREATE INDEX IF NOT EXISTS idx_shadow_ticket ON sign_shadow_ledger(ticket_no);
CREATE INDEX IF NOT EXISTS idx_archive_ref ON sign_archive(source_ref);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    # 争用双写时让写锁等待而不是立刻 database is locked；NORMAL 降低 fsync 开销
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def ensure_db() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        # 整段 schema 包在一个事务里，避免每条 CREATE 各自 fsync（9p/overlay 上尤其慢）
        conn.executescript("BEGIN;\n" + SCHEMA + "\nCOMMIT;")
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()
