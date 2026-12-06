# -*- coding: utf-8 -*-
"""conccure-08 验收测试公共夹具。

- 把 backend/ 挂上 sys.path，使 `pytest tests/...` 从仓库根目录即可运行；
- 每个用例使用独立临时 SQLite（重指向 db.DB_PATH，服务层 `from db import connect` 即时生效）；
- 播种基线数据并清空内存会话。
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# /workspace 是 9p 挂载、/tmp 在慢 fsync 的 overlay 上；SQLite 测试库放 tmpfs 快数百倍。
_SHM = Path("/dev/shm") if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
_TMP_DIRS: list[str] = []


def _cleanup_shm():
    for d in _TMP_DIRS:
        shutil.rmtree(d, ignore_errors=True)


atexit.register(_cleanup_shm)


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    if _SHM is not None:
        data_dir = Path(tempfile.mkdtemp(prefix="cure-lab-", dir=str(_SHM)))
        _TMP_DIRS.append(str(data_dir))
    else:
        data_dir = tmp_path
    monkeypatch.setenv("CONCCURE_DATA", str(data_dir))
    monkeypatch.setenv("LAB_FRONTEND", str(FRONTEND))

    import db

    monkeypatch.setattr(db, "DATA", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "conccure.sqlite3")
    db.ensure_db()

    from seed import seed_data

    seed_data()

    from auth import _SESSIONS

    _SESSIONS.clear()

    class Lab:
        root = data_dir
        frontend = FRONTEND
        backend = BACKEND

        @staticmethod
        def connect():
            return db.connect()

        @staticmethod
        def login(username: str = "dispatcher", password: str = "conccure") -> str:
            from auth import login

            token = login(username, password)
            assert token, "登录失败"
            return token

        @staticmethod
        def http(method: str, path: str, body=None, token: str | None = None, cookies=None):
            from http_core import handle

            ck = dict(cookies or {})
            if token:
                ck["conccure_session"] = token
            headers = {"X-Conccure-Token": token} if token else {}
            return handle(method, path, body or {}, ck, headers)

        @staticmethod
        def make_chain(
            *,
            grade_no: str = "GRAD-T1",
            age_no: str = "AGE-T1",
            report_no: str | None = None,
            days: float = 28.0,
            mpa: float = 32.5,
            grade_status: str = "已完成",
            age_status: str = "已到龄",
        ) -> dict:
            """落一条连贯的 强度评定→龄期台账 链（供同评定签发挂接）。"""
            from db import now_iso

            ts = now_iso()
            with db.connect() as conn:
                conn.execute(
                    "INSERT INTO strength_grade(grade_no, break_no, mpa, status, note, actor, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (grade_no, "BREA-T1", mpa, grade_status, "test-chain-grade", "tester", ts, ts),
                )
                conn.execute(
                    "INSERT INTO age_ledger(age_no, grade_no, days, status, note, actor, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (age_no, grade_no, days, age_status, "test-chain-age", "tester", ts, ts),
                )
                conn.commit()
            return {"grade_no": grade_no, "age_no": age_no, "report_no": report_no}

        @staticmethod
        def counts() -> dict:
            with db.connect() as conn:
                out = {}
                for t in (
                    "report_issue",
                    "report_seal",
                    "report_qr_pack",
                    "report_summary",
                    "report_formal_signing",
                    "sign_shadow_ledger",
                    "sign_archive",
                    "audit_log",
                ):
                    out[t] = conn.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"]
            return out

    return Lab
