# -*- coding: utf-8 -*-
"""联读门闩 · 混凝土试块养护台。

conccure-08：报告签发的「签章 + 码包 + 正文摘要」齐套判定在此收口。
门闩不得只凭 report_issue 有行或 status=已签发 就给绿——必须读
services.signing 的齐套集合；缺码包/缺摘要的空签进阻断队列与快照红项。
"""
from __future__ import annotations
from typing import Any

from db import connect
from services import signing


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "casts": conn.execute("SELECT * FROM cast_batch ORDER BY id DESC LIMIT 8").fetchall(),
        "demolds": conn.execute("SELECT * FROM demold_mark ORDER BY id DESC LIMIT 8").fetchall(),
        "pools": conn.execute("SELECT * FROM std_pool ORDER BY id DESC LIMIT 8").fetchall(),
        "fields": conn.execute("SELECT * FROM field_cure ORDER BY id DESC LIMIT 8").fetchall(),
        "breaks": conn.execute("SELECT * FROM break_test ORDER BY id DESC LIMIT 8").fetchall(),
        "grades": conn.execute("SELECT * FROM strength_grade ORDER BY id DESC LIMIT 8").fetchall(),
        "ages": conn.execute("SELECT * FROM age_ledger ORDER BY id DESC LIMIT 8").fetchall(),
        "reports": conn.execute("SELECT * FROM report_issue ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })

    # 签发齐套门闩：正式集合里不允许存在缺码包/缺摘要的签章
    sign = signing.signing_snapshot()
    sign_ok = (not sign["incomplete"]) and bool(sign["balanced"])
    checks.append({
        "title": "reports_sign",
        "ok": sign_ok,
        "detail": (
            f"齐套正式签发 {sign['complete_count']} 路；缺套空签 {len(sign['incomplete'])} 条；"
            f"乙轨待升正 {sign['shadow_pending']} 票；只读归档 {sign['archived_count']} 条；"
            f"账实对账={'平' if sign['balanced'] else '不平'}"
        ),
    })

    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "signing": sign,
        "readiness": {
            "summary_zh": "联读齐套概览：报告签发须签章/码包/正文摘要同事务齐套，缺套即拒",
            "checks": checks,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            if c["title"] == "reports_sign":
                for bad in snap["signing"]["incomplete"]:
                    items.append({
                        "kind": "签章缺套",
                        "ref": bad["report_no"],
                        "text": "签章已亮但码包/正文摘要不齐（" + "；".join(bad["reasons"]) + "），签发列表/详情/外发核验同拒，禁止外发",
                    })
                if not snap["signing"]["balanced"]:
                    items.append({"kind": "账实不平", "ref": "report_pack_summary",
                                  "text": "码包与摘要跨表联查对账存在差异，见 /api/reports/reconcile"})
            else:
                items.append({"kind": "缺册", "ref": c["title"], "text": c["detail"]})
    for t in snap["signing"].get("reconcile", {}).get("checks", []):
        if not t["ok"] and t["name"] != "formal_set_complete":
            items.append({"kind": "对账异常", "ref": t["name"], "text": t["detail"]})
    if snap["signing"]["shadow_pending"]:
        items.append({
            "kind": "乙轨影子签票",
            "ref": "sign_shadow_ledger",
            "text": f"{snap['signing']['shadow_pending']} 张签发意图双轨影子票待升正；正式 reports 零改，升正后核验改读齐套集合",
        })
    if snap["signing"]["archived_count"]:
        items.append({"kind": "空签归档", "ref": "sign_archive",
                      "text": f"{snap['signing']['archived_count']} 条缺套空签已沉只读归档"})
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试焙", "试煮", "试凝", "试拆", "试配", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '混凝土试块养护台', "triage": t,
            "chain": '试块浇筑 → 拆模编号 → 标养入池 → 同条件养护 → 抗压破型 → 强度评定 → 龄期台账 → 报告签发',
            "rules": rules_bundle(),
            "signing": signing.chain_board()}
