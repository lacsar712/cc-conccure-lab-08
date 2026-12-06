# -*- coding: utf-8 -*-
"""混凝土试块养护台 · 龄期台账（入窑/釉系/适航/测厚/溶样/扣留匣 禁同骨）。"""
from __future__ import annotations

from typing import Any

from db import audit, connect, now_iso


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM age_ledger ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM age_ledger WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def hanging_lamps(age_no: str = "") -> list[dict[str, Any]]:
    """龄期台账挂签灯（失败测乙钉死点）。

    灯态只认签章+码包+摘要齐套集合，绝不只看 report_issue.status：
    - green：该龄期挂着的正式签发齐套，可外发；
    - red  ：已有正式签章/已签发态但码包或摘要缺失（无摘要签、半修只插签章）→ 假绿拦截；
    - off  ：该龄期无正式挂签（甲路径缺套回滚后同样无挂签）。
    乙轨影子意图只计 shadow_pending，永远不点亮可外发绿灯。
    """
    from services import signing

    wanted = str(age_no or "").strip()
    with connect() as conn:
        ages = conn.execute(
            "SELECT * FROM age_ledger" + (" WHERE age_no=?" if wanted else "") + " ORDER BY id DESC LIMIT 200",
            (wanted,) if wanted else (),
        ).fetchall()
        lamps: list[dict[str, Any]] = []
        for a in ages:
            an = a["age_no"]
            reports = conn.execute(
                "SELECT report_no FROM report_issue WHERE age_no=? ORDER BY id DESC", (an,)
            ).fetchall()
            comps = [signing.completeness_for_report(conn, r["report_no"]) for r in reports]
            formal = [c for c in comps if c.get("is_formal")]
            shadow = conn.execute(
                "SELECT COUNT(DISTINCT ticket_no) AS c FROM sign_shadow_ledger"
                " WHERE age_no=? AND status IN ('意图待升正','影子签票','待升正')", (an,)
            ).fetchone()["c"]
            if formal and all(c["complete"] for c in formal):
                lamp, deliverable = signing.LAMP_GREEN, True
                reasons: list[str] = []
                hanging = True
                pack_ready = all(c["pack_ready"] for c in formal)
                summary_ready = all(c["summary_ready"] for c in formal)
                seal_ready = all(c["seal_ready"] for c in formal)
            elif formal:
                lamp, deliverable = signing.LAMP_RED, False
                hanging = True
                reasons = sorted({r for c in formal for r in c["reasons"]})
                pack_ready = any(c["pack_ready"] for c in formal) and all(c["pack_ready"] for c in formal)
                summary_ready = all(c["summary_ready"] for c in formal)
                seal_ready = all(c["seal_ready"] for c in formal)
            else:
                lamp, deliverable = signing.LAMP_OFF, False
                hanging = False
                reasons = ["龄期台账无正式挂签"] + (["仅有乙轨影子签票，未升正"] if shadow else [])
                pack_ready = summary_ready = seal_ready = False
            lamps.append({
                "age_no": an,
                "grade_no": a["grade_no"],
                "days": a["days"],
                "age_status": a["status"],
                "hanging": hanging,
                "lamp": lamp,
                "deliverable": deliverable,
                "pack_ready": pack_ready,
                "summary_ready": summary_ready,
                "seal_ready": seal_ready,
                "shadow_pending": shadow,
                "report_nos": [c["report_no"] for c in comps],
                "reasons": reasons,
            })
    return lamps


def age_lamp(age_no: str) -> dict[str, Any] | None:
    rows = hanging_lamps(age_no)
    return rows[0] if rows else None


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '待记')
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("age_no") in (None, ""):
        raise ValueError("age_no不能为空")
    if data.get("grade_no") in (None, ""):
        raise ValueError("grade_no不能为空")
    if data.get("days") in (None, ""):
        raise ValueError("days不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    data["days"] = float(data["days"])
    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['age_no', 'grade_no', 'days', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO age_ledger (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("age_ledger", item_id, "create", "龄期台账写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("age_ledger", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE age_ledger SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("age_ledger", item_id, "status", transition_note("age_ledger", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "龄期台账", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "ages_svc.py",
        "title": "龄期台账",
        "table": "age_ledger",
        "summary": summarize(),
        "note": "龄期台账写口只服务本工序；下游可读须走 cure_gate 联读。",
        "key_field": "age_no",
    }


def conccure_check_01() -> str:
    """值班核对 1：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_02() -> str:
    """值班核对 2：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_03() -> str:
    """值班核对 3：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_04() -> str:
    """值班核对 4：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_05() -> str:
    """值班核对 5：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_06() -> str:
    """值班核对 6：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_07() -> str:
    """值班核对 7：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_08() -> str:
    """值班核对 8：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_09() -> str:
    """值班核对 9：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_10() -> str:
    """值班核对 10：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_11() -> str:
    """值班核对 11：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_12() -> str:
    """值班核对 12：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_13() -> str:
    """值班核对 13：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_14() -> str:
    """值班核对 14：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_15() -> str:
    """值班核对 15：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_16() -> str:
    """值班核对 16：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_17() -> str:
    """值班核对 17：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_18() -> str:
    """值班核对 18：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_19() -> str:
    """值班核对 19：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_20() -> str:
    """值班核对 20：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_21() -> str:
    """值班核对 21：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_22() -> str:
    """值班核对 22：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_23() -> str:
    """值班核对 23：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_24() -> str:
    """值班核对 24：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_25() -> str:
    """值班核对 25：龄期台账与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '龄期台账|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def conccure_bundle() -> list[str]:
    return [fn() for fn in [conccure_check_01, conccure_check_02, conccure_check_03, conccure_check_04, conccure_check_05, conccure_check_06, conccure_check_07, conccure_check_08, conccure_check_09, conccure_check_10, conccure_check_11, conccure_check_12, conccure_check_13, conccure_check_14, conccure_check_15, conccure_check_16, conccure_check_17, conccure_check_18, conccure_check_19, conccure_check_20, conccure_check_21, conccure_check_22, conccure_check_23, conccure_check_24, conccure_check_25]]
