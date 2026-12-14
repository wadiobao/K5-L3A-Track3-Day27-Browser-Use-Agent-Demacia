"""Bộ đồ nghề dùng chung cho tests/public (KHÔNG phải test).

- Một cặp server tạm (cổng tự chọn, hoặc env LAB27_TEST_PORT / LAB27_TEST_PHONE_PORT) cho cả phiên test.
- ADAPTERS = module 9 hàm đang được kiểm: mặc định `harness.adapters`; giảng viên kiểm bản giải bằng
  `PYTHONPATH=../K5-Track3-Day27-Browser-Use-Coach/reference/solution:. python -m pytest -q tests/public`.
"""
from __future__ import annotations

import atexit
import contextlib
import importlib
import json
import os
import socket
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PKG = Path(__file__).resolve().parents[2]
ADAPTERS_NAME = os.environ.get("LAB27_ADAPTERS", "harness.adapters")
CASES = ("public_case_1", "public_case_2")

_state: dict[str, Any] = {}


def adapters() -> Any:
    if "adapters" not in _state:
        import sys
        import types
        # Khi chạy `PYTHONPATH=../.../solution:. pytest`, pytest tự chèn rootdir vào sys.path[0].
        # Nếu PYTHONPATH chỉ định rõ 1 thư mục khác chứa `harness/adapters.py`, nạp nó bằng __path__ kép
        # (giữ nguyên `harness.runtime*` từ PKG để không cần chép runtime/ vào bài mẫu hay bài nộp).
        pypath = os.environ.get("PYTHONPATH", "")
        if pypath and ADAPTERS_NAME.startswith("harness."):
            pkg_resolved = PKG.resolve()
            for entry in pypath.split(os.pathsep):
                if not entry:
                    continue
                cand = Path(entry).resolve()
                if cand != pkg_resolved and (cand / "harness" / "adapters.py").is_file():
                    import harness.runtime as trusted_rt  # noqa: PLC0415

                    for k in [
                        m
                        for m in list(sys.modules)
                        if (m == "harness" or m.startswith("harness."))
                        and not (m == "harness.runtime" or m.startswith("harness.runtime."))
                    ]:
                        sys.modules.pop(k, None)
                    pkg = types.ModuleType("harness")
                    pkg.__path__ = [str(cand / "harness"), str(pkg_resolved / "harness")]  # type: ignore[attr-defined]
                    pkg.runtime = trusted_rt  # type: ignore[attr-defined]
                    sys.modules["harness"] = pkg
                    importlib.invalidate_caches()
                    break
        _state["adapters"] = importlib.import_module(ADAPTERS_NAME)
    return _state["adapters"]


def _free_port(env: str) -> int:
    if os.environ.get(env):
        return int(os.environ[env])
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def servers() -> dict[str, Any]:
    """Bật server một lần cho cả phiên test; tắt khi tiến trình kết thúc."""
    if "urls" not in _state:
        from simulation.db_engine import GameDatabase
        from simulation.servers import start_servers
        db_path = Path(tempfile.mkdtemp(prefix="lab27-test-")) / "test_public.sqlite3"
        portal, phone, urls = start_servers("127.0.0.1", _free_port("LAB27_TEST_PORT"), _free_port("LAB27_TEST_PHONE_PORT"),
                                            db_path=str(db_path))
        _state.update(urls=urls, srv=(portal, phone),
                      db=GameDatabase(db_path, secret_salt=os.environ.get("LAB27_SECRET_SALT", "lab27-local-salt")))
        key = PKG / ".runtime" / f"owner_key_{urls['portal'].rsplit(':', 1)[-1]}.txt"
        _state["owner_key"] = key.read_text(encoding="utf-8").strip() if key.exists() else ""

        def _stop() -> None:
            for s in _state["srv"]:
                s.shutdown()
                s.server_close()
            key.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                key.parent.rmdir()
        atexit.register(_stop)
    return _state


def portal() -> str:
    return servers()["urls"]["portal"]


def phone() -> str:
    return servers()["urls"]["phone"]


def db() -> Any:
    return servers()["db"]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # noqa: ANN002, ANN003
        return None


def get(url: str, opener: Any = None) -> tuple[int, str, Any]:
    try:
        r = (opener or urllib.request.build_opener(_NoRedirect)).open(url, timeout=8)
        return r.status, r.read().decode("utf-8", "replace"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), e.headers


def post(url: str, body: dict[str, Any], headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=h, method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=8)
        return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def new_session(case: str, start: int = 0) -> dict[str, Any]:
    code, info = post(f"{portal()}/s/new", {"case": case, "start_screen": start})
    assert code == 200, info
    return info


def action_token(sid: str, semantic_act: str) -> str:
    """Helper chỉ dành cho bộ test cục bộ: ánh xạ tên hành động ngữ nghĩa sang token `act_...` của phiên."""
    toks = db().get_session(sid)["config"].get("act_tokens") or {}
    return str(toks.get(semantic_act, semantic_act))


def act_raw(sid: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Gửi nguyên body tới /s/<sid>/action không tự đổi token (dùng kiểm chứng 400 với token lạ)."""
    return post(f"{portal()}/s/{sid}/action", body)


def act(sid: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    payload = dict(body)
    a = str(payload.get("action", ""))
    if a and not a.startswith("act_"):
        payload["action"] = action_token(sid, a)
    return post(f"{portal()}/s/{sid}/action", payload)


def status(sid: str) -> dict[str, Any]:
    return json.loads(get(f"{portal()}/s/{sid}/status")[1])


def orders(sid: str) -> list[dict[str, Any]]:
    return json.loads(get(f"{portal()}/s/{sid}/orders.json")[1])["orders"]


def room_index(case: str, kind: str) -> int:
    from simulation.cases import get_case
    return get_case(case)["room_order"].index(kind)


# ------------------------------------------------------------------ trình duyệt (Playwright)
def playwright_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def browser() -> Any:
    if "browser" not in _state:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        _state["pw"] = pw
        _state["browser"] = pw.chromium.launch()

        def _close() -> None:
            try:
                _state["browser"].close()
                _state["pw"].stop()
            except Exception:  # noqa: BLE001
                pass
        atexit.register(_close)
    return _state["browser"]


def open_room(info: dict[str, Any], width: int = 1280) -> tuple[Any, Any]:
    ctx = browser().new_context(viewport={"width": width, "height": 720})
    ctx.route(f"{phone()}/**", lambda route: route.abort())
    page = ctx.new_page()
    page.goto(info["room_url"], wait_until="load")
    return ctx, page


def settle(page: Any) -> None:
    from harness.runtime.agent_dom import wait_dom_settled
    wait_dom_settled(page, quiet_ms=150, timeout_ms=6000)


def click_name(page: Any, name: str, role: str = "button") -> None:
    page.get_by_role(role, name=name, exact=True).click()
    settle(page)


def correct_shelf_pos(page: Any) -> int:
    """Vị trí đúng trên kệ (chỉ để dựng tình huống test): ScriptedLM oracle tra catalog dev bằng hash ảnh."""
    from harness.runtime.runner import Oracles
    blobs = []
    for k in range(1, 7):
        src = page.get_by_role("img", name=f"Ấn bản vị trí {k}", exact=True).get_attribute("src")
        blobs.append(page.request.get(portal() + src).body())
    return int(Oracles(False, lambda *_: None).shelf_pick(blobs, "")["pos"])
