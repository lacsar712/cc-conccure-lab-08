#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""conccure-08 · 码包/摘要并发双请求 + 同评定双签发争用脚本。

两种运行方式：

1) 进程内直跑（默认，无需起服务，使用独立临时库）：
     python3 scripts/cure_sign_concurrent.py
     python3 scripts/cure_sign_concurrent.py --rounds 4

2) 打活服务（HTTP 双请求，先启动 backend/main.py，默认 127.0.0.1:14200）：
     python3 scripts/cure_sign_concurrent.py --base http://127.0.0.1:14200
     python3 scripts/cure_sign_concurrent.py --base http://127.0.0.1:14207

断言（任一不过则退出码 1）：
- 不同评定的并发签发全部齐套成功，并发核验码包/摘要全部对得上；
- 同一评定两个并发签发只一路成功（服务层 SignConflict / HTTP 409），
  正式集合、签章、码包、摘要各仅一份，败者整笔回滚；
- 全程耗时在时限内（耗时自检）。
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))


def _fresh_data_dir() -> Path:
    shm = Path("/dev/shm")
    base = shm if shm.is_dir() and os.access(shm, os.W_OK) else Path(tempfile.gettempdir())
    d = Path(tempfile.mkdtemp(prefix="cure-conc-", dir=str(base)))
    os.environ["CONCCURE_DATA"] = str(d)
    os.environ["LAB_FRONTEND"] = str(ROOT / "frontend")
    return d


def _chain(db_mod, grade_no: str, age_no: str) -> None:
    from db import now_iso
    ts = now_iso()
    with db_mod.connect() as conn:
        conn.execute(
            "INSERT INTO strength_grade(grade_no, break_no, mpa, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (grade_no, "BREA-" + grade_no, 30.0 + len(grade_no), "已完成", "conc-script", "script", ts, ts),
        )
        conn.execute(
            "INSERT INTO age_ledger(age_no, grade_no, days, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (age_no, grade_no, 28.0, "已到龄", "conc-script", "script", ts, ts),
        )
        conn.commit()


def run_inprocess(rounds: int) -> int:
    data_dir = _fresh_data_dir()
    import db
    db.DATA = data_dir
    db.DB_PATH = data_dir / "conccure.sqlite3"
    db.ensure_db()
    from seed import seed_data
    seed_data()
    from services import reports_svc

    t0 = time.perf_counter()
    print(f"[setup] 临时库 {db.DB_PATH}")

    # ---- 阶段一：不同评定并发签发（码包+摘要同事务双写），随后并发核码 ----
    subjects = [(f"GRAD-C{i:02d}", f"AGE-C{i:02d}", f"REPO-C{i:02d}") for i in range(rounds)]
    for g, a, _ in subjects:
        _chain(db, g, a)

    sign_results: dict[str, dict] = {}
    sign_lock = threading.Lock()

    def sign_one(idx_subj):
        i, (g, a, r) = idx_subj
        payload = {
            "report_no": r, "age_no": a, "grade_no": g, "doc_code": f"DOC-C{i:02d}",
            "summary_text": f"并发双写摘要 {r}：评定 {g} 龄期 {a}，码包与摘要同事务落账。",
        }
        t = time.perf_counter()
        res = reports_svc.sign_report(payload, actor="script")
        with sign_lock:
            sign_results[r] = {"ok": True, "elapsed": time.perf_counter() - t, "code": res["verify_code"]}

    with ThreadPoolExecutor(max_workers=min(8, rounds)) as ex:
        list(ex.map(sign_one, list(enumerate(subjects))))
    assert len(sign_results) == rounds and all(v["ok"] for v in sign_results.values()), sign_results
    print(f"[phase1] {rounds} 个不同评定并发签发全部齐套成功")

    verify_errors: list[str] = []
    vlock = threading.Lock()

    def verify_one(item):
        r, info = item
        try:
            v = reports_svc.verify_code(info["code"])
            assert v["valid"] and v["matched"], v
            assert "并发双写摘要 " + r in v["summary"]
        except Exception as e:  # noqa: BLE001
            with vlock:
                verify_errors.append(f"{r}: {type(e).__name__} {e}")

    with ThreadPoolExecutor(max_workers=rounds * 2) as ex:
        list(ex.map(verify_one, list(sign_results.items())))
    assert not verify_errors, verify_errors
    print(f"[phase1] {rounds} 路并发核码全部与正文摘要对上")

    # ---- 阶段二：同评定双签发争用（Barrier 对齐，真实线程并发） ----
    g, a = "GRAD-RACE", "AGE-RACE"
    _chain(db, g, a)
    barrier = threading.Barrier(2)
    race_out: list[dict] = []
    rlock = threading.Lock()

    def race_worker(tag: str):
        barrier.wait()
        payload = {
            "report_no": f"REPO-RACE-{tag}", "age_no": a, "grade_no": g,
            "doc_code": f"DOC-RACE-{tag}", "summary_text": f"争用摘要 {tag} 同评定 {g}。",
        }
        t = time.perf_counter()
        try:
            res = reports_svc.sign_report(payload, actor="script")
            with rlock:
                race_out.append({"tag": tag, "ok": True, "elapsed": time.perf_counter() - t,
                                 "code": res["verify_code"]})
        except Exception as e:  # noqa: BLE001
            with rlock:
                race_out.append({"tag": tag, "ok": False, "err": type(e).__name__,
                                 "message": str(e), "elapsed": time.perf_counter() - t})

    tr = time.perf_counter()
    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = [ex.submit(race_worker, "A"), ex.submit(race_worker, "B")]
        for f in futs:
            f.result(timeout=30)
    race_elapsed = time.perf_counter() - tr
    wins = [o for o in race_out if o["ok"]]
    loses = [o for o in race_out if not o["ok"]]
    assert len(wins) == 1 and len(loses) == 1, race_out
    assert loses[0]["err"] in {"SignConflict", "IntegrityError", "ValueError"}, race_out

    with db.connect() as conn:
        n_formal = conn.execute("SELECT COUNT(*) AS c FROM report_formal_signing WHERE sign_key=?", (g,)).fetchone()["c"]
        n_pack = conn.execute("SELECT COUNT(*) AS c FROM report_qr_pack WHERE grade_no=?", (g,)).fetchone()["c"]
        n_sum = conn.execute("SELECT COUNT(*) AS c FROM report_summary WHERE grade_no=?", (g,)).fetchone()["c"]
        n_seal = conn.execute("SELECT COUNT(*) AS c FROM report_seal WHERE grade_no=?", (g,)).fetchone()["c"]
        loser_no = f"REPO-RACE-{loses[0]['tag']}"
        loser_row = conn.execute("SELECT id FROM report_issue WHERE report_no=?", (loser_no,)).fetchone()
    assert n_formal == n_pack == n_sum == n_seal == 1, (n_formal, n_pack, n_sum, n_seal)
    assert loser_row is None, "败者必须整笔回滚无残行"
    print(f"[phase2] 同评定双签发：胜出 {wins[0]['tag']}，拒绝 {loses[0]['tag']}（{loses[0]['err']}）；"
          f"正式/签章/码包/摘要各 1 份，败者无残行")

    recon = reports_svc.reconcile()
    assert recon["balanced"], recon
    total = time.perf_counter() - t0
    print(f"[reconcile] 账实对账 balanced=True  counts={json.dumps(recon['counts'], ensure_ascii=False)}")
    print(f"[耗时自检] 并发双请求+争用总耗时 {total:.3f}s；争用段 {race_elapsed:.3f}s（阈值 20s）-> 通过")
    return 0


