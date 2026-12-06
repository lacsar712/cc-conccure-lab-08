# -*- coding: utf-8 -*-
"""争用（Race）验收：同一评定（grade_no / age_no）双签发并发，只一路落正式。

- 多线程同时调用甲路径签发（同评定、不同 report_no）：恰好一路成功，另一路冲突拒绝；
- 正式集合/签章/码包/摘要各只有一份；败者整笔回滚无残行；
- 经 http_core 的并发双请求同样只有一路 200，另一路 409；
- 耗时自检：并发争用必须在时限内完成（SQLite 写锁 + 唯一键兜底）。

运行：`python3 -m pytest tests/test_cure_sign_race.py -q`
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest


def _sign(report_no: str, age_no: str, grade_no: str, summary: str):
    return {
        "report_no": report_no,
        "age_no": age_no,
        "grade_no": grade_no,
        "doc_code": "DOC-RACE-" + report_no,
        "summary_text": summary,
    }


def test_race_same_assessment_two_threads_only_one_path(lab):
    from services import reports_svc

    lab.make_chain(grade_no="GRAD-R1", age_no="AGE-R1")
    barrier = threading.Barrier(2)
    outcomes: list[dict] = []
    lock = threading.Lock()

    def worker(report_no: str):
        barrier.wait()
        t0 = time.perf_counter()
        try:
            res = reports_svc.sign_report(
                _sign(report_no, "AGE-R1", "GRAD-R1", f"争用摘要 {report_no} 同评定 GRAD-R1。"),
                actor="dispatcher",
            )
            with lock:
                outcomes.append({"report_no": report_no, "ok": True, "elapsed": time.perf_counter() - t0,
                                 "verify_code": res["verify_code"]})
        except Exception as e:  # 败者必须是冲突/不完整类拒绝，而不是崩溃
            with lock:
                outcomes.append({"report_no": report_no, "ok": False, "error": type(e).__name__,
                                 "message": str(e), "elapsed": time.perf_counter() - t0})

    t_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = [ex.submit(worker, "REPO-R1A"), ex.submit(worker, "REPO-R1B")]
        for f in futs:
            f.result(timeout=30)
    elapsed = time.perf_counter() - t_start

    oks = [o for o in outcomes if o["ok"]]
    bads = [o for o in outcomes if not o["ok"]]
    assert len(outcomes) == 2
    assert len(oks) == 1, outcomes
    assert len(bads) == 1, outcomes
    assert bads[0]["error"] in {"SignConflict", "IntegrityError", "ValueError"}, outcomes
    assert elapsed < 20, f"争用签发耗时过长: {elapsed:.2f}s"
    print(f"\n[耗时自检] 同评定双签发并发 elapsed={elapsed:.3f}s 胜出={oks[0]['report_no']} "
          f"拒绝={bads[0]['report_no']}({bads[0]['error']}) -> 通过")

    winner = oks[0]["report_no"]
    loser = bads[0]["report_no"] if "report_no" in bads[0] else [o["report_no"] for o in outcomes if not o["ok"]][0]

    with lab.connect() as conn:
        n_formal_key = conn.execute(
            "SELECT COUNT(*) AS c FROM report_formal_signing WHERE sign_key=?", ("GRAD-R1",)
        ).fetchone()["c"]
        n_formal_all = conn.execute("SELECT COUNT(*) AS c FROM report_formal_signing").fetchone()["c"]
        n_reports_key = conn.execute(
            "SELECT COUNT(*) AS c FROM report_issue WHERE age_no=? AND status IN ('已签发','正式')",
            ("AGE-R1",),
        ).fetchone()["c"]
        n_pack = conn.execute("SELECT COUNT(*) AS c FROM report_qr_pack WHERE grade_no=?", ("GRAD-R1",)).fetchone()["c"]
        n_sum = conn.execute("SELECT COUNT(*) AS c FROM report_summary WHERE grade_no=?", ("GRAD-R1",)).fetchone()["c"]
        n_seal = conn.execute("SELECT COUNT(*) AS c FROM report_seal WHERE grade_no=?", ("GRAD-R1",)).fetchone()["c"]
        loser_row = conn.execute("SELECT id FROM report_issue WHERE report_no=?", (loser,)).fetchone()
        winner_row = conn.execute("SELECT report_no FROM report_issue WHERE report_no=?", (winner,)).fetchone()

    assert n_formal_key == 1 and n_formal_all == 1
    assert n_reports_key == 1
    assert n_pack == 1 and n_sum == 1 and n_seal == 1
    assert winner_row is not None
    assert loser_row is None, "败者整笔事务必须回滚，不得留下签章/报告残行"

    # 胜出路核验对得上摘要
    v = reports_svc.verify_code(oks[0]["verify_code"])
    assert v["valid"] is True and v["matched"] is True


def test_race_http_dual_post_only_one_200(lab):
    """经 http_core 的并发双请求：同评定只一路 200，另一路 409 冲突。"""
    lab.make_chain(grade_no="GRAD-R2", age_no="AGE-R2")
    token = lab.login()
    barrier = threading.Barrier(2)
    results: list[tuple[int, dict]] = []
    lock = threading.Lock()

    def http_worker(report_no: str):
        barrier.wait()
        st, body, *_ = lab.http(
            "POST", "/api/reports/sign",
            _sign(report_no, "AGE-R2", "GRAD-R2", f"HTTP 争用摘要 {report_no}。"),
            token=token,
        )
        with lock:
            results.append((st, json.loads(body or b"{}")))

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=2) as ex:
        list(ex.map(lambda n: http_worker(f"REPO-R2{n}"), ["A", "B"]))
    elapsed = time.perf_counter() - t0

    statuses = sorted(st for st, _ in results)
    assert statuses.count(200) == 1, results
    assert any(st == 409 for st in statuses), results
    print(f"\n[耗时自检] HTTP 双请求 elapsed={elapsed:.3f}s statuses={statuses} -> 通过")

    with lab.connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) AS c FROM report_formal_signing WHERE sign_key=?", ("GRAD-R2",)
        ).fetchone()["c"] == 1


def test_race_distinct_assessments_both_succeed(lab):
    """对照：不同评定（不同 grade_no）的签发互不阻塞，各成一路齐套。"""
    from services import reports_svc

    lab.make_chain(grade_no="GRAD-R3A", age_no="AGE-R3A")
    lab.make_chain(grade_no="GRAD-R3B", age_no="AGE-R3B")
    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(reports_svc.sign_report,
                       _sign("REPO-R3A", "AGE-R3A", "GRAD-R3A", "对照摘要 A"), "dispatcher")
        f2 = ex.submit(reports_svc.sign_report,
                       _sign("REPO-R3B", "AGE-R3B", "GRAD-R3B", "对照摘要 B"), "dispatcher")
        r1, r2 = f1.result(timeout=30), f2.result(timeout=30)
    assert r1["badge"] == "lit" and r2["badge"] == "lit"
    recon = reports_svc.reconcile()
    assert recon["balanced"] is True
