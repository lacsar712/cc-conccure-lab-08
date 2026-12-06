# -*- coding: utf-8 -*-
"""报告签发 · 签章/码包/正文摘要 齐套落账核心（conccure-08 功能题）。

两条路径共用同一套齐套判定：
- 甲（alpha）：`sign_formal` 在**同一事务**内落 report_issue(已签发) + report_seal(签章)
  + report_qr_pack(码包) + report_summary(正文摘要) + report_formal_signing(正式集合)；
  缺码包或缺摘要即抛 `SignIncomplete` 并整体回滚，签章绝不进正式集合。
- 乙（beta）：`create_shadow_intent` 只写旁路账册 sign_shadow_ledger 的 intent/shadow 两轨
  影子签票，正式 reports 零改；`promote_shadow` 齐套后复用甲路径事务升正；
  空签由 `archive_empty_signs` 沉只读归档 sign_archive。

判定同源：列表灯、详情、外发核验、ages 挂签灯、cure_gate 门闩、账实对账全部读这里的
齐套集合（report_formal_signing 联表 pack/summary/seal），任何一处都不得只看 status 字符串。
"""
from __future__ import annotations

import hashlib
import json
import secrets
from typing import Any

from db import connect, now_iso

FORMAL_STATUSES = ("已签发", "正式")
LAMP_GREEN = "green"   # 签章 + 码包 + 摘要齐套，可外发
LAMP_RED = "red"       # 有签章/正式态但缺码包或缺摘要（假绿陷阱）
LAMP_OFF = "off"       # 无挂签
LAMP_SHADOW = "shadow"  # 仅乙轨影子意图，非正式挂签


class SignError(ValueError):
    """签发类业务错误基类（ValueError 子类，沿用 HTTP 400 约定）。"""


class SignIncomplete(SignError):
    """码包或正文摘要缺失/为空：整笔不得落正式集合。"""


class SignConflict(SignError):
    """同一评定已有正式签发：双签发只一路。HTTP 映射 409。"""


class VerifyRejected(SignError):
    """外发核码被拒：码包/摘要空、不一致或不存在。"""


# ---------------------------------------------------------------- 基础工具

