# -*- coding: utf-8 -*-
"""甲路径（Alpha）验收：签发落账同一事务落下签章 + 码包 + 正文摘要。

钉死的故障形态：
- 正常齐套签发：正式集合 + 签章 + 码包 + 摘要 同事务落库，核验能对上摘要；
- 缺码包或缺摘要：整笔回滚，签章不得进正式集合（正式计数不增、无残行）；
- 历史半修态「签章在而码包空」：签发列表/详情/外发核验/联读门闩同拒，不允许假绿。

运行：`python3 -m pytest tests/test_cure_sign_alpha.py -q`
"""
from __future__ import annotations

import pytest


def _sign_payload(**over):
    body = {
        "report_no": "REPO-A1",
        "age_no": "AGE-A1",
        "doc_code": "DOC-A1",
        "summary_text": "C30 混凝土试块报告 REPO-A1：龄期 28d，强度评定 GRAD-A1 为 32.5MPa，正文摘要齐套。",
    }
    body.update(over)
    return body


def test_alpha_happy_path_triple_write_and_verify_matches(lab):
    """齐套签发：签章/码包/摘要/正式集合一次落齐，核验回读摘要且摘要值对得上。"""
    from services import reports_svc

    lab.make_chain(grade_no="GRAD-A1", age_no="AGE-A1")
    before = lab.counts()

    res = reports_svc.sign_report(_sign_payload(), actor="dispatcher")

    assert res["badge"] == "lit", "码包与摘要齐套时签章徽必须亮"
    report = res["report"]
    assert report["status"] in {"已签发", "正式"}, report["status"]
    assert res["seal"]["seal_hash"], "必须落下签章记录"
    pack = res["pack"]
    summary = res["summary"]
    assert pack["pack_no"] and pack["qr_code"] and pack["pack_hash"]
    assert summary["body_text"] and summary["digest"]
    assert summary["body_text"] == _sign_payload()["summary_text"]

    after = lab.counts()
    assert after["report_issue"] == before["report_issue"] + 1
    assert after["report_seal"] == before["report_seal"] + 1
    assert after["report_qr_pack"] == before["report_qr_pack"] + 1
    assert after["report_summary"] == before["report_summary"] + 1
    assert after["report_formal_signing"] == before["report_formal_signing"] + 1

    # 核验码（二维码包）能读回，且码包内摘要值与正文摘要一致
    v = reports_svc.verify_code(res["verify_code"])
    assert v["valid"] is True
    assert v["report_no"] == "REPO-A1"
    assert v["summary"] == summary["body_text"]
    assert v["digest"] == summary["digest"]
    assert v["matched"] is True

    # 用报告号（外发员手上的报告）同样能核
    v2 = reports_svc.verify_code("REPO-A1")
    assert v2["valid"] is True and v2["matched"] is True

    # 列表行带齐套灯；详情可读且齐套
    rows = reports_svc.list_items()
    row = next(r for r in rows if r["report_no"] == "REPO-A1")
    assert row["deliverable"] is True
    assert row["lamp"] == "green"
    assert row["pack_ready"] is True and row["summary_ready"] is True
    detail = reports_svc.get_detail(report_no="REPO-A1")
    assert detail["complete"] is True

    recon = reports_svc.reconcile()
    assert recon["balanced"] is True, recon


def test_alpha_missing_pack_rolls_back_whole_transaction(lab, monkeypatch):
    """码包生成失败/为空：整笔回滚——签章、摘要、正式集合都不得残留。"""
    from services import reports_svc
    from services import signing

    lab.make_chain(grade_no="GRAD-A2", age_no="AGE-A2")
    before = lab.counts()

    def _empty_pack(*a, **k):
        return {}

    monkeypatch.setattr(signing, "build_pack", _empty_pack)

    with pytest.raises(Exception):  # SignIncomplete / ValueError 均应整笔拒绝
        reports_svc.sign_report(_sign_payload(report_no="REPO-A2", age_no="AGE-A2", doc_code="DOC-A2"),
                                actor="dispatcher")

    after = lab.counts()
    assert after["report_issue"] == before["report_issue"], "码包缺失败时报告行不得落库"
    assert after["report_seal"] == before["report_seal"]
    assert after["report_qr_pack"] == before["report_qr_pack"]
    assert after["report_summary"] == before["report_summary"]
    assert after["report_formal_signing"] == before["report_formal_signing"]
    assert reports_svc.list_items() == [] or all(r["report_no"] != "REPO-A2" for r in reports_svc.list_items())


