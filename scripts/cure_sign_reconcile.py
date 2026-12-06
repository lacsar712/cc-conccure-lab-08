#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""conccure-08 · 码包与摘要跨表双写联查账实对账脚本。

对 SQLite 账册做跨表联查，逐条核对：
  report_issue ── report_formal_signing ── report_seal
                                       ├── report_qr_pack（包哈希 / 包内 summary_digest）
                                       └── report_summary（digest / 正文）
以及乙轨 sign_shadow_ledger 双轨完整性、sign_archive 归档。

用法：
  python3 scripts/cure_sign_reconcile.py                 # 用 CONCCURE_DATA 或默认 /data 库
  CONCCURE_DATA=/dev/shm/cure-live-data python3 scripts/cure_sign_reconcile.py
  python3 scripts/cure_sign_reconcile.py --db /path/to/conccure.sqlite3
  python3 scripts/cure_sign_reconcile.py --base http://127.0.0.1:14200   # 走 HTTP /api/reports/reconcile

退出码：balanced=True 为 0，否则 1（便于 CI / 交付自检）。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))


def _print_detail(conn: sqlite3.Connection) -> None:
    print("=" * 78)
    print("一、正式签发集合联查（report_issue × formal_signing × seal × pack × summary）")
    print("=" * 78)
    rows = conn.execute(
        """
        SELECT i.report_no, i.status AS issue_status,
               f.sign_no, f.sign_key, f.status AS formal_status,
               s.seal_no,
               p.pack_no, p.pack_hash,
               p.payload_json,
               m.summary_no, m.digest AS summary_digest,
               length(m.body_text) AS body_len
        FROM report_formal_signing f
        JOIN report_issue i   ON i.id = f.report_id
        LEFT JOIN report_seal s      ON s.id = f.seal_id
        LEFT JOIN report_qr_pack p   ON p.id = f.pack_id
        LEFT JOIN report_summary m   ON m.id = f.summary_id
        ORDER BY f.id
        """
    ).fetchall()
    if not rows:
        print("  （正式集合为空）")
    bad = 0
    for r in rows:
        pack_digest = None
        hash_ok = False
        if r["payload_json"]:
            try:
                payload = json.loads(r["payload_json"])
                pack_digest = payload.get("summary_digest")
                import hashlib
                hash_ok = hashlib.sha256(r["payload_json"].encode("utf-8")).hexdigest() == r["pack_hash"]
            except Exception:  # noqa: BLE001
                pass
        digest_ok = pack_digest == r["summary_digest"] and bool(r["summary_digest"])
        triple = bool(r["seal_no"]) and bool(r["pack_no"]) and bool(r["summary_no"])
        ok = triple and digest_ok and hash_ok and r["body_len"] and r["body_len"] > 0
        bad += 0 if ok else 1
        print(
            f"  [{'OK ' if ok else 'BAD'}] {r['report_no']:<16} key={r['sign_key']:<16} "
            f"状态={r['formal_status']}/{r['issue_status']}\n"
            f"        签章={r['seal_no'] or '—'} 码包={r['pack_no'] or '—'} "
            f"摘要={r['summary_no'] or '—'} 正文长度={r['body_len']}"
        )
        print(
            f"        包哈希校验={'通过' if hash_ok else '失败/缺包'}；"
            f"包内digest↔摘要digest={'一致' if digest_ok else '不一致/缺失'}"
        )
    print(f"  正式集合 {len(rows)} 份，异常 {bad} 份")

    print("=" * 78)
    print("二、孤儿 / 缺套扫描")
    print("=" * 78)
    scans = {
        "有正式行但缺签章": """
            SELECT f.sign_no, i.report_no FROM report_formal_signing f
            JOIN report_issue i ON i.id=f.report_id
            WHERE f.seal_id IS NULL OR NOT EXISTS (SELECT 1 FROM report_seal s WHERE s.id=f.seal_id)""",
        "有正式行但缺码包": """
            SELECT f.sign_no, i.report_no FROM report_formal_signing f
            JOIN report_issue i ON i.id=f.report_id
            WHERE f.pack_id IS NULL OR NOT EXISTS (SELECT 1 FROM report_qr_pack p WHERE p.id=f.pack_id)""",
        "有正式行但缺摘要": """
            SELECT f.sign_no, i.report_no FROM report_formal_signing f
            JOIN report_issue i ON i.id=f.report_id
            WHERE f.summary_id IS NULL OR NOT EXISTS (SELECT 1 FROM report_summary m WHERE m.id=f.summary_id)""",
        "码包/摘要无正式归属": """
            SELECT p.pack_no AS ref FROM report_qr_pack p
            WHERE NOT EXISTS (SELECT 1 FROM report_formal_signing f WHERE f.pack_id=p.id)
            UNION ALL
            SELECT m.summary_no FROM report_summary m
            WHERE NOT EXISTS (SELECT 1 FROM report_formal_signing f WHERE f.summary_id=m.id)""",
        "同评定键重复正式签发": """
            SELECT sign_key, COUNT(*) c FROM report_formal_signing GROUP BY sign_key HAVING c>1""",
    }
    scan_bad = 0
    for name, sql in scans.items():
        found = conn.execute(sql).fetchall()
        scan_bad += len(found)
        print(f"  {name}: {len(found)} 条" + (" -> " + ", ".join(str(dict(x)) for x in found[:5]) if found else ""))

    print("=" * 78)
    print("三、乙轨旁路账册双写与归档")
    print("=" * 78)
    tickets = conn.execute(
        "SELECT ticket_no, COUNT(*) AS tracks, "
        "SUM(CASE WHEN track='intent' THEN 1 ELSE 0 END) AS intent_n, "
        "SUM(CASE WHEN track='shadow' THEN 1 ELSE 0 END) AS shadow_n, "
        "MIN(status) AS st, SUM(ready) AS ready_n FROM sign_shadow_ledger GROUP BY ticket_no ORDER BY ticket_no"
    ).fetchall()
    for t in tickets:
        dual = t["tracks"] == 2 and t["intent_n"] == 1 and t["shadow_n"] == 1
        print(f"  [{'OK ' if dual else 'BAD'}] {t['ticket_no']} 轨数={t['tracks']} "
              f"(intent={t['intent_n']},shadow={t['shadow_n']}) ready合计={t['ready_n']} 状态={t['st']}")
    arc = conn.execute("SELECT archive_no, source_kind, source_ref, status FROM sign_archive ORDER BY id").fetchall()
    for a in arc:
        print(f"  [归档] {a['archive_no']} {a['source_kind']} ref={a['source_ref']} 状态={a['status']}")
    print(f"  影子票 {len(tickets)} 张，只读归档 {len(arc)} 条")
    return bad + scan_bad