def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_hex(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _new_no(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(6).upper()}"


def _row_dict(row) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


# ---------------------------------------------------------------- 码包 / 摘要构造

def build_summary(
    *,
    report_no: str,
    age_no: str = "",
    grade_no: str = "",
    doc_code: str = "",
    days: Any = None,
    mpa: Any = None,
    summary_text: str | None = None,
    actor: str = "system",
) -> dict[str, Any]:
    """构造正文摘要行内容。显式正文优先；缺省按主链事实生成，保证非空。"""
    text = (summary_text or "").strip()
    if not text:
        bits = [f"混凝土试块报告 {report_no}"]
        if doc_code:
            bits.append(f"文档编码 {doc_code}")
        if age_no:
            bits.append(f"龄期台账 {age_no}" + (f"（{days}d）" if days not in (None, "") else ""))
        if grade_no:
            bits.append(f"强度评定 {grade_no}" + (f"，实测 {mpa}MPa" if mpa not in (None, "") else ""))
        bits.append("正文摘要与码包摘要值双写落账，外发核验以摘要值对账为准。")
        text = "：".join(bits[:1]) + "，".join(bits[1:]) if len(bits) > 1 else bits[0]
    if not text:
        return {"summary_no": "", "report_no": report_no, "age_no": age_no, "grade_no": grade_no,
                "body_text": "", "digest": "", "source_json": "{}", "status": "缺摘要", "actor": actor}
    digest = sha256_hex(text)
    source = {
        "report_no": report_no, "age_no": age_no, "grade_no": grade_no,
        "doc_code": doc_code, "days": days, "mpa": mpa, "auto_generated": not bool((summary_text or "").strip()),
    }
    return {
        "summary_no": _new_no("SUM"),
        "report_no": report_no,
        "age_no": age_no,
        "grade_no": grade_no,
        "body_text": text,
        "digest": digest,
        "source_json": canonical_json(source),
        "status": "已摘要",
        "actor": actor,
    }


def build_pack(
    *,
    report_no: str,
    age_no: str = "",
    grade_no: str = "",
    doc_code: str = "",
    summary_digest: str,
    summary_no: str = "",
    actor: str = "system",
    issued_at: str | None = None,
) -> dict[str, Any]:
    """构造二维码包：核验码 + 规范载荷 + 包哈希。"""
    pack_no = _new_no("QRP")
    qr_token = secrets.token_hex(12)
    issued_at = issued_at or now_iso()
    payload = {
        "v": 1,
        "kind": "conccure-qr-pack",
        "pack_no": pack_no,
        "token": qr_token,
        "report_no": report_no,
        "age_no": age_no,
        "grade_no": grade_no,
        "doc_code": doc_code,
        "summary_no": summary_no,
        "summary_digest": summary_digest,
        "issued_at": issued_at,
    }
    payload_json = canonical_json(payload)
    pack_hash = sha256_hex(payload_json)
    qr_code = f"CCR1|{pack_no}|{qr_token}|{pack_hash}"
    return {
        "pack_no": pack_no,
        "report_no": report_no,
        "age_no": age_no,
        "grade_no": grade_no,
        "qr_token": qr_token,
        "qr_code": qr_code,
        "payload_json": payload_json,
        "pack_hash": pack_hash,
        "status": "齐套",
        "actor": actor,
        "created_at": issued_at,
        "updated_at": issued_at,
    }


# ---------------------------------------------------------------- 齐套判定（同源）

def completeness_for_report(conn, report_no: str) -> dict[str, Any]:
    """返回某报告的签章/码包/摘要齐套状态与灯态。所有读取走同一连接。"""
    report = conn.execute("SELECT * FROM report_issue WHERE report_no=?", (report_no,)).fetchone()
    if report is None:
        return {"report_no": report_no, "exists": False, "lamp": LAMP_OFF, "deliverable": False, "reasons": ["报告不存在"]}
    seal = conn.execute(
        "SELECT * FROM report_seal WHERE report_no=? ORDER BY id DESC LIMIT 1", (report_no,)
    ).fetchone()
    pack = conn.execute(
        "SELECT * FROM report_qr_pack WHERE report_no=? ORDER BY id DESC LIMIT 1", (report_no,)
    ).fetchone()
    summ = conn.execute(
        "SELECT * FROM report_summary WHERE report_no=? ORDER BY id DESC LIMIT 1", (report_no,)
    ).fetchone()
    formal = conn.execute(
        "SELECT * FROM report_formal_signing WHERE report_no=?", (report_no,)
    ).fetchone()

    reasons: list[str] = []
    has_seal = seal is not None and bool(seal["seal_hash"])
    has_pack = pack is not None and bool(pack["qr_code"]) and bool(pack["pack_hash"])
    has_summary = summ is not None and bool(summ["body_text"]) and bool(summ["digest"])

    digest_match = False
    hash_match = False
    if has_pack and has_summary:
        try:
            payload = json.loads(pack["payload_json"] or "{}")
            digest_match = str(payload.get("summary_digest") or "") == summ["digest"]
        except Exception:
            digest_match = False
        hash_match = sha256_hex(pack["payload_json"] or "") == pack["pack_hash"]
        if not digest_match:
            reasons.append("码包内摘要值与正文摘要不一致")
        if not hash_match:
            reasons.append("码包哈希校验失败")

    if not has_seal:
        reasons.append("缺签章记录")
    if not has_pack:
        reasons.append("缺二维码包")
    elif not (hash_match and digest_match):
        pass
    if not has_summary:
        reasons.append("缺正文摘要")

    is_formal = (str(report["status"] or "") in FORMAL_STATUSES) or (formal is not None) or has_seal
    complete = bool(formal is not None and has_seal and has_pack and has_summary and digest_match and hash_match)

    if complete:
        lamp, deliverable = LAMP_GREEN, True
        reasons = []
    elif is_formal:
        lamp, deliverable = LAMP_RED, False
        if not reasons:
            reasons.append("正式态签章但码包/摘要未齐套")
    else:
        lamp, deliverable = LAMP_OFF, False
        reasons = ["尚未完成齐套签发"]

    return {
        "report_no": report_no,
        "exists": True,
        "report_id": report["id"],
        "report_status": report["status"],
        "is_formal": bool(is_formal),
        "has_seal": has_seal,
        "seal_ready": has_seal,
        "has_pack": has_pack,
        "pack_ready": has_pack and hash_match and digest_match,
        "has_summary": has_summary,
        "summary_ready": has_summary,
        "digest_match": digest_match,
        "hash_match": hash_match,
        "in_formal_set": formal is not None,
        "complete": complete,
        "deliverable": deliverable,
        "lamp": lamp,
        "reasons": reasons,
        "seal": _row_dict(seal),
        "pack": _row_dict(pack),
        "summary": _row_dict(summ),
        "formal": _row_dict(formal),
    }


def completeness_map() -> dict[str, dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT report_no FROM report_issue").fetchall()
        return {r["report_no"]: completeness_for_report(conn, r["report_no"]) for r in rows}


def formal_signing_set() -> list[dict[str, Any]]:
    """齐套集合：正式签发联表签章/码包/摘要（外发核验、门闩只读这个集合）。"""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT f.*, r.status AS report_status, r.doc_code AS doc_code, r.note AS report_note,
                   p.pack_no AS pack_no, p.qr_code AS qr_code, p.pack_hash AS pack_hash,
                   s.summary_no AS summary_no, s.body_text AS body_text, s.digest AS digest,
                   se.seal_no AS seal_no, se.seal_hash AS seal_hash
            FROM report_formal_signing f
            LEFT JOIN report_issue r ON r.id = f.report_id
            LEFT JOIN report_seal se ON se.id = f.seal_id
            LEFT JOIN report_qr_pack p ON p.id = f.pack_id
            LEFT JOIN report_summary s ON s.id = f.summary_id
            ORDER BY f.id DESC
            """
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- 甲路径：同事务正式签发

def _resolve_subject(conn, payload: dict[str, Any]) -> dict[str, Any]:
    age_no = str(payload.get("age_no") or "").strip()
    grade_no = str(payload.get("grade_no") or "").strip()
    days = payload.get("days")
    mpa = payload.get("mpa")
    age_row = None
    if age_no:
        age_row = conn.execute("SELECT * FROM age_ledger WHERE age_no=?", (age_no,)).fetchone()
        if age_row is not None:
            days = days if days not in (None, "") else age_row["days"]
            if not grade_no:
                grade_no = str(age_row["grade_no"] or "")
            g = conn.execute("SELECT mpa FROM strength_grade WHERE grade_no=?", (grade_no,)).fetchone()
            if g is not None and mpa in (None, ""):
                mpa = g["mpa"]
    if not grade_no and age_row is not None:
        grade_no = str(age_row["grade_no"] or "")
    sign_key = grade_no or age_no or str(payload.get("report_no") or "")
    return {"age_no": age_no, "grade_no": grade_no, "sign_key": sign_key, "days": days, "mpa": mpa}


def _sign_formal_conn(conn, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    """在已开启事务的连接上执行甲路径三写 + 正式集合登记。不负责 commit/rollback。"""
    report_no = str(payload.get("report_no") or "").strip()
    age_no = str(payload.get("age_no") or "").strip()
    doc_code = str(payload.get("doc_code") or "").strip()
    if not report_no:
        raise ValueError("report_no不能为空")
    if not age_no:
        raise ValueError("age_no不能为空")
    if not doc_code:
        raise ValueError("doc_code不能为空")
    actor = actor or "dispatcher"
    now = now_iso()
    subj = _resolve_subject(conn, payload)
    sign_key = subj["sign_key"]

    # 同评定双签发防护：事务内先查，UNIQUE(sign_key) 再兜底（并发下第二个必撞唯一键）
    dup = conn.execute(
        "SELECT report_no FROM report_formal_signing WHERE sign_key=?", (sign_key,)
    ).fetchone()
    if dup is not None:
        raise SignConflict(f"评定 {sign_key} 已有正式签发 {dup['report_no']}，同评定双签发只一路")
    dup_report = conn.execute(
        "SELECT id, status FROM report_issue WHERE report_no=?", (report_no,)
    ).fetchone()
    if dup_report is not None and str(dup_report["status"]) in FORMAL_STATUSES:
        raise SignConflict(f"报告 {report_no} 已正式签发，不得重复签发")

    # 1) 正文摘要（先构造，空则整笔失败）
    summary = build_summary(
        report_no=report_no, age_no=subj["age_no"], grade_no=subj["grade_no"], doc_code=doc_code,
        days=subj["days"], mpa=subj["mpa"], summary_text=payload.get("summary_text"), actor=actor,
    )
    if not summary.get("body_text") or not summary.get("digest"):
        raise SignIncomplete(f"报告 {report_no} 正文摘要为空，整笔回滚")

    # 2) 二维码包（空则整笔失败；禁止先亮签章再补码包）
    pack = build_pack(
        report_no=report_no, age_no=subj["age_no"], grade_no=subj["grade_no"], doc_code=doc_code,
        summary_digest=summary["digest"], summary_no=summary["summary_no"], actor=actor, issued_at=now,
    )
    if not pack.get("qr_code") or not pack.get("pack_hash") or not pack.get("pack_no"):
        raise SignIncomplete(f"报告 {report_no} 二维码包为空，整笔回滚")

    # 3) 报告正式行（草稿同号可转正复用；否则插入）
    note = str(payload.get("note") or "齐套签发：签章+码包+摘要同事务落账")
    if dup_report is not None:
        report_id = int(dup_report["id"])
        conn.execute(
            "UPDATE report_issue SET age_no=?, doc_code=?, status='已签发', note=?, actor=?, updated_at=? WHERE id=?",
            (age_no, doc_code, note, actor, now, report_id),
        )
    else:
        cur = conn.execute(
            "INSERT INTO report_issue(report_no, age_no, doc_code, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (report_no, age_no, doc_code, "已签发", note, actor, now, now),
        )
        report_id = int(cur.lastrowid)

    seal_no = _new_no("SEAL")
    seal_hash = sha256_hex(canonical_json({
        "seal_no": seal_no, "report_no": report_no, "sign_key": sign_key,
        "summary_digest": summary["digest"], "pack_hash": pack["pack_hash"], "actor": actor, "at": now,
    }))
    cur = conn.execute(
        "INSERT INTO report_seal(seal_no, report_no, age_no, grade_no, seal_hash, seal_mark, status, actor, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (seal_no, report_no, subj["age_no"], subj["grade_no"], seal_hash,
         f"CONCCURE-SEAL:{seal_no}", "已签章", actor, now, now),
    )
    seal_id = int(cur.lastrowid)

    cur = conn.execute(
        "INSERT INTO report_summary(summary_no, report_no, age_no, grade_no, body_text, digest, source_json, status, actor, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (summary["summary_no"], report_no, subj["age_no"], subj["grade_no"],
         summary["body_text"], summary["digest"], summary["source_json"], summary["status"], actor, now, now),
    )
    summary_id = int(cur.lastrowid)

    cur = conn.execute(
        "INSERT INTO report_qr_pack(pack_no, report_no, age_no, grade_no, qr_token, qr_code, payload_json, pack_hash, status, actor, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (pack["pack_no"], report_no, subj["age_no"], subj["grade_no"], pack["qr_token"], pack["qr_code"],
         pack["payload_json"], pack["pack_hash"], pack["status"], actor, pack["created_at"], pack["updated_at"]),
    )
    pack_id = int(cur.lastrowid)

    sign_no = _new_no("SIGN")
    cur = conn.execute(
        "INSERT INTO report_formal_signing(sign_no, report_no, age_no, grade_no, sign_key, report_id, seal_id, pack_id, summary_id, status, actor, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (sign_no, report_no, subj["age_no"], subj["grade_no"], sign_key, report_id, seal_id, pack_id,
         summary_id, "已签发", actor, now, now),
    )
    formal_id = int(cur.lastrowid)

    conn.execute(
        "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at)"
        " VALUES (?,?,?,?,?,?)",
        ("report_issue", report_id, "sign",
         f"正式签发 {report_no}：同一事务落签章 {seal_no}/码包 {pack['pack_no']}/摘要 {summary['summary_no']}，评定键={sign_key}",
         actor, now),
    )

    report = conn.execute("SELECT * FROM report_issue WHERE id=?", (report_id,)).fetchone()
    seal = conn.execute("SELECT * FROM report_seal WHERE id=?", (seal_id,)).fetchone()
    pack_row = conn.execute("SELECT * FROM report_qr_pack WHERE id=?", (pack_id,)).fetchone()
    summary_row = conn.execute("SELECT * FROM report_summary WHERE id=?", (summary_id,)).fetchone()
    formal_row = conn.execute("SELECT * FROM report_formal_signing WHERE id=?", (formal_id,)).fetchone()

    return {
        "ok": True,
        "badge": "lit",  # 码包与摘要齐套，签章徽才允许亮
        "lamp": LAMP_GREEN,
        "verify_code": pack["qr_code"],
        "sign_key": sign_key,
        "report": dict(report),
        "seal": dict(seal),
        "pack": dict(pack_row),
        "summary": dict(summary_row),
        "signing": dict(formal_row),
    }


def sign_formal(payload: dict[str, Any], actor: str = "dispatcher") -> dict[str, Any]:
    """甲路径入口：单连接 + BEGIN IMMEDIATE，三写同事务，失败全回滚。

    UNIQUE(sign_key)/UNIQUE(report_no) 在并发下兜底，IntegrityError 转 SignConflict（HTTP 409）。
    """
    import sqlite3

    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        result = _sign_formal_conn(conn, payload or {}, actor)
        conn.commit()
        return result
    except sqlite3.IntegrityError as e:
        conn.rollback()
        msg = str(e)
        if "sign_key" in msg or "report_formal_signing" in msg or "UNIQUE" in msg.upper():
            raise SignConflict(f"同评定并发签发冲突，只保留一路：{msg}") from e
        raise SignIncomplete(f"签发落账唯一约束失败，整笔回滚：{msg}") from e
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------- 外发核码

def verify_code(code: str) -> dict[str, Any]:
    """外发核验：按核验码/码包号/令牌/报告号读取齐套集合，任何缺失或不一致直接拒。"""
    raw = str(code or "").strip()
    if not raw:
        raise VerifyRejected("缺少核验码，核验接口拒")

    with connect() as conn:
        pack = None
        if raw.startswith("CCR1|"):
            parts = raw.split("|")
            pack_no = parts[1] if len(parts) > 1 else ""
            pack = conn.execute("SELECT * FROM report_qr_pack WHERE pack_no=?", (pack_no,)).fetchone()
            if pack is not None and len(parts) >= 4:
                if pack["qr_token"] != parts[2] or pack["pack_hash"] != parts[3]:
                    raise VerifyRejected("二维码包校验值不一致，核验拒")
        if pack is None:
            pack = conn.execute(
                "SELECT * FROM report_qr_pack WHERE qr_code=? OR qr_token=? OR pack_no=?",
                (raw, raw, raw),
            ).fetchone()

        if pack is None:
            # 外发员手里只有报告号（签章徽已亮但码包空）的情形
            report = conn.execute("SELECT * FROM report_issue WHERE report_no=?", (raw,)).fetchone()
            if report is not None:
                comp = completeness_for_report(conn, raw)
                if comp["complete"]:
                    summ = comp["summary"]
                    return {
                        "valid": True,
                        "matched": True,
                        "code": raw,
                        "report_no": raw,
                        "pack_no": comp["pack"]["pack_no"] if comp.get("pack") else None,
                        "report": dict(report),
                        "summary": summ["body_text"],
                        "digest": summ["digest"],
                        "seal_no": comp["seal"]["seal_no"] if comp.get("seal") else None,
                    }
                raise VerifyRejected(
                    f"报告 {raw} 二维码包与正文摘要不齐，核验接口直接拒：" + "；".join(comp["reasons"])
                )
            raise VerifyRejected(f"核验码不存在且无对应报告：{raw}")

        report_no = pack["report_no"]
        comp = completeness_for_report(conn, report_no)
        if not comp["complete"]:
            raise VerifyRejected(f"码包 {pack['pack_no']} 对应报告齐套校验失败，核验拒：" + "；".join(comp["reasons"]))

        summ = comp["summary"]
        report = comp["report"] if comp.get("report") else conn.execute(
            "SELECT * FROM report_issue WHERE report_no=?", (report_no,)
        ).fetchone()
        return {
            "valid": True,
            "matched": True,
            "code": raw,
            "report_no": report_no,
            "pack_no": pack["pack_no"],
            "report": dict(report) if report is not None else None,
            "summary": summ["body_text"],
            "digest": summ["digest"],
            "seal_no": comp["seal"]["seal_no"] if comp.get("seal") else None,
        }


# ---------------------------------------------------------------- 乙路径：旁路账册双轨影子签票

def _shadow_material(payload: dict[str, Any], ticket_no: str) -> dict[str, Any]:
    summary_text = str(payload.get("summary_text") or "").strip()
    digest = sha256_hex(summary_text) if summary_text else None
    seal_hash = "SHADOW:" + sha256_hex(canonical_json({
        "ticket_no": ticket_no, "report_no": payload.get("report_no"),
        "age_no": payload.get("age_no"), "doc_code": payload.get("doc_code"),
        "summary_digest": digest or "",
    }))[:40]
    pack_code = f"SHADOWCCR1|{ticket_no}|{secrets.token_hex(8)}" if digest else ""
    return {"summary_digest": digest, "seal_hash": seal_hash, "pack_code": pack_code,
            "ready": 1 if (digest and pack_code) else 0}


def create_shadow_intent(payload: dict[str, Any], actor: str = "dispatcher") -> dict[str, Any]:
    """乙路径：签发意图进旁路账册，双写 intent / shadow 两轨影子签票；正式表零改。"""
    data = dict(payload or {})
    report_no = str(data.get("report_no") or "").strip()
    age_no = str(data.get("age_no") or "").strip()
    doc_code = str(data.get("doc_code") or "").strip()
    if not report_no:
        raise ValueError("report_no不能为空")
    if not age_no:
        raise ValueError("age_no不能为空")
    if not doc_code:
        raise ValueError("doc_code不能为空")
    actor = actor or "dispatcher"
    ticket_no = _new_no("SHD")
    mat = _shadow_material(data, ticket_no)
    now = now_iso()
    intent_json = canonical_json({**data, "_ticket_no": ticket_no})

    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        tracks: list[dict[str, Any]] = []
        for track, status, extra in (
            ("intent", "意图待升正", {"seal_hash": None, "pack_code": None, "summary_digest": mat["summary_digest"], "ready": mat["ready"]}),
            ("shadow", "影子签票", {"seal_hash": mat["seal_hash"], "pack_code": mat["pack_code"],
                                   "summary_digest": mat["summary_digest"], "ready": mat["ready"]}),
        ):
            cur = conn.execute(
                "INSERT INTO sign_shadow_ledger(ticket_no, track, report_no, age_no, grade_no, intent_json,"
                " seal_hash, pack_code, summary_digest, ready, status, promoted_report_no, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ticket_no, track, report_no, age_no, str(data.get("grade_no") or ""), intent_json,
                 extra["seal_hash"], extra["pack_code"], extra["summary_digest"], extra["ready"],
                 status, None, actor, now, now),
            )
            row = conn.execute("SELECT * FROM sign_shadow_ledger WHERE id=?", (int(cur.lastrowid),)).fetchone()
            tracks.append(dict(row))
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at)"
            " VALUES (?,?,?,?,?,?)",
            ("sign_shadow_ledger", tracks[0]["id"], "shadow_intent",
             f"乙路径签发意图 {report_no} 进旁路账册，双写两轨票 {ticket_no}（ready={mat['ready']}），正式 reports 零改",
             actor, now),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {"ok": True, "formal_changed": False, "ticket_no": ticket_no, "tracks": tracks}


def promote_shadow(ticket_no: str, actor: str = "dispatcher") -> dict[str, Any]:
    """升正：两轨齐套则在同一事务内复用甲路径正式三写，并把两轨标记已升正。"""
    ticket_no = str(ticket_no or "").strip()
    if not ticket_no:
        raise ValueError("ticket_no不能为空")
    actor = actor or "dispatcher"
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("SELECT * FROM sign_shadow_ledger WHERE ticket_no=?", (ticket_no,)).fetchall()
        if not rows:
            raise ValueError(f"旁路账册无此签票：{ticket_no}")
        if any(str(r["status"]) == "已升正" for r in rows):
            raise ValueError(f"影子签票 {ticket_no} 已升正，不得重复升正")
        shadow = next((r for r in rows if r["track"] == "shadow"), None)
        intent_row = next((r for r in rows if r["track"] == "intent"), rows[0])
        try:
            payload = json.loads(intent_row["intent_json"] or "{}")
        except Exception:
            payload = {}
        payload.pop("_ticket_no", None)
        if not shadow or not shadow["ready"] or not shadow["summary_digest"] or not shadow["pack_code"]:
            raise SignIncomplete(f"影子签票 {ticket_no} 缺码包/摘要，不能升正；请补正后升正或归档为空签")

        result = _sign_formal_conn(conn, payload, actor)
        now = now_iso()
        conn.execute(
            "UPDATE sign_shadow_ledger SET status='已升正', promoted_report_no=?, updated_at=? WHERE ticket_no=?",
            (result["report"]["report_no"], now, ticket_no),
        )
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at)"
            " VALUES (?,?,?,?,?,?)",
            ("sign_shadow_ledger", intent_row["id"], "promote",
             f"乙轨 {ticket_no} 升正为正式报告 {result['report']['report_no']}，核验改读码包摘要齐套集合",
             actor, now),
        )
        conn.commit()
        result["ticket_no"] = ticket_no
        result["promoted_tracks"] = 2
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------- 空签沉只读归档

def archive_empty_signs(actor: str = "system") -> dict[str, Any]:
    """把缺码包/缺摘要的空签沉入 sign_archive（只增不改的只读归档）。

    覆盖两类：历史半修态的正式空签（report_issue 已签发但齐套失败）、
    未齐套的乙轨影子票。已归档的不重复处理。
    """
    actor = actor or "system"
    archived: list[dict[str, Any]] = []
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        now = now_iso()

        # 1) 正式空签
        reports = conn.execute("SELECT * FROM report_issue").fetchall()
        for r in reports:
            if str(r["status"]) in {"已归档"}:
                continue
            comp = completeness_for_report(conn, r["report_no"])
            if comp["is_formal"] and not comp["complete"]:
                archive_no = _new_no("ARC")
                reason = "签章在但码包/摘要不齐：" + "；".join(comp["reasons"])
                snap = canonical_json({
                    "report": dict(r),
                    "seal": comp.get("seal"), "pack": comp.get("pack"), "summary": comp.get("summary"),
                })
                cur = conn.execute(
                    "INSERT INTO sign_archive(archive_no, source_kind, source_ref, report_no, age_no, reason,"
                    " snapshot_json, status, actor, created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (archive_no, "formal_empty_sign", r["report_no"], r["report_no"], r["age_no"],
                     reason, snap, "只读归档", actor, now),
                )
                archived.append({"archive_id": int(cur.lastrowid), "archive_no": archive_no,
                                 "source_kind": "formal_empty_sign", "source_ref": r["report_no"],
                                 "report_no": r["report_no"], "reason": reason})
                conn.execute("DELETE FROM report_formal_signing WHERE report_no=?", (r["report_no"],))
                conn.execute("UPDATE report_issue SET status='已归档', updated_at=? WHERE id=?", (now, r["id"]))
                conn.execute("UPDATE report_seal SET status='已归档', updated_at=? WHERE report_no=?", (now, r["report_no"]))

        # 2) 未齐套的乙轨空影子票
        tickets = conn.execute(
            "SELECT ticket_no, MIN(report_no) AS report_no, MIN(age_no) AS age_no,"
            " MAX(CASE WHEN track='shadow' THEN ready ELSE 0 END) AS shadow_ready,"
            " MAX(CASE WHEN track='shadow' THEN summary_digest ELSE NULL END) AS digest"
            " FROM sign_shadow_ledger GROUP BY ticket_no"
        ).fetchall()
        for t in tickets:
            rows = conn.execute("SELECT status FROM sign_shadow_ledger WHERE ticket_no=?", (t["ticket_no"],)).fetchall()
            statuses = {str(x["status"]) for x in rows}
            if statuses & {"已升正", "已归档"}:
                continue
            if not t["shadow_ready"] or not t["digest"]:
                archive_no = _new_no("ARC")
                reason = "乙轨影子签票缺码包/摘要，不具备升正条件，沉只读归档"
                tracks = [dict(x) for x in conn.execute(
                    "SELECT * FROM sign_shadow_ledger WHERE ticket_no=?", (t["ticket_no"],)).fetchall()]
                cur = conn.execute(
                    "INSERT INTO sign_archive(archive_no, source_kind, source_ref, report_no, age_no, reason,"
                    " snapshot_json, status, actor, created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (archive_no, "shadow_empty_ticket", t["ticket_no"], t["report_no"], t["age_no"],
                     reason, canonical_json({"tracks": tracks}), "只读归档", actor, now),
                )
                archived.append({"archive_id": int(cur.lastrowid), "archive_no": archive_no,
                                 "source_kind": "shadow_empty_ticket", "source_ref": t["ticket_no"],
                                 "report_no": t["report_no"], "reason": reason})
                conn.execute(
                    "UPDATE sign_shadow_ledger SET status='已归档', updated_at=? WHERE ticket_no=?",
                    (now, t["ticket_no"]),
                )

        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at)"
            " VALUES (?,?,?,?,?,?)",
            ("sign_archive", 0, "archive_empty", f"空签沉只读归档 {len(archived)} 条", actor, now),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"ok": True, "count": len(archived), "archived": archived}


# ---------------------------------------------------------------- 对账 / 门闩看板

def reconcile() -> dict[str, Any]:
    """码包与摘要跨表双写联查账实对账。"""
    checks: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []

    with connect() as conn:
        counts = {
            "report_issue_formal": conn.execute(
                "SELECT COUNT(*) AS c FROM report_issue WHERE status IN ('已签发','正式')").fetchone()["c"],
            "report_issue_archived": conn.execute(
                "SELECT COUNT(*) AS c FROM report_issue WHERE status='已归档'").fetchone()["c"],
            "report_seal": conn.execute("SELECT COUNT(*) AS c FROM report_seal").fetchone()["c"],
            "report_qr_pack": conn.execute("SELECT COUNT(*) AS c FROM report_qr_pack").fetchone()["c"],
            "report_summary": conn.execute("SELECT COUNT(*) AS c FROM report_summary").fetchone()["c"],
            "formal_signing": conn.execute("SELECT COUNT(*) AS c FROM report_formal_signing").fetchone()["c"],
            "shadow_tracks": conn.execute("SELECT COUNT(*) AS c FROM sign_shadow_ledger").fetchone()["c"],
            "shadow_tickets": conn.execute(
                "SELECT COUNT(DISTINCT ticket_no) AS c FROM sign_shadow_ledger").fetchone()["c"],
            "archive": conn.execute("SELECT COUNT(*) AS c FROM sign_archive").fetchone()["c"],
        }

        # 检查 1：正式集合每行必须联到齐套的 seal/pack/summary 且摘要值一致
        formal_rows = conn.execute("SELECT * FROM report_formal_signing").fetchall()
        bad_formal = []
        for f in formal_rows:
            comp = completeness_for_report(conn, f["report_no"])
            if not comp["complete"]:
                bad_formal.append({"report_no": f["report_no"], "reasons": comp["reasons"]})
        checks.append({"name": "formal_set_complete", "ok": not bad_formal,
                       "detail": f"正式集合 {len(formal_rows)} 条，齐套 {len(formal_rows)-len(bad_formal)} 条"})
        mismatches.extend(bad_formal)

        # 检查 2：码包↔摘要一对一且摘要值一致
        join_bad = conn.execute(
            """
            SELECT p.report_no AS report_no, p.pack_no AS pack_no, s.summary_no AS summary_no,
                   json_extract(p.payload_json, '$.summary_digest') AS pack_digest, s.digest AS sum_digest
            FROM report_qr_pack p
            LEFT JOIN report_summary s ON s.report_no = p.report_no
            """
        ).fetchall()
        pair_bad = []
        for r in join_bad:
            if not r["summary_no"] or r["pack_digest"] != r["sum_digest"]:
                pair_bad.append({"report_no": r["report_no"], "pack_no": r["pack_no"],
                                 "pack_digest": r["pack_digest"], "summary_digest": r["sum_digest"]})
        checks.append({"name": "pack_summary_pair", "ok": not pair_bad,
                       "detail": f"码包 {counts['report_qr_pack']} 个与摘要联查，配对失败 {len(pair_bad)} 个"})
        mismatches.extend(pair_bad)

        # 检查 3：正式态 report_issue 必须全部在齐套集合（空签应已归档）
        formal_reports = conn.execute(
            "SELECT report_no FROM report_issue WHERE status IN ('已签发','正式')").fetchall()
        missing_registry = [r["report_no"] for r in formal_reports
                            if conn.execute(
                                "SELECT 1 FROM report_formal_signing WHERE report_no=?", (r["report_no"],)
                            ).fetchone() is None]
        checks.append({"name": "formal_reports_in_set", "ok": not missing_registry,
                       "detail": f"正式态报告 {len(formal_reports)} 条，未入正式集合 {len(missing_registry)} 条"})
        for rn in missing_registry:
            mismatches.append({"report_no": rn, "reason": "正式态报告未进齐套集合"})

        # 检查 4：码包/摘要不得孤儿
        orphan_pack = conn.execute(
            "SELECT p.report_no FROM report_qr_pack p LEFT JOIN report_issue r ON r.report_no=p.report_no"
            " WHERE r.id IS NULL").fetchall()
        orphan_sum = conn.execute(
            "SELECT s.report_no FROM report_summary s LEFT JOIN report_issue r ON r.report_no=s.report_no"
            " WHERE r.id IS NULL").fetchall()
        checks.append({"name": "no_orphan_pack_summary",
                       "ok": not orphan_pack and not orphan_sum,
                       "detail": f"孤儿码包 {len(orphan_pack)}、孤儿摘要 {len(orphan_sum)}"})

        # 检查 5：乙轨两轨完整性（每票恰好 intent+shadow 两行）
        track_bad = conn.execute(
            "SELECT ticket_no, COUNT(*) AS c, SUM(CASE WHEN track='intent' THEN 1 ELSE 0 END) AS i,"
            " SUM(CASE WHEN track='shadow' THEN 1 ELSE 0 END) AS s"
            " FROM sign_shadow_ledger GROUP BY ticket_no HAVING c<>2 OR i<>1 OR s<>1"
        ).fetchall()
        checks.append({"name": "shadow_dual_track", "ok": not track_bad,
                       "detail": f"旁路票 {counts['shadow_tickets']} 张，两轨异常 {len(track_bad)} 张"})

    balanced = all(c["ok"] for c in checks)
    return {"balanced": balanced, "counts": counts, "checks": checks, "mismatches": mismatches}


def signing_snapshot() -> dict[str, Any]:
    """供 cure_gate 联读/门闩与前端签发条使用的齐套快照。"""
    cmap = completeness_map()
    incomplete = [c for c in cmap.values() if c["is_formal"] and not c["complete"]]
    complete = [c for c in cmap.values() if c["complete"]]
    with connect() as conn:
        shadow_tickets = conn.execute("SELECT COUNT(DISTINCT ticket_no) AS c FROM sign_shadow_ledger").fetchone()["c"]
        shadow_pending = conn.execute(
            "SELECT COUNT(DISTINCT ticket_no) AS c FROM sign_shadow_ledger"
            " WHERE status IN ('意图待升正','影子签票','待升正')").fetchone()["c"]
        archived = conn.execute("SELECT COUNT(*) AS c FROM sign_archive").fetchone()["c"]
    recon = reconcile()
    return {
        "complete_count": len(complete),
        "incomplete": [
            {"report_no": c["report_no"], "lamp": c["lamp"], "reasons": c["reasons"],
             "pack_ready": c["pack_ready"], "summary_ready": c["summary_ready"], "seal_ready": c["seal_ready"]}
            for c in incomplete
        ],
        "formal_set": formal_signing_set(),
        "shadow_tickets": shadow_tickets,
        "shadow_pending": shadow_pending,
        "archived_count": archived,
        "balanced": recon["balanced"],
        "reconcile": recon,
    }


def chain_board() -> dict[str, Any]:
    snap = signing_snapshot()
    return {
        "title": "报告签发放行板",
        "chain": "报告签发 → 龄期台账 → 强度评定 → 抗压破型 → 同条件养护",
        "complete_count": snap["complete_count"],
        "incomplete_count": len(snap["incomplete"]),
        "shadow_pending": snap["shadow_pending"],
        "archived_count": snap["archived_count"],
        "balanced": snap["balanced"],
        "incomplete": snap["incomplete"],
    }
