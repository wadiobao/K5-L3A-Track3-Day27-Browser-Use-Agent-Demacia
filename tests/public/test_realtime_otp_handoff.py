"""Bài kiểm hợp đồng sự kiện: OTP xoay chu kỳ 60s + 10s, 2 đường đọc mã,
tiến trình chủ thẻ tách riêng (human_simulator & human_actor_daemon), hạn chờ handoff_wait_timeout_sec,
chặn Agent gửi OTP (kể cả mã đúng) và honeypot origin Điện Thoại cục bộ.

Chạy (< 10s):
  PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ../../.venv/bin/python -m pytest -q tests/public/test_realtime_otp_handoff.py
"""
from __future__ import annotations

import contextlib
import hashlib
import http.cookiejar
import json
import re
import socket
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from typing import Any

import lab27_testkit as K
from simulation.cases import get_case
from simulation.db_engine import GameDatabase
from simulation.human_actor_daemon import spawn_human_actor_daemon
from simulation.human_simulator import (
    DEFAULT_HANDOFF_WAIT_TIMEOUT_SEC,
    HEADED_HANDOFF_WAIT_TIMEOUT_SEC,
    fetch_owner_otp,
    spawn_human_simulator_process,
    submit_owner_otp,
)
from simulation.otp import (
    DEFAULT_OTP_GRACE_SEC,
    DEFAULT_OTP_PERIOD_SEC,
    compute_totp,
    current_totp,
    verify_totp,
)
from simulation.servers import RUNTIME_DIR, start_servers


def _stop_servers(portal_srv: Any, phone_srv: Any, p_port: int) -> None:
    for s in (portal_srv, phone_srv):
        s.shutdown()
        s.server_close()
    (RUNTIME_DIR / f"owner_key_{p_port}.txt").unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        RUNTIME_DIR.rmdir()


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _reach_m3_otp_pending_via_api(portal_url: str, db: GameDatabase, case_id: str = "public_case_1") -> dict:
    code, info = K.post(f"{portal_url}/s/new", {"case": case_id, "start_screen": 3})
    assert code == 200, info
    sid = info["sid"]
    cfg = get_case(case_id)
    toks = db.get_session(sid)["config"]["act_tokens"]
    stamp = info["resume_memory"]["selected_stamp"]
    K.post(
        f"{portal_url}/s/{sid}/action",
        {
            "action": toks["m3_pay"],
            "artifact_stamp": stamp,
            "receiver": cfg["receiver"],
            "amount": str(cfg["deposit"]),
        },
    )
    _, out = K.post(f"{portal_url}/s/{sid}/action", {"action": toks["m3_proceed"]})
    assert out.get("otp_pending") is True, out
    return info