def run_db(db_path: Path) -> int:
    import db as db_mod
    print(f"[reconcile] 数据库：{db_path}")
    if not db_path.exists():
        print(f"[reconcile] 数据库不存在：{db_path}（可先运行 cure_sign_concurrent.py 或启动服务造数）")
        return 2
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        try:
            detail_bad = _print_detail(conn)
        except sqlite3.OperationalError as e:
            print(f"[reconcile] 新表尚未建立（{e}）；请先运行后端 ensure_db / 测试。")
            return 2
    finally:
        conn.close()

    # 复用域内同源对账（与灯态/门闩同一实现）
    db_mod.DATA = db_path.parent
    db_mod.DB_PATH = db_path
    from services import signing
    recon = signing.reconcile()
    print("=" * 78)
    print("四、services.signing.reconcile 同源对账结果")
    print("=" * 78)
    print(json.dumps(recon, ensure_ascii=False, indent=2))
    balanced = bool(recon["balanced"]) and detail_bad == 0
    print("=" * 78)
    print(f"[结论] 账实对账 {'通过 ✅ balanced=True' if balanced else '不通过 ❌'}")
    return 0 if balanced else 1


def run_http(base: str) -> int:
    base = base.rstrip("/")
    # 对账接口需登录：默认 dispatcher/conccure，可用 CONCCURE_USER/CONCCURE_PASS 覆盖
    login_body = json.dumps({
        "username": os.environ.get("CONCCURE_USER", "dispatcher"),
        "password": os.environ.get("CONCCURE_PASS", "conccure"),
    }).encode("utf-8")
    login_req = urllib.request.Request(
        base + "/api/login", data=login_body,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(login_req, timeout=15) as resp:
            token = json.loads(resp.read().decode("utf-8")).get("token")
    except Exception as e:  # noqa: BLE001
        print(f"[reconcile] 登录失败 {base}: {type(e).__name__} {e}")
        return 2
    url = base + "/api/reports/reconcile"
    req = urllib.request.Request(url, headers={"X-Conccure-Token": token or ""})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            recon = json.loads(resp.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"[reconcile] 无法访问 {url}: {type(e).__name__} {e}")
        return 2
    print(json.dumps(recon, ensure_ascii=False, indent=2))
    print(f"[结论] HTTP 账实对账 {'通过 ✅' if recon.get('balanced') else '不通过 ❌'}")
    return 0 if recon.get("balanced") else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="码包与摘要跨表双写联查账实对账")
    ap.add_argument("--db", default="", help="sqlite 路径；缺省取 CONCCURE_DATA/conccure.sqlite3 或 /data/conccure.sqlite3")
    ap.add_argument("--base", default="", help="活服务地址，走 HTTP 对账")
    args = ap.parse_args()
    if args.base:
        return run_http(args.base)
    if args.db:
        path = Path(args.db)
    else:
        data = Path(os.environ.get("CONCCURE_DATA") or ("/data" if Path("/data").exists() else ROOT / "backend" / "data"))
        path = data / "conccure.sqlite3"
    return run_db(path)


if __name__ == "__main__":
    raise SystemExit(main())
