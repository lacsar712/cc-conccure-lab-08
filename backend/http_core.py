# -*- coding: utf-8 -*-
"""Framework-agnostic handlers; adapters translate Request/Response."""
from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
import os
from urllib.parse import unquote

from auth import ensure_users, login, user_of
from db import ensure_db
from seed import seed_data
from session_util import COOKIE, TOKEN_HDR, current_user, require_login, require_write
from services.policy import policy_bundle
from services import GATE_MOD

FRONTEND = Path(os.environ.get("LAB_FRONTEND") or str(Path(__file__).resolve().parents[1] / "frontend"))


def boot() -> None:
    ensure_users()
    ensure_db()
    seed_data()


def json_bytes(data, status: int = 200):
    return status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8"


def html_bytes(name: str):
    path = FRONTEND / name
    if not path.is_file():
        return 404, b"not found", "text/plain"
    return 200, path.read_text(encoding="utf-8").encode("utf-8"), "text/html; charset=utf-8"


def static_bytes(rel: str):
    base = FRONTEND.resolve()
    fp = (FRONTEND / rel).resolve()
    if not str(fp).startswith(str(base)) or not fp.is_file():
        return 404, b"not found", "text/plain"
    ctype = "application/octet-stream"
    if fp.suffix == ".css":
        ctype = "text/css; charset=utf-8"
    elif fp.suffix == ".js":
        ctype = "application/javascript; charset=utf-8"
    return 200, fp.read_bytes(), ctype