def test_alpha_missing_summary_rolls_back_whole_transaction(lab, monkeypatch):
    """正文摘要为空：整笔回滚，签章不得进正式集合（签章正式不增）。"""
    from services import reports_svc
    from services import signing

    lab.make_chain(grade_no="GRAD-A3", age_no="AGE-A3")
    before = lab.counts()

    def _empty_summary(*a, **k):
        return {"summary_no": "", "body_text": "", "digest": ""}

    monkeypatch.setattr(signing, "build_summary", _empty_summary)

    with pytest.raises(Exception):
        reports_svc.sign_report(_sign_payload(report_no="REPO-A3", age_no="AGE-A3", doc_code="DOC-A3"),
                                actor="dispatcher")

    after = lab.counts()
    for table in ("report_issue", "report_seal", "report_qr_pack", "report_summary", "report_formal_signing"):
        assert after[table] == before[table], f"缺摘要回滚后 {table} 不应增"


def test_alpha_legacy_seal_present_but_pack_empty_is_rejected_everywhere(lab):
    """失败测甲：旧路径只把 report_issue 置为已签发（签章在），码包/摘要全空。

    签发列表必须标红不可外发、详情拒、外发核验接口拒、龄期挂签灯红、联读门闩报缺套。
    """
    from services import reports_svc, ages_svc, cure_gate

    lab.make_chain(grade_no="GRAD-A4", age_no="AGE-A4")

    # 复现线上缺陷路径：通用写入口建草稿，再走状态口亮「已签发」签章
    created = reports_svc.create_item(
        {"report_no": "REPO-A4", "age_no": "AGE-A4", "doc_code": "DOC-A4", "status": "草稿",
         "note": "历史半修态：只插签章不写码包摘要"},
        "dispatcher",
    )
    reports_svc.update_status(created["id"], "已签发", "dispatcher")

    # 1) 外发核验直接拒（码包与摘要都空）
    with pytest.raises(ValueError):
        reports_svc.verify_code("REPO-A4")

    # 2) 详情同拒
    with pytest.raises(ValueError):
        reports_svc.get_detail(report_no="REPO-A4")

    # 3) 列表不把它当可外发正式签
    row = next(r for r in reports_svc.list_items() if r["report_no"] == "REPO-A4")
    assert row["deliverable"] is False
    assert row["lamp"] == "red"
    assert not row["pack_ready"] and not row["summary_ready"]

    # 4) 龄期台账挂签灯：有挂签但缺套 → 红，绝不能假绿
    lamps = ages_svc.hanging_lamps("AGE-A4")
    lamp = next(x for x in lamps if x["age_no"] == "AGE-A4")
    assert lamp["hanging"] is True
    assert lamp["lamp"] == "red"
    assert lamp["deliverable"] is False
    assert lamp["reasons"]

    # 5) cure_gate 联读/分诊必须把该空签钉成阻断，而不是因 report_issue 有行就 ok
    snap = cure_gate.snapshot()
    signing = snap["signing"]
    assert any(x["report_no"] == "REPO-A4" for x in signing["incomplete"])
    sign_check = next(c for c in snap["readiness"]["checks"] if c["title"] == "reports_sign")
    assert sign_check["ok"] is False
    tri = cure_gate.triage()
    assert any(i["ref"] == "REPO-A4" for i in tri["items"])


