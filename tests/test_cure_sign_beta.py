# -*- coding: utf-8 -*-
"""乙路径（Beta）验收：签发意图进旁路账册、双写两轨影子签票；正式 reports 零改。

- 意图/影子两轨落 `sign_shadow_ledger`，正式 report_issue 与正式集合不变；
- 升正后正式落签章+码包+摘要，核验改读「码包摘要齐套集合」且能对上摘要；
- 无摘要/缺码包的空签沉只读归档；
- 失败测乙：ages 挂签灯不得把「无摘要签 / 半修只插签章」刷成可外发假绿；
  reports_svc、ages_svc、cure_gate 三处判定必须同源齐套，禁止单点救齐。

运行：`python3 -m pytest tests/test_cure_sign_beta.py -q`
"""
from __future__ import annotations

import json

import pytest


def _intent(**over):
    body = {
        "report_no": "REPO-B1",
        "age_no": "AGE-B1",
        "doc_code": "DOC-B1",
        "summary_text": "乙轨意图摘要 REPO-B1：同条件养护与龄期评定齐套，影子签票待升正。",
    }
    body.update(over)
    return body


def test_beta_intent_dual_track_shadow_and_formal_zero_change(lab):
    """乙路径第一步：旁路账册双写两轨，正式 reports 零改。"""
    from services import reports_svc

    lab.make_chain(grade_no="GRAD-B1", age_no="AGE-B1")
    before = lab.counts()

    r = reports_svc.sign_intent(_intent(), actor="dispatcher")

    assert r["ok"] is True
    assert r["formal_changed"] is False
    ticket = r["ticket_no"]
    tracks = {t["track"]: t for t in r["tracks"]}
    assert set(tracks) == {"intent", "shadow"}
    assert tracks["intent"]["ticket_no"] == ticket
    assert tracks["shadow"]["ticket_no"] == ticket
    assert tracks["intent"]["status"] in {"意图待升正", "待升正"}
    assert tracks["shadow"]["status"] in {"影子签票", "待升正"}
    # 影子轨必须携带影子签章值与摘要值（双写两轨的「签票」内容）
    assert tracks["shadow"]["seal_hash"]
    assert tracks["shadow"]["summary_digest"]
    assert tracks["shadow"]["ready"] == 1

    after = lab.counts()
    assert after["report_issue"] == before["report_issue"], "乙路径不得写正式 reports"
    assert after["report_formal_signing"] == before["report_formal_signing"]
    assert after["report_seal"] == before["report_seal"]
    assert after["report_qr_pack"] == before["report_qr_pack"]
    assert after["report_summary"] == before["report_summary"]
    assert after["sign_shadow_ledger"] == before["sign_shadow_ledger"] + 2

    # 正式列表/核验读不到乙轨意图（外发核验读空）
    assert all(r["report_no"] != "REPO-B1" for r in reports_svc.list_items())
    with pytest.raises(ValueError):
        reports_svc.verify_code("REPO-B1")


def test_beta_promote_reads_complete_set_and_verify_matches_summary(lab):
    """升正：齐套集合落正式三写，核验改读码包摘要且摘要对得上；重复升正被拒。"""
    from services import reports_svc

    lab.make_chain(grade_no="GRAD-B2", age_no="AGE-B2")
    r = reports_svc.sign_intent(
        _intent(report_no="REPO-B2", age_no="AGE-B2", doc_code="DOC-B2",
                summary_text="升正摘要 REPO-B2：核验以本正文摘要为准。"),
        actor="dispatcher",
    )
    ticket = r["ticket_no"]

    p = reports_svc.promote_intent(ticket, actor="dispatcher")
    assert p["badge"] == "lit"
    assert p["report"]["status"] in {"已签发", "正式"}
    assert p["pack"]["pack_no"] and p["summary"]["digest"]

    # 两轨均标记已升正并回指正式报告
    with lab.connect() as conn:
        rows = conn.execute(
            "SELECT track, status, promoted_report_no FROM sign_shadow_ledger WHERE ticket_no=?",
            (ticket,),
        ).fetchall()
    assert len(rows) == 2
    assert all(x["status"] == "已升正" for x in rows)
    assert all(x["promoted_report_no"] == "REPO-B2" for x in rows)

    v = reports_svc.verify_code(p["verify_code"])
    assert v["valid"] is True and v["matched"] is True
    assert v["summary"].startswith("升正摘要 REPO-B2")

    recon = reports_svc.reconcile()
    assert recon["balanced"] is True, recon

    # 同一张影子票不得重复升正（双签发防护在乙轨同样成立）
    with pytest.raises(ValueError):
        reports_svc.promote_intent(ticket, actor="dispatcher")


def test_beta_empty_intent_cannot_promote_and_sinks_to_readonly_archive(lab):
    """无摘要的乙轨空签：升正拒绝；归档沉只读账册，归档后核验仍拒。"""
    from services import reports_svc

    lab.make_chain(grade_no="GRAD-B3", age_no="AGE-B3")
    r = reports_svc.sign_intent(
        _intent(report_no="REPO-B3", age_no="AGE-B3", doc_code="DOC-B3", summary_text=""),
        actor="dispatcher",
    )
    ticket = r["ticket_no"]
    shadow = next(t for t in r["tracks"] if t["track"] == "shadow")
    assert shadow["ready"] == 0
    assert not shadow["summary_digest"]

    with pytest.raises(ValueError):
        reports_svc.promote_intent(ticket, actor="dispatcher")

    arc = reports_svc.archive_empty_signs(actor="dispatcher")
    assert arc["count"] >= 1
    refs = {a["source_ref"] for a in arc["archived"]}
    assert ticket in refs or "REPO-B3" in refs

    with lab.connect() as conn:
        rows = conn.execute("SELECT status FROM sign_shadow_ledger WHERE ticket_no=?", (ticket,)).fetchall()
        arc_rows = conn.execute("SELECT COUNT(*) AS c FROM sign_archive").fetchone()["c"]
    assert all(x["status"] == "已归档" for x in rows)
    assert arc_rows >= 1

    # 归档是只读沉账：重复归档不产生重复归档行
    arc2 = reports_svc.archive_empty_signs(actor="dispatcher")
    with lab.connect() as conn:
        arc_rows2 = conn.execute("SELECT COUNT(*) AS c FROM sign_archive").fetchone()["c"]
    assert arc_rows2 == arc_rows