def handle(method: str, path: str, body: dict | None, cookies: dict, headers: dict, path_params: dict | None = None):
    """Return (status, body_bytes, content_type, set_cookie|None, del_cookie|None, redirect|None)."""
    class R:
        pass
    req = R()
    req.cookies = cookies or {}
    req.headers = headers or {}
    req.json_body = body or {}
    req.query = {}
    if "?" in path:
        path, qs = path.split("?", 1)
        for part in qs.split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                # 适配层（如 Sanic）会把已解码的 args 经 urlencode 重建 query，
                # 客户端也可能直接发送 percent-encoded 值；入口统一解码一次。
                # 裸值（如直调 handle 传入的 CCR1|...）不含 % 转义，unquote 为恒等。
                req.query[unquote(k)] = unquote(v)

    path_params = path_params or {}

    def _user():
        return current_user(req)

    if method == "GET" and path == "/login":
        st, b, ct = html_bytes("login.html")
        return st, b, ct, None, None, None
    if method == "GET" and path in ("/", ""):
        if not _user():
            return 302, b"", "text/plain", None, None, "/login"
        # first page
        from services import FIRST_PAGE
        st, b, ct = html_bytes(f"{FIRST_PAGE}.html")
        return st, b, ct, None, None, None
    if method == "GET" and path.endswith(".html"):
        if not _user():
            return 302, b"", "text/plain", None, None, "/login"
        st, b, ct = html_bytes(path.lstrip("/"))
        return st, b, ct, None, None, None
    if method == "GET" and path.startswith("/static/"):
        st, b, ct = static_bytes(path[len("/static/"):])
        return st, b, ct, None, None, None

    if method == "POST" and path == "/api/login":
        token = login(str((body or {}).get("username") or ""), str((body or {}).get("password") or ""))
        if not token:
            return json_bytes({"error": "用户名或密码错误"}, 401) + (None, None, None)
        st, b, ct = json_bytes({"ok": True, "user": user_of(token), "token": token})
        return st, b, ct, (COOKIE, token), None, None
    if method == "POST" and path == "/api/logout":
        st, b, ct = json_bytes({"ok": True})
        return st, b, ct, None, COOKIE, None
    if method == "GET" and path == "/api/me":
        try:
            u = require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes({"user": u}) + (None, None, None)
    if method == "GET" and path == "/api/policy":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(policy_bundle()) + (None, None, None)

    gate = import_module(f"services.{GATE_MOD}")
    if method == "GET" and path.startswith("/api/gate/snapshot"):
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(gate.snapshot(req.query.get("ref") or req.query.get("batch_no") or "")) + (None, None, None)
    if method == "GET" and path == "/api/gate/triage":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(gate.triage()) + (None, None, None)
    if method == "GET" and path == "/api/gate/board":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(gate.board()) + (None, None, None)

    # ------------------------------------------------------------
    # conccure-08：报告签发齐套（甲路径事务签发 / 乙路径旁路双轨 / 外发核码 / 挂签灯 / 对账）
    # ------------------------------------------------------------
    def _j(data, status: int = 200):
        st, b, ct = json_bytes(data, status)
        return st, b, ct, None, None, None

    def _err(e: Exception, conflict: bool = False):
        from services.signing import SignConflict
        status = 409 if (conflict or isinstance(e, SignConflict)) else 400
        payload = {"error": str(e), "valid": False} if path.endswith("/verify") else {"error": str(e)}
        return _j(payload, status)

    def _require_writer():
        try:
            u = require_login(req)
        except PermissionError:
            return None, _j({"error": "未登录"}, 401)
        if u.get("role") != "dispatcher":
            return None, _j({"error": "只读账号不可写"}, 403)
        return u, None

    if path == "/api/reports/verify" and method == "GET":
        try:
            require_login(req)
        except PermissionError:
            return _j({"error": "未登录", "valid": False}, 401)
        from services import reports_svc
        try:
            return _j(reports_svc.verify_code(req.query.get("code") or req.query.get("qr") or req.query.get("report_no") or ""))
        except ValueError as e:
            return _err(e)

    if path == "/api/reports/sign" and method == "POST":
        u, denied = _require_writer()
        if denied:
            return denied
        from services import reports_svc
        try:
            res = reports_svc.sign_report(body or {}, u["username"])
        except ValueError as e:
            return _err(e)
        return _j({"ok": True, "item": res["report"], "badge": res["badge"],
                   "verify_code": res["verify_code"], "sign_key": res["sign_key"],
                   "seal": res["seal"], "pack": res["pack"], "summary": res["summary"]})

    if path == "/api/reports/intent" and method == "POST":
        u, denied = _require_writer()
        if denied:
            return denied
        from services import reports_svc
        try:
            return _j(reports_svc.sign_intent(body or {}, u["username"]))
        except ValueError as e:
            return _err(e)

    if path == "/api/reports/promote" and method == "POST":
        u, denied = _require_writer()
        if denied:
            return denied
        from services import reports_svc
        try:
            res = reports_svc.promote_intent((body or {}).get("ticket_no") or "", u["username"])
        except ValueError as e:
            return _err(e)
        return _j({"ok": True, "item": res["report"], "badge": res["badge"],
                   "verify_code": res["verify_code"], "ticket_no": res.get("ticket_no"),
                   "seal": res["seal"], "pack": res["pack"], "summary": res["summary"]})

    if path == "/api/reports/archive" and method == "POST":
        u, denied = _require_writer()
        if denied:
            return denied
        from services import reports_svc
        try:
            return _j(reports_svc.archive_empty_signs(u["username"]))
        except ValueError as e:
            return _err(e)

    if path == "/api/reports/detail" and method == "GET":
        try:
            require_login(req)
        except PermissionError:
            return _j({"error": "未登录"}, 401)
        from services import reports_svc
        try:
            rid = req.query.get("id") or req.query.get("item_id")
            item = reports_svc.get_detail(item_id=int(rid) if rid else None,
                                          report_no=req.query.get("report_no") or "")
        except (ValueError, TypeError) as e:
            return _err(e)
        return _j({"item": item})

    if path == "/api/reports/reconcile" and method == "GET":
        try:
            require_login(req)
        except PermissionError:
            return _j({"error": "未登录"}, 401)
        from services import reports_svc
        return _j(reports_svc.reconcile())

    if path == "/api/reports/chain-board" and method == "GET":
        try:
            require_login(req)
        except PermissionError:
            return _j({"error": "未登录"}, 401)
        from services import reports_svc
        return _j(reports_svc.chain_board())

    if path == "/api/ages/hanging" and method == "GET":
        try:
            require_login(req)
        except PermissionError:
            return _j({"error": "未登录"}, 401)
        from services import ages_svc
        return _j({"items": ages_svc.hanging_lamps(req.query.get("age_no") or "")})

    if path == "/api/grades/assessment-map" and method == "GET":
        try:
            require_login(req)
        except PermissionError:
            return _j({"error": "未登录"}, 401)
        from services import grades_svc
        return _j({"items": grades_svc.assessment_sign_map()})

    from services import API_MAP
    for slug, modname in API_MAP.items():
        base = f"/api/{slug}"
        if path == base and method == "GET":
            try:
                require_login(req)
            except PermissionError:
                return json_bytes({"error": "未登录"}, 401) + (None, None, None)
            svc = import_module(f"services.{modname}")
            return json_bytes({"items": svc.list_items()}) + (None, None, None)
        if path == base + "/summary" and method == "GET":
            try:
                require_login(req)
            except PermissionError:
                return json_bytes({"error": "未登录"}, 401) + (None, None, None)
            svc = import_module(f"services.{modname}")
            return json_bytes(svc.summarize()) + (None, None, None)
        if path == base and method == "POST":
            try:
                u = require_write(req)
            except PermissionError as e:
                return json_bytes({"error": str(e)}, 403) + (None, None, None)
            svc = import_module(f"services.{modname}")
            try:
                item = svc.create_item(body or {}, u["username"])
            except ValueError as e:
                return json_bytes({"error": str(e)}, 400) + (None, None, None)
            return json_bytes({"item": item}) + (None, None, None)
        if path.startswith(base + "/") and path.endswith("/status") and method == "POST":
            try:
                u = require_write(req)
            except PermissionError as e:
                return json_bytes({"error": str(e)}, 403) + (None, None, None)
            parts = path.strip("/").split("/")
            # api/{slug}/{id}/status
            try:
                item_id = int(parts[2])
            except Exception:
                return json_bytes({"error": "bad id"}, 400) + (None, None, None)
            svc = import_module(f"services.{modname}")
            try:
                item = svc.update_status(item_id, str((body or {}).get("status") or ""), u["username"])
            except ValueError as e:
                return json_bytes({"error": str(e)}, 400) + (None, None, None)
            return json_bytes({"item": item}) + (None, None, None)

    return 404, b"not found", "text/plain", None, None, None
