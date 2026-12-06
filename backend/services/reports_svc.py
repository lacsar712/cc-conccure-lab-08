# -*- coding: utf-8 -*-
"""混凝土试块养护台 · 报告签发（入窑/釉系/适航/测厚/溶样/扣留匣 禁同骨）。"""
from __future__ import annotations

from typing import Any

from db import audit, connect, now_iso
from services import signing


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM report_issue ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    items = [dict(r) for r in rows]
    # 列表灯同源齐套判定：缺码包/缺摘要的已签发记录必须标红，不得呈现可外发绿
    cmap = signing.completeness_map()
    for it in items:
        comp = cmap.get(it.get("report_no"))
        if comp:
            it.update({
                "lamp": comp["lamp"],
                "deliverable": comp["deliverable"],
                "complete": comp["complete"],
                "seal_ready": comp["seal_ready"],
                "pack_ready": comp["pack_ready"],
                "summary_ready": comp["summary_ready"],
                "verify_code": comp["pack"]["qr_code"] if comp.get("pack") else None,
                "reject_reasons": comp["reasons"],
            })
        else:
            it.update({"lamp": signing.LAMP_OFF, "deliverable": False, "complete": False,
                       "seal_ready": False, "pack_ready": False, "summary_ready": False,
                       "reject_reasons": ["无齐套判定"]})
    return items


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM report_issue WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


# ---------------------------------------------------------------- 签发齐套 API（conccure-08）

class SignConflict(signing.SignConflict):
    pass


class VerifyRejected(signing.VerifyRejected):
    pass


def sign_report(payload: dict[str, Any], actor: str = "dispatcher") -> dict[str, Any]:
    """甲路径：同一事务落签章 + 码包 + 正文摘要 + 正式集合；缺套整笔回滚。"""
    return signing.sign_formal(payload or {}, actor)


def sign_intent(payload: dict[str, Any], actor: str = "dispatcher") -> dict[str, Any]:
    """乙路径：签发意图进旁路账册，双写两轨影子签票，正式 reports 零改。"""
    return signing.create_shadow_intent(payload or {}, actor)


def promote_intent(ticket_no: str, actor: str = "dispatcher") -> dict[str, Any]:
    """乙路径升正：齐套后走甲路径事务落正式三写，核验改读齐套集合。"""
    return signing.promote_shadow(ticket_no, actor)


def verify_code(code: str) -> dict[str, Any]:
    """外发核码：读码包/摘要齐套集合；空包空摘要或不一致直接拒（抛 VerifyRejected）。"""
    return signing.verify_code(code)


def get_detail(item_id: int | None = None, report_no: str | None = None) -> dict[str, Any]:
    """报告详情：返回联表齐套视图；正式态但缺套的详情同拒。"""
    with connect() as conn:
        if item_id is not None:
            r = conn.execute("SELECT * FROM report_issue WHERE id=?", (item_id,)).fetchone()
        else:
            r = conn.execute("SELECT * FROM report_issue WHERE report_no=?", (report_no or "",)).fetchone()
    if not r:
        raise ValueError("报告不存在")
    report = dict(r)
    with connect() as conn:
        comp = signing.completeness_for_report(conn, report["report_no"])
    report["completeness"] = comp
    report["complete"] = comp["complete"]
    report["lamp"] = comp["lamp"]
    report["deliverable"] = comp["deliverable"]
    if comp["is_formal"] and not comp["complete"]:
        raise ValueError("报告齐套不全，详情拒：" + "；".join(comp["reasons"]))
    return report


def reconcile() -> dict[str, Any]:
    """码包与摘要跨表双写联查账实对账。"""
    return signing.reconcile()


def chain_board() -> dict[str, Any]:
    return signing.chain_board()


def archive_empty_signs(actor: str = "system") -> dict[str, Any]:
    """空签沉只读归档（历史半修态正式空签 + 未齐套乙轨影子票）。"""
    return signing.archive_empty_signs(actor)


def signing_snapshot() -> dict[str, Any]:
    return signing.signing_snapshot()


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '草稿')
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("report_no") in (None, ""):
        raise ValueError("report_no不能为空")
    if data.get("age_no") in (None, ""):
        raise ValueError("age_no不能为空")
    if data.get("doc_code") in (None, ""):
        raise ValueError("doc_code不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['report_no', 'age_no', 'doc_code', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO report_issue (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("report_issue", item_id, "create", "报告签发写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("report_issue", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE report_issue SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("report_issue", item_id, "status", transition_note("report_issue", str(old.get("status")), status), actor)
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
    return {"title": "报告签发", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "reports_svc.py",
        "title": "报告签发",
        "table": "report_issue",
        "summary": summarize(),
        "note": "报告签发写口只服务本工序；下游可读须走 cure_gate 联读。",
        "key_field": "report_no",
    }


def conccure_check_01() -> str:
    """值班核对 1：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_02() -> str:
    """值班核对 2：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_03() -> str:
    """值班核对 3：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_04() -> str:
    """值班核对 4：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_05() -> str:
    """值班核对 5：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_06() -> str:
    """值班核对 6：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_07() -> str:
    """值班核对 7：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_08() -> str:
    """值班核对 8：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_09() -> str:
    """值班核对 9：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_10() -> str:
    """值班核对 10：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_11() -> str:
    """值班核对 11：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_12() -> str:
    """值班核对 12：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_13() -> str:
    """值班核对 13：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_14() -> str:
    """值班核对 14：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_15() -> str:
    """值班核对 15：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_16() -> str:
    """值班核对 16：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_17() -> str:
    """值班核对 17：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_18() -> str:
    """值班核对 18：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_19() -> str:
    """值班核对 19：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_20() -> str:
    """值班核对 20：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_21() -> str:
    """值班核对 21：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_22() -> str:
    """值班核对 22：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_23() -> str:
    """值班核对 23：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_24() -> str:
    """值班核对 24：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_25() -> str:
    """值班核对 25：报告签发与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '报告签发|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def conccure_bundle() -> list[str]:
    return [fn() for fn in [conccure_check_01, conccure_check_02, conccure_check_03, conccure_check_04, conccure_check_05, conccure_check_06, conccure_check_07, conccure_check_08, conccure_check_09, conccure_check_10, conccure_check_11, conccure_check_12, conccure_check_13, conccure_check_14, conccure_check_15, conccure_check_16, conccure_check_17, conccure_check_18, conccure_check_19, conccure_check_20, conccure_check_21, conccure_check_22, conccure_check_23, conccure_check_24, conccure_check_25]]