def test_beta_fake_green_ages_lamp_for_summaryless_and_seal_only_signs(lab):
    """失败测乙核心：ages 挂签灯 + reports 齐套判定 + cure_gate 三处同源。

    构造两种坏态：(1) 已签发但无摘要无码包；(2) 半修——只补插签章行，仍不写码包摘要。
    两种情况下挂签灯都必须红、deliverable=False，任何接口都不得给可外发假绿。
    """
    from services import reports_svc, ages_svc, cure_gate

    lab.make_chain(grade_no="GRAD-B4", age_no="AGE-B4")
    created = reports_svc.create_item(
        {"report_no": "REPO-B4", "age_no": "AGE-B4", "doc_code": "DOC-B4", "status": "草稿",
         "note": "无摘要签"},
        "dispatcher",
    )
    reports_svc.update_status(created["id"], "已签发", "dispatcher")

    lamps = ages_svc.hanging_lamps("AGE-B4")
    lamp = next(x for x in lamps if x["age_no"] == "AGE-B4")
    assert lamp["hanging"] is True
    assert lamp["lamp"] == "red", lamp
    assert lamp["deliverable"] is False
    assert lamp["pack_ready"] is False and lamp["summary_ready"] is False

    # HTTP 挂签灯接口同样不得假绿
    token = lab.login()
    st, body, *_ = lab.http("GET", "/api/ages/hanging?age_no=AGE-B4", token=token)
    assert st == 200, body
    data = json.loads(body)
    hl = next(x for x in data["items"] if x["age_no"] == "AGE-B4")
    assert hl["lamp"] == "red" and hl["deliverable"] is False

    # 半修：只插签章（seal），不写码包/摘要 —— 乙红必须仍在
    with lab.connect() as conn:
        ts = reports_svc.now_iso() if hasattr(reports_svc, "now_iso") else None
        from db import now_iso
        ts = now_iso()
        conn.execute(
            "INSERT INTO report_seal(seal_no, report_no, age_no, grade_no, seal_hash, status, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            ("SEAL-B4-HALF", "REPO-B4", "AGE-B4", "GRAD-B4", "shadow-half-hash", "已签章",
             "dispatcher", ts, ts),
        )
        conn.commit()

    lamps2 = ages_svc.hanging_lamps("AGE-B4")
    lamp2 = next(x for x in lamps2 if x["age_no"] == "AGE-B4")
    assert lamp2["lamp"] == "red", lamp2
    assert lamp2["deliverable"] is False
    assert lamp2["seal_ready"] is True and lamp2["pack_ready"] is False and lamp2["summary_ready"] is False

    snap = cure_gate.snapshot()
    assert any(x["report_no"] == "REPO-B4" for x in snap["signing"]["incomplete"])
    assert snap["signing"]["complete_count"] == 0

    # 对照：真正齐套的甲路径签发，挂签灯必须绿
    lab.make_chain(grade_no="GRAD-B5", age_no="AGE-B5")
    reports_svc.sign_report(
        {"report_no": "REPO-B5", "age_no": "AGE-B5", "doc_code": "DOC-B5",
         "summary_text": "对照齐套摘要 REPO-B5。"},
        actor="dispatcher",
    )
    good = next(x for x in ages_svc.hanging_lamps("AGE-B5") if x["age_no"] == "AGE-B5")
    assert good["lamp"] == "green" and good["deliverable"] is True


def test_beta_http_intent_and_promote_routes(lab):
    """乙路径 HTTP 路由：意图进旁路、升正、归档、对账均可经 http_core 走通。"""
    from services import reports_svc

    lab.make_chain(grade_no="GRAD-B6", age_no="AGE-B6")
    token = lab.login()

    st, body, *_ = lab.http("POST", "/api/reports/intent", _intent(
        report_no="REPO-B6", age_no="AGE-B6", doc_code="DOC-B6",
        summary_text="HTTP 乙轨摘要 REPO-B6。"), token=token)
    assert st == 200, body
    ticket = json.loads(body)["ticket_no"]

    st, body, *_ = lab.http("POST", "/api/reports/promote", {"ticket_no": ticket}, token=token)
    assert st == 200, body
    promoted = json.loads(body)
    assert promoted["item"]["report_no"] == "REPO-B6"

    st, body, *_ = lab.http("GET", f"/api/reports/verify?code={promoted['verify_code']}", token=token)
    assert st == 200 and json.loads(body)["matched"] is True

    st, body, *_ = lab.http("GET", "/api/reports/reconcile", token=token)
    assert st == 200, body
    assert json.loads(body)["balanced"] is True

    # observer 不得写乙轨
    obs = lab.login("observer", "conccure")
    st, _, *_ = lab.http("POST", "/api/reports/intent", _intent(report_no="REPO-B6O"), token=obs)
    assert st == 403