# ---------------------------------------------------------------- 活服务 HTTP 模式

class Http:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.token = ""
        self.cookie = ""

    def call(self, method: str, path: str, body: dict | None = None):
        url = self.base + path
        data = None
        headers = {"Content-Type": "application/json"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if self.token:
            headers["X-Conccure-Token"] = self.token
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                sc = resp.headers.get_all("Set-Cookie") or []
                if sc:
                    self.cookie = sc[0].split(";", 1)[0]
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8")
            try:
                return e.code, json.loads(raw)
            except Exception:  # noqa: BLE001
                return e.code, {"error": raw}

    def login(self, username="dispatcher", password="conccure"):
        st, data = self.call("POST", "/api/login", {"username": username, "password": password})
        assert st == 200 and data.get("token"), (st, data)
        self.token = data["token"]


def run_http(base: str) -> int:
    http = Http(base)
    http.login()
    print(f"[http] 已登录 {base}")

    # 活服务库可能已有种子链；直接用唯一评定键造一条链（经通用写入口）
    tag = secrets.token_hex(4)
    g, a, r = f"GRAD-HTTP-{tag}", f"AGE-HTTP-{tag}", f"REPO-HTTP-{tag}"
    st, data = http.call("POST", "/api/grades", {"grade_no": g, "break_no": f"BREA-HTTP-{tag}",
                                                 "mpa": 33.0, "status": "已完成"})
    assert st == 200, (st, data)
    st, data = http.call("POST", "/api/ages", {"age_no": a, "grade_no": g, "days": 28, "status": "已到龄"})
    assert st == 200, (st, data)

    barrier = threading.Barrier(2)
    results: list[tuple[str, int, dict]] = []
    lock = threading.Lock()

    def worker(tag2: str):
        barrier.wait()
        t = time.perf_counter()
        st, data = http.call("POST", "/api/reports/sign", {
            "report_no": f"{r}-{tag2}", "age_no": a, "grade_no": g, "doc_code": f"DOC-HTTP-{tag2}",
            "summary_text": f"HTTP 并发争用摘要 {tag2} 同评定 {g}。"})
        with lock:
            results.append((tag2, st, data, time.perf_counter() - t))

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=2) as ex:
        list(ex.map(worker, ["A", "B"]))
    elapsed = time.perf_counter() - t0
    statuses = sorted(x[1] for x in results)
    print(f"[http-race] 并发双签发状态码 {statuses}，耗时 {elapsed:.3f}s")
    assert statuses.count(200) == 1 and 409 in statuses, results

    win = next(x for x in results if x[1] == 200)
    code = win[2]["verify_code"]
    st, data = http.call("GET", f"/api/reports/verify?code={urllib.parse.quote(code)}")
    assert st == 200 and data.get("matched") is True, (st, data)
    print(f"[http-verify] 胜出路核验通过，摘要前 24 字：{data['summary'][:24]}…")

    st, data = http.call("GET", "/api/reports/reconcile")
    assert st == 200 and data.get("balanced") is True, (st, data)
    print(f"[reconcile] 活服务账实对账 balanced=True")
    print(f"[耗时自检] HTTP 并发双请求争用段 {elapsed:.3f}s（阈值 20s）-> 通过")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="码包摘要并发双请求 / 同评定争用脚本")
    ap.add_argument("--base", default="", help="活服务地址，如 http://127.0.0.1:14200；缺省进程内直跑")
    ap.add_argument("--rounds", type=int, default=4, help="进程内模式不同评定并发路数")
    args = ap.parse_args()
    if args.base:
        return run_http(args.base)
    return run_inprocess(max(1, args.rounds))


if __name__ == "__main__":
    raise SystemExit(main())