def test_alpha_http_sign_verify_and_pages_are_wired(lab):
    """HTTP 链路：登录 → 签发 → 核验；五个页面与外发核验附页均可取且含新挂件。"""
    from services import reports_svc  # noqa: F401  (确保服务可导入)

    lab.make_chain(grade_no="GRAD-A5", age_no="AGE-A5")
    token = lab.login()

    st, body, ct, set_c, del_c, redir = lab.http(
        "POST", "/api/reports/sign",
        _sign_payload(report_no="REPO-A5", age_no="AGE-A5", doc_code="DOC-A5",
                      summary_text="HTTP 链路摘要 REPO-A5。"),
        token=token,
    )
    assert st == 200, body
    import json
    data = json.loads(body)
    assert data["item"]["report_no"] == "REPO-A5"
    code = data["verify_code"]

    st, body, _, *_ = lab.http("GET", f"/api/reports/verify?code={code}", token=token)
    assert st == 200, body
    v = json.loads(body)
    assert v["valid"] is True and v["matched"] is True

    # 无会话核验/签发被拦
    st, _, _, *_ = lab.http("GET", f"/api/reports/verify?code={code}")
    assert st == 401
    st, body, _, *_ = lab.http("POST", "/api/reports/sign", _sign_payload(report_no="REPO-X"), )
    assert st == 401

    # 旧半修态经 HTTP 核验直接拒（400 业务拒绝）
    lab.make_chain(grade_no="GRAD-A5B", age_no="AGE-A5B")
    created = reports_svc.create_item(
        {"report_no": "REPO-A5BAD", "age_no": "AGE-A5B", "doc_code": "DOC-A5B", "status": "草稿"},
        "dispatcher",
    )
    reports_svc.update_status(created["id"], "已签发", "dispatcher")
    st, body, _, *_ = lab.http("GET", "/api/reports/verify?code=REPO-A5BAD", token=token)
    assert st == 400, body
    assert json.loads(body).get("valid") is False

    # 五页 + 外发核验附页 HTML 可登录访问且带新结构
    for page in ("reports.html", "ages.html", "grades.html", "breaks.html", "fields.html", "verify.html"):
        st, body, ct, *_ = lab.http("GET", f"/{page}", token=token)
        assert st == 200, (page, st)
        text = body.decode("utf-8")
        assert "text/html" in ct
        if page == "reports.html":
            assert "seal-badge" in text and "btn-sign" in text
        if page == "verify.html":
            assert "verify-code" in text


def test_alpha_observer_cannot_sign(lab):
    """只读账号不能触发正式签发写口。"""
    lab.make_chain(grade_no="GRAD-A6", age_no="AGE-A6")
    token = lab.login("observer", "conccure")
    st, body, *_ = lab.http("POST", "/api/reports/sign",
                            _sign_payload(report_no="REPO-A6", age_no="AGE-A6"), token=token)
    assert st == 403, body


def test_alpha_percent_encoded_verify_code_is_decoded_at_http_boundary(lab):
    """真实 Sanic 适配层把 request.args 经 urlencode 重建 query，CCR1 码里的 `|`
    在到达 handle 时是 %7C；http_core 入口必须统一 percent-decode，
    否则浏览器外发核验与并发脚本的编码请求都会被判“核验码不存在”。"""
    import json
    from urllib.parse import quote

    lab.make_chain(grade_no="GRAD-A7", age_no="AGE-A7")
    token = lab.login()
    st, body, *_ = lab.http(
        "POST", "/api/reports/sign",
        _sign_payload(report_no="REPO-A7", age_no="AGE-A7", doc_code="DOC-A7",
                     summary_text="编码边界回归摘要 REPO-A7。"),
        token=token,
    )
    assert st == 200, body
    code = json.loads(body)["verify_code"]
    assert code.startswith("CCR1|")

    st, body, _, *_ = lab.http("GET", f"/api/reports/verify?code={quote(code)}", token=token)
    assert st == 200, body
    v = json.loads(body)
    assert v["valid"] is True and v["matched"] is True
    assert v["report_no"] == "REPO-A7"