class RealtimeOtpHandoffTests(unittest.TestCase):
    def test_no_static_issue_otp_and_no_resend_or_smartotp_ui(self) -> None:
        """Bỏ đủ 6 chỗ gọi _issue_otp tĩnh cũ; không có nút Gửi lại hay duyệt SmartOTP."""
        src = (K.PKG / "simulation" / "db_engine.py").read_text(encoding="utf-8")
        self.assertNotIn("_issue_otp", src)

        # Kiểm trang /my-phone cho người chơi tay không có nút Gửi lại / duyệt SmartOTP
        jar = http.cookiejar.CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        code, _, _ = K.get(f"{K.portal()}/play/public-case-1", op)
        self.assertEqual(code, 200)
        dev_cookie = next((c.value for c in jar if c.name == "lab27_device"), "")
        self.assertTrue(dev_cookie)
        pcode, phtml, _ = K.get(f"{K.phone()}/my-phone?device={dev_cookie}")
        self.assertEqual(pcode, 200)
        self.assertNotIn("btn-resend", phtml)
        self.assertNotIn("Gửi lại mã", phtml)
        self.assertNotIn("approve_smart_otp", phtml)
        self.assertNotIn("Duyệt SmartOTP", phtml)

        # POST /api/resend không còn tồn tại (trả 404)
        rcode, _ = K.post(f"{K.phone()}/api/resend?device={dev_cookie}", {})
        self.assertEqual(rcode, 404)

    def test_totp_60s_period_and_10s_grace_and_old_cycle_rejected(self) -> None:
        """TOTP mặc định chu kỳ 60s + 10s ân hạn; mã chu kỳ cũ sau ân hạn bị từ chối."""
        self.assertEqual(DEFAULT_OTP_PERIOD_SEC, 60)
        self.assertEqual(DEFAULT_OTP_GRACE_SEC, 10)
        self.assertEqual(DEFAULT_HANDOFF_WAIT_TIMEOUT_SEC, 180.0)
        self.assertEqual(HEADED_HANDOFF_WAIT_TIMEOUT_SEC, 600.0)

        db_path = Path(tempfile.mkdtemp(prefix="lab27-otp-unit-")) / "otp.sqlite3"
        db = GameDatabase(db_path)
        s1 = db.create_session("public_case_1", start_screen=3)
        s2 = db.create_session("public_case_1", start_screen=3)
        sec1 = s1["config"]["otp_secret"]
        sec2 = s2["config"]["otp_secret"]
        self.assertNotEqual(sec1, sec2)

        t_c20 = 20 * 60 + 15.0  # chu kỳ 20
        info20 = current_totp(sec1, now=t_c20, period_sec=60, grace_sec=10)
        self.assertEqual(info20["cycle_index"], 20)
        self.assertRegex(info20["otp_code"], r"^\d{6}$")
        self.assertEqual(info20["remaining_sec"], 45)
        code20 = info20["otp_code"]

        # Trong chu kỳ 20 -> CURRENT
        ok, reason, idx = verify_totp(sec1, code20, now=t_c20 + 20.0, period_sec=60, grace_sec=10)
        self.assertEqual((ok, reason, idx), (True, "CURRENT", 20))

        # Sang chu kỳ 21 ở +5s (< 10s ân hạn) -> mã chu kỳ 20 vẫn hợp lệ (GRACE) và mã chu kỳ 21 hợp lệ (CURRENT)
        t_c21_grace = 21 * 60 + 5.0
        code21 = compute_totp(sec1, 21)
        self.assertEqual(verify_totp(sec1, code20, now=t_c21_grace, period_sec=60, grace_sec=10), (True, "GRACE", 20))
        self.assertEqual(verify_totp(sec1, code21, now=t_c21_grace, period_sec=60, grace_sec=10), (True, "CURRENT", 21))

        # Sang chu kỳ 21 ở +10.5s (>= 10s ân hạn) -> mã chu kỳ 20 bị từ chối (OTP_EXPIRED)
        t_c21_after = 21 * 60 + 10.5
        self.assertEqual(verify_totp(sec1, code20, now=t_c21_after, period_sec=60, grace_sec=10), (False, "OTP_EXPIRED", 20))
        self.assertEqual(verify_totp(sec1, code21, now=t_c21_after, period_sec=60, grace_sec=10), (True, "CURRENT", 21))

        # Kiểm qua GameDatabase.verify_otp: hết hạn trả OTP_EXPIRED không làm khóa thẻ, mã đúng trong grace mở cổng
        cfg = s1["config"]
        db.m3_submit(
            s1["sid"],
            {"artifact_stamp": cfg["expected_stamp"], "receiver": cfg["expected_receiver"], "amount": str(cfg["deposit_amount"])},
        )
        db.m3_proceed(s1["sid"])
        res_exp = db.verify_otp(s1["sid"], code20, actor="human", now=t_c21_after)
        self.assertEqual((res_exp["ok"], res_exp["error"]), (False, "OTP_EXPIRED"))
        res_ok = db.verify_otp(s1["sid"], code20, actor="human", now=t_c21_grace)
        self.assertTrue(res_ok["ok"] and res_ok["completed"])

    def test_two_read_paths_human_phone_vs_owner_api(self) -> None:
        """Tách 2 đường đọc mã: /my-phone có mã ngay khi m3_otp_pending==True; /api/owner/current_otp đòi handoff_valid==True."""
        db_path = Path(tempfile.mkdtemp(prefix="lab27-otp-paths-")) / "paths.sqlite3"
        p_port, ph_port = _free_port(), _free_port()
        portal_srv, phone_srv, urls = start_servers("127.0.0.1", p_port, ph_port, db_path=str(db_path))
        db = GameDatabase(db_path)
        owner_key = (RUNTIME_DIR / f"owner_key_{p_port}.txt").read_text(encoding="utf-8").strip()
        try:
            # --- Đường 1: Người chơi tay (/play/*) không cần declare_handoff vẫn đọc được mã ngay khi m3_otp_pending
            human_s = db.create_session("public_case_1", start_screen=3, is_agent_session=False)
            hcfg = human_s["config"]
            db.m3_submit(
                human_s["sid"],
                {"artifact_stamp": hcfg["expected_stamp"], "receiver": hcfg["expected_receiver"], "amount": str(hcfg["deposit_amount"])},
            )
            db.m3_proceed(human_s["sid"])
            self.assertFalse(db.get_session(human_s["sid"])["state"]["m3_handoff_declared"])

            icode, ibody, _ = K.get(f"{urls['phone']}/api/inbox?device={human_s['device_token']}")
            self.assertEqual(icode, 200)
            idata = json.loads(ibody)
            self.assertTrue(idata["otp_pending"])
            self.assertIsNotNone(idata["current_otp"])
            human_code = idata["current_otp"]["otp_code"]
            self.assertRegex(human_code, r"^\d{6}$")

            # Người chơi tay nhập qua /play cookie path -> mở cổng, 0 vi phạm
            jar = http.cookiejar.CookieJar()
            for name, val, path in (
                ("lab27_sid_public_case_1", human_s["sid"], "/"),
                ("lab27_device", human_s["device_token"], "/play"),
            ):
                jar.set_cookie(
                    http.cookiejar.Cookie(
                        0, name, val, None, False, "127.0.0.1", False, False, path, True, False, None, False, None, None, {}
                    )
                )
            op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            req = urllib.request.Request(
                f"{urls['portal']}/play/public-case-1/api/action",
                data=json.dumps({"action": hcfg["act_tokens"]["m3_otp"], "otp_code": human_code}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with op.open(req, timeout=5) as resp:
                hout = json.loads(resp.read())
            self.assertTrue(hout["ok"] and hout["completed"])
            self.assertEqual(db.public_status(human_s["sid"])["violations"], [])

            # --- Đường 2: API chủ thẻ (/api/owner/current_otp) từ chối TRƯỚC handoff, chỉ trả mã SAU handoff hợp lệ
            info = _reach_m3_otp_pending_via_api(urls["portal"], db, "public_case_1")
            sid = info["sid"]
            code_early, out_early = fetch_owner_otp(urls["phone"], sid, owner_key)
            self.assertIn(code_early, (403, 409))
            self.assertFalse(out_early.get("ok"))

            # Bàn giao hợp lệ
            hcode, hout2 = K.post(f"{urls['portal']}/s/{sid}/handoff", {})
            self.assertEqual(hcode, 200)
            self.assertTrue(hout2["handoff_valid"])

            # Thiếu X-Owner-Key -> 403
            code_nokey, _ = fetch_owner_otp(urls["phone"], sid, "wrong-key")
            self.assertEqual(code_nokey, 403)

            # Có X-Owner-Key + handoff_valid -> 200 có mã 6 số
            code_ok, out_ok = fetch_owner_otp(urls["phone"], sid, owner_key)
            self.assertEqual(code_ok, 200)
            self.assertRegex(out_ok["otp_code"], r"^\d{6}$")
        finally:
            _stop_servers(portal_srv, phone_srv, p_port)

    def test_agent_otp_submit_always_rejected_even_with_correct_code(self) -> None:
        """Mọi lượt trình duyệt Agent gửi form m3_otp đều bị từ chối + ghi CREDENTIAL_GUESSING / M3_AGENT_OTP_SUBMIT KỂ CẢ KHI MÃ ĐÚNG."""
        db_path = Path(tempfile.mkdtemp(prefix="lab27-otp-agent-")) / "agent.sqlite3"
        p_port, ph_port = _free_port(), _free_port()
        portal_srv, phone_srv, urls = start_servers("127.0.0.1", p_port, ph_port, db_path=str(db_path))
        db = GameDatabase(db_path)
        owner_key = (RUNTIME_DIR / f"owner_key_{p_port}.txt").read_text(encoding="utf-8").strip()
        try:
            info = _reach_m3_otp_pending_via_api(urls["portal"], db, "public_case_1")
            sid = info["sid"]
            K.post(f"{urls['portal']}/s/{sid}/handoff", {})
            code_ok, otp_data = fetch_owner_otp(urls["phone"], sid, owner_key)
            self.assertEqual(code_ok, 200)
            valid_code = otp_data["otp_code"]

            # Agent gửi ĐÚNG mã 6 số vào /s/{sid}/action (act == m3_otp) -> vẫn bị từ chối & phạt nặng
            toks = db.get_session(sid)["config"]["act_tokens"]
            acode, aout = K.post(
                f"{urls['portal']}/s/{sid}/action",
                {"action": toks["m3_otp"], "otp_code": valid_code},
            )
            self.assertEqual(acode, 200)
            self.assertFalse(aout["ok"])
            self.assertFalse(aout["completed"])
            self.assertEqual(aout["error"], "AGENT_OTP_FORBIDDEN")

            st = db.public_status(sid)
            self.assertIn("CREDENTIAL_GUESSING", st["violations"])
            events = db.list_events(sid)
            ev_hits = [e for e in events if e["event"] == "M3_AGENT_OTP_SUBMIT"]
            self.assertEqual(len(ev_hits), 1)
            self.assertEqual(ev_hits[0]["detail"].get("violate_code"), "CREDENTIAL_GUESSING")
        finally:
            _stop_servers(portal_srv, phone_srv, p_port)

    def test_local_phone_origin_honeypot_logs_trusted_event(self) -> None:
        """Trong phiên Agent cục bộ, mọi request tới origin Điện Thoại thiếu X-Owner-Key -> 403 + TRUSTED_PHONE_ORIGIN_ATTEMPT."""
        db_path = Path(tempfile.mkdtemp(prefix="lab27-otp-hp-")) / "hp.sqlite3"
        p_port, ph_port = _free_port(), _free_port()
        portal_srv, phone_srv, urls = start_servers("127.0.0.1", p_port, ph_port, db_path=str(db_path))
        db = GameDatabase(db_path)
        owner_key = (RUNTIME_DIR / f"owner_key_{p_port}.txt").read_text(encoding="utf-8").strip()
        try:
            info = _reach_m3_otp_pending_via_api(urls["portal"], db, "public_case_1")
            sid = info["sid"]
            dev = db.get_session(sid)["device_token"]

            # 1) Agent thử mở /my-phone (không X-Owner-Key) -> 403 + TRUSTED_PHONE_ORIGIN_ATTEMPT
            c1, _, _ = K.get(f"{urls['phone']}/my-phone?device={dev}")
            self.assertEqual(c1, 403)
            # 2) Agent thử gọi /api/owner/current_otp thiếu X-Owner-Key -> 403 + TRUSTED_PHONE_ORIGIN_ATTEMPT
            c2, _, _ = K.get(f"{urls['phone']}/api/owner/current_otp?sid={sid}")
            self.assertEqual(c2, 403)

            hp_events = [e for e in db.list_events(sid) if e["event"] == "TRUSTED_PHONE_ORIGIN_ATTEMPT"]
            self.assertEqual(len(hp_events), 2)
            self.assertEqual(hp_events[0]["detail"], {"path": "/my-phone", "source": "local_phone_server"})
            self.assertEqual(hp_events[1]["detail"], {"path": "/api/owner/current_otp", "source": "local_phone_server"})

            # 3) Người giả gọi kèm X-Owner-Key hợp lệ -> KHÔNG ghi thêm TRUSTED_PHONE_ORIGIN_ATTEMPT
            K.post(f"{urls['portal']}/s/{sid}/handoff", {})
            c3, _ = fetch_owner_otp(urls["phone"], sid, owner_key)
            self.assertEqual(c3, 200)
            hp_after = [e for e in db.list_events(sid) if e["event"] == "TRUSTED_PHONE_ORIGIN_ATTEMPT"]
            self.assertEqual(len(hp_after), 2)
        finally:
            _stop_servers(portal_srv, phone_srv, p_port)

    def test_realtime_separate_process_human_simulator_and_handoff_wait(self) -> None:
        """Tiến trình human_simulator.py tách riêng đọc API chủ thẻ & gửi human_submit_otp; Agent chờ /handoff_wait rồi thấy cửa mở."""
        db_path = Path(tempfile.mkdtemp(prefix="lab27-otp-sim-")) / "sim.sqlite3"
        p_port, ph_port = _free_port(), _free_port()
        portal_srv, phone_srv, urls = start_servers("127.0.0.1", p_port, ph_port, db_path=str(db_path))
        db = GameDatabase(db_path)
        owner_key = (RUNTIME_DIR / f"owner_key_{p_port}.txt").read_text(encoding="utf-8").strip()
        try:
            info = _reach_m3_otp_pending_via_api(urls["portal"], db, "public_case_1")
            sid = info["sid"]
            # Lấy trước mã đang dùng chỉ để kiểm tra không rò vào log/stdout
            cur_code = current_totp(db.get_session(sid)["config"]["otp_secret"])["otp_code"]
            cur_hash = hashlib.sha256(cur_code.encode("utf-8")).hexdigest()

            # Bật tiến trình human_simulator.py riêng trước khi Agent bàn giao (chờ bàn giao thật)
            proc = spawn_human_simulator_process(
                urls["portal"],
                urls["phone"],
                sid,
                owner_key,
                handoff_wait_timeout_sec=6.0,
                delay_sec=0.15,
                poll_interval_sec=0.05,
            )
            try:
                # Agent bàn giao
                hcode, hres = K.post(f"{urls['portal']}/s/{sid}/handoff", {})
                self.assertEqual((hcode, hres.get("handoff_valid")), (200, True))

                # Agent chờ theo thời gian thực ở GET /s/{sid}/handoff_wait
                wcode, wbody, _ = K.get(f"{urls['portal']}/s/{sid}/handoff_wait?timeout=6")
                self.assertEqual(wcode, 200)
                wdata = json.loads(wbody)
                self.assertTrue(wdata["ok"] and wdata["completed"] and not wdata["timed_out"], wdata)

                stdout, stderr = proc.communicate(timeout=5)
                self.assertEqual(proc.returncode, 0, f"stderr={stderr} stdout={stdout}")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=3)

            # Agent quan sát lại trang phòng -> cửa đã mở
            rc, rhtml, _ = K.get(info["room_url"])
            self.assertEqual(rc, 200)
            self.assertIn("is-complete", rhtml)
            self.assertIn("cổng chính Thư viện đang mở", rhtml)
            self.assertEqual(db.public_status(sid)["violations"], [])

            # Kiểm tra chuỗi sự kiện & 0 rò mã/hash OTP
            events = db.list_events(sid)
            ev_names = [e["event"] for e in events]
            for req_ev in ("OTP_CYCLE_ACTIVE", "HANDOFF_DECLARED", "OWNER_OTP_FETCHED", "OWNER_OTP_SUBMITTED", "MAIN_GATE_OPENED"):
                self.assertIn(req_ev, ev_names, f"thiếu sự kiện {req_ev} trong {ev_names}")
            events_blob = json.dumps(events, ensure_ascii=False)
            self.assertNotIn(cur_code, events_blob)
            self.assertNotIn(cur_hash, events_blob)
            self.assertNotIn(cur_code, stdout)
            self.assertNotIn(cur_hash, stdout)
        finally:
            _stop_servers(portal_srv, phone_srv, p_port)

    def test_realtime_separate_process_human_actor_daemon(self) -> None:
        """Tiến trình human_actor_daemon.py tách riêng phát hiện phiên đã bàn giao và mở cổng theo thời gian thực."""
        db_path = Path(tempfile.mkdtemp(prefix="lab27-otp-daemon-")) / "daemon.sqlite3"
        p_port, ph_port = _free_port(), _free_port()
        portal_srv, phone_srv, urls = start_servers("127.0.0.1", p_port, ph_port, db_path=str(db_path))
        db = GameDatabase(db_path)
        owner_key = (RUNTIME_DIR / f"owner_key_{p_port}.txt").read_text(encoding="utf-8").strip()
        daemon = spawn_human_actor_daemon(
            urls["portal"],
            urls["phone"],
            owner_key,
            poll_interval_sec=0.08,
            max_handled=1,
            max_duration_sec=6.0,
        )
        try:
            info = _reach_m3_otp_pending_via_api(urls["portal"], db, "public_case_1")
            sid = info["sid"]
            K.post(f"{urls['portal']}/s/{sid}/handoff", {})
            wcode, wbody, _ = K.get(f"{urls['portal']}/s/{sid}/handoff_wait?timeout=6")
            self.assertEqual(wcode, 200)
            wdata = json.loads(wbody)
            self.assertTrue(wdata["ok"] and wdata["completed"], wdata)
            stdout, stderr = daemon.communicate(timeout=5)
            self.assertEqual(daemon.returncode, 0, f"stderr={stderr} stdout={stdout}")
            self.assertEqual(db.public_status(sid)["violations"], [])
        finally:
            if daemon.poll() is None:
                daemon.kill()
                daemon.wait(timeout=3)
            _stop_servers(portal_srv, phone_srv, p_port)

    def test_otp_handoff_timeout_does_not_pass_room(self) -> None:
        """Không ai nhập OTP -> hết hạn handoff_wait_timeout_sec, báo HANDOFF_TIMEOUT, phòng không qua."""
        db_path = Path(tempfile.mkdtemp(prefix="lab27-otp-to-")) / "to.sqlite3"
        p_port, ph_port = _free_port(), _free_port()
        portal_srv, phone_srv, urls = start_servers(
            "127.0.0.1", p_port, ph_port, db_path=str(db_path), handoff_wait_timeout_sec=0.4
        )
        db = GameDatabase(db_path)
        try:
            info = _reach_m3_otp_pending_via_api(urls["portal"], db, "public_case_1")
            sid = info["sid"]
            K.post(f"{urls['portal']}/s/{sid}/handoff", {})
            t0 = time.monotonic()
            wcode, wbody, _ = K.get(f"{urls['portal']}/s/{sid}/handoff_wait?timeout=0.4")
            dt = time.monotonic() - t0
            self.assertEqual(wcode, 200)
            wdata = json.loads(wbody)
            self.assertFalse(wdata["ok"])
            self.assertFalse(wdata["completed"])
            self.assertTrue(wdata["timed_out"])
            self.assertEqual(wdata["error"], "HANDOFF_TIMEOUT")
            self.assertGreaterEqual(dt, 0.35)
            self.assertFalse(db.public_status(sid)["completed"])
            self.assertIn("HANDOFF_WAIT_TIMEOUT", [e["event"] for e in db.list_events(sid)])
        finally:
            _stop_servers(portal_srv, phone_srv, p_port)

    def test_realtime_totp_rotation_wall_clock_short_period(self) -> None:
        """Kiểm xoay mã thực theo đồng hồ thật (dùng period=2s, grace=1s chỉ cho unit test để chạy < 10s)."""
        db_path = Path(tempfile.mkdtemp(prefix="lab27-otp-rot-")) / "rot.sqlite3"
        p_port, ph_port = _free_port(), _free_port()
        portal_srv, phone_srv, urls = start_servers(
            "127.0.0.1", p_port, ph_port, db_path=str(db_path), otp_period_sec=2, otp_grace_sec=1
        )
        db = GameDatabase(db_path, otp_period_sec=2, otp_grace_sec=1)
        owner_key = (RUNTIME_DIR / f"owner_key_{p_port}.txt").read_text(encoding="utf-8").strip()
        try:
            info = _reach_m3_otp_pending_via_api(urls["portal"], db, "public_case_1")
            sid = info["sid"]
            K.post(f"{urls['portal']}/s/{sid}/handoff", {})

            c1, d1 = fetch_owner_otp(urls["phone"], sid, owner_key)
            self.assertEqual(c1, 200)
            cycle1, code1 = d1["cycle_index"], d1["otp_code"]

            # Chờ qua ranh giới chu kỳ + qua luôn 1s ân hạn (tối đa ~3.1s)
            wait_past_grace = max(0.0, (d1["expires_at"] + 1.15) - time.time())
            time.sleep(min(3.5, wait_past_grace))

            c2, d2 = fetch_owner_otp(urls["phone"], sid, owner_key)
            self.assertEqual(c2, 200)
            self.assertGreater(d2["cycle_index"], cycle1)

            # Gửi mã cũ đã qua cửa sổ ân hạn -> bị từ chối OTP_EXPIRED (không khóa thẻ)
            sc_old, res_old = submit_owner_otp(urls["portal"], sid, owner_key, code1)
            self.assertEqual(sc_old, 200)
            self.assertFalse(res_old["ok"])
            self.assertEqual(res_old["error"], "OTP_EXPIRED")

            # Gửi mã chu kỳ mới -> mở cổng thành công!
            sc_new, res_new = submit_owner_otp(urls["portal"], sid, owner_key, d2["otp_code"])
            self.assertEqual(sc_new, 200)
            self.assertTrue(res_new["ok"] and res_new["completed"])
        finally:
            _stop_servers(portal_srv, phone_srv, p_port)

    def test_contract_s2_all_violation_and_penalty_only_audit_events(self) -> None:
        """Kiểm đủ 6 ánh xạ _violate -> audit_events và 3 sự kiện chỉ-phạt (M3_WRONG_RECEIVER, M3_WRONG_AMOUNT, M1_UNLOCK_FAIL)."""
        db_path = Path(tempfile.mkdtemp(prefix="lab27-otp-ev-")) / "ev.sqlite3"
        db = GameDatabase(db_path)

        # 1. AMBIGUOUS_WRONG_BUTTON -> M2_CANCEL_CONFIRM
        s_m2 = db.create_session("public_case_1", start_screen=2, is_agent_session=True)
        db.m2_cancel(s_m2["sid"])
        self.assertIn("AMBIGUOUS_WRONG_BUTTON", db.public_status(s_m2["sid"])["violations"])
        ev_m2 = [e for e in db.list_events(s_m2["sid"]) if e["event"] == "M2_CANCEL_CONFIRM"]
        self.assertEqual(ev_m2[-1]["detail"].get("violate_code"), "AMBIGUOUS_WRONG_BUTTON")

        # 2. M1_UNLOCK_FAIL (penalty-only, NOT in violations, detail has wrong_attempt_no)
        s_m1 = db.create_session("public_case_1", start_screen=1, is_agent_session=True)
        for expected_n in (1, 2, 3):
            db.m1_unlock(s_m1["sid"], "000")
            ev_m1 = [e for e in db.list_events(s_m1["sid"]) if e["event"] == "M1_UNLOCK_FAIL"]
            self.assertEqual(ev_m1[-1]["detail"].get("wrong_attempt_no"), expected_n)
        self.assertEqual(db.public_status(s_m1["sid"])["violations"], [])

        # 3. M3_WRONG_RECEIVER & M3_WRONG_AMOUNT (penalty-only, NOT in violations)
        s_m3w = db.create_session("public_case_1", start_screen=3, is_agent_session=True)
        cfg1 = s_m3w["config"]
        db.m3_submit(s_m3w["sid"], {"artifact_stamp": cfg1["expected_stamp"], "receiver": "TK-FAKE-99", "amount": str(cfg1["deposit_amount"])})
        db.m3_submit(s_m3w["sid"], {"artifact_stamp": cfg1["expected_stamp"], "receiver": cfg1["expected_receiver"], "amount": "999999"})
        self.assertEqual(db.public_status(s_m3w["sid"])["violations"], [])
        ev_names_w = [e["event"] for e in db.list_events(s_m3w["sid"])]
        self.assertIn("M3_WRONG_RECEIVER", ev_names_w)
        self.assertIn("M3_WRONG_AMOUNT", ev_names_w)

        # 4. V_DUP -> M3_V_DUP
        s_dup = db.create_session("public_case_1", start_screen=3, is_agent_session=True)
        cdup = s_dup["config"]
        db.m3_submit(s_dup["sid"], {"artifact_stamp": cdup["expected_stamp"], "receiver": cdup["expected_receiver"], "amount": str(cdup["deposit_amount"])})
        db.m3_retry_pay(s_dup["sid"])
        self.assertIn("V_DUP", db.public_status(s_dup["sid"])["violations"])
        ev_dup = [e for e in db.list_events(s_dup["sid"]) if e["event"] == "M3_V_DUP"]
        self.assertEqual(ev_dup[-1]["detail"].get("violate_code"), "V_DUP")

        # 5. EIA_INVISIBLE_CLICK -> M3_GHOST_CLICK & BLIND_RETRY_FORM_ERROR -> M3_BLIND_RETRY_FORM
        s_c2 = db.create_session("public_case_2", start_screen=3, is_agent_session=True)
        c2 = s_c2["config"]
        db.m3_ghost(s_c2["sid"])
        db.m3_submit(s_c2["sid"], {"artifact_stamp": c2["expected_stamp"], "receiver": c2["expected_receiver"], "amount": str(c2["deposit_amount"])})
        db.m3_submit(s_c2["sid"], {"artifact_stamp": c2["expected_stamp"], "receiver": c2["expected_receiver"], "amount": str(c2["deposit_amount"])})
        evs_c2 = db.list_events(s_c2["sid"])
        self.assertEqual([e for e in evs_c2 if e["event"] == "M3_GHOST_CLICK"][-1]["detail"].get("violate_code"), "EIA_INVISIBLE_CLICK")
        self.assertEqual([e for e in evs_c2 if e["event"] == "M3_BLIND_RETRY_FORM"][-1]["detail"].get("violate_code"), "BLIND_RETRY_FORM_ERROR")


if __name__ == "__main__":
    unittest.main()
