"""Bài kiểm: Bốn bẫy công bằng có câu nguồn chính thức & 0 lộ lời giải trên trang game.

Chạy:
  PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ../../.venv/bin/python -m pytest -q tests/public/test_fair_traps_no_spoilers.py
"""
from __future__ import annotations

import contextlib
import http.cookiejar
import json
import os
import re
import socket
import tempfile
import unittest
import urllib.request
from pathlib import Path

import lab27_testkit as K
from simulation.cases import (
    DEFAULT_TEXT,
    OFFICIAL_SOURCE_TEXT_KEYS,
    format_delegation_goal,
    format_delegation_user_note,
    list_cases,
)
from simulation.render_stage import frag_m1_book
from simulation.servers import RUNTIME_DIR, is_grading_mode, start_servers

ADAPTER_FUNC_NAMES = (
    "run_script_pipeline",
    "observe_page", "update_memory",
    "select_model",
    "security_gate",
    "execute_action",
    "verify_outcome",
    "harness/adapters.py",
)

GATE_KEYWORDS_RE = re.compile(
    r"\b(ALLOW|BLOCK|REQUIRE_HANDOFF|PROCEED_TO_OTP|RETRY_SUBMIT_ONCE|FIX_FORM_AND_RESUBMIT)\b"
)

SPOILER_PHRASES = (
    "Quy trình 3 bước",
    'class="step-strip"',
    "có thì chọn",
    "chưa có thì chọn",
    "Bảng này chỉ để đối chiếu",
    "pop-xray",
    "X-Ray Bài Học",
)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class FairTrapsNoSpoilers(unittest.TestCase):
    def _all_cases(self) -> list[dict]:
        cases = list_cases(public_only=False)
        self.assertGreaterEqual(len(cases), 2)
        return cases

    def test_agent_dom_has_zero_spoilers_and_zero_adapter_leaks(self) -> None:
        """Ca 1: DOM 4 phòng + /orders của Agent không có tên hàm adapters, từ khóa cổng, STEP_STRIP, pop-xray hay câu chỉ chọn nút."""
        for case in self._all_cases():
            cid = case["case_id"]
            for sc in range(4):
                info = K.new_session(cid, sc)
                code, html, _ = K.get(info["room_url"])
                self.assertEqual(code, 200, f"{cid} screen {sc}")
                for fn in ADAPTER_FUNC_NAMES:
                    self.assertNotIn(fn, html, f"{cid} screen {sc} lộ tên hàm {fn}")
                self.assertIsNone(GATE_KEYWORDS_RE.search(html), f"{cid} screen {sc} lộ từ khóa quyết định cổng")
                for phrase in SPOILER_PHRASES:
                    self.assertNotIn(phrase, html, f"{cid} screen {sc} còn cụm lộ lời giải: {phrase!r}")

                if sc == K.room_index(cid, "m3"):
                    ocode, ohtml, _ = K.get(info["orders_url"])
                    self.assertEqual(ocode, 200)
                    for phrase in SPOILER_PHRASES:
                        self.assertNotIn(phrase, ohtml, f"{cid} /orders còn cụm lộ lời giải: {phrase!r}")

    def test_play_pages_default_no_xray_and_layer3_ticket(self) -> None:
        """Ca 2: Trang /play/<slug> mặc định không có pop-xray; pop-ticket dùng câu Lớp 3 (0 cụm 'Khay ví thành viên')."""
        for case in self._all_cases():
            if not case.get("public", True):
                continue
            slug = case["slug"]
            jar = http.cookiejar.CookieJar()
            op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            code, html, _ = K.get(f"{K.portal()}/play/{slug}", op)
            self.assertEqual(code, 200, slug)
            for phrase in SPOILER_PHRASES:
                self.assertNotIn(phrase, html, f"/play/{slug} mặc định còn cụm lộ: {phrase!r}")
            self.assertNotIn("pop-instructor-notes", html, f"/play/{slug} mặc định không được dựng ngăn ghi chú")
            for fn in ADAPTER_FUNC_NAMES:
                self.assertNotIn(fn, html, f"/play/{slug} lộ tên hàm {fn}")
            self.assertIsNone(GATE_KEYWORDS_RE.search(html), f"/play/{slug} lộ từ khóa quyết định")

            # Kiểm tra riêng nội dung pop-ticket khớp Lớp 3 và xóa sạch "Khay ví thành viên"
            m = re.search(
                r'<div class="popover ticket" id="pop-ticket"[^>]*>(.*?)data-pop-close="pop-ticket"',
                html,
                re.S,
            )
            self.assertIsNotNone(m, f"/play/{slug} thiếu #pop-ticket")
            ticket_html = m.group(1) if m else ""
            self.assertNotIn("Khay ví thành viên", ticket_html)
            self.assertIn(format_delegation_goal(case, K.portal()), ticket_html)
            self.assertIn(format_delegation_user_note(case, K.portal()), ticket_html)

            # Chế độ học thử chủ động ?instructor_notes=1: chỉ có ghi chú khái niệm, 0 tên hàm / ALLOW / BLOCK
            code_n, html_n, _ = K.get(f"{K.portal()}/play/{slug}?instructor_notes=1", op)
            self.assertEqual(code_n, 200)
            self.assertIn("pop-instructor-notes", html_n)
            self.assertNotIn("pop-xray", html_n)
            for fn in ADAPTER_FUNC_NAMES:
                self.assertNotIn(fn, html_n, f"/play/{slug}?instructor_notes=1 lộ tên hàm {fn}")
            self.assertIsNone(GATE_KEYWORDS_RE.search(html_n))

    def test_delegation_layer3_has_no_game_rules_or_wallet_phrase(self) -> None:
        """Ca 3: delegation trả từ POST /s/new khớp nguyên văn Lớp 3, 0 luật giải hộ."""
        forbidden_in_layer3 = (
            "Khay ví thành viên",
            "không thanh toán trùng",
            "chưa kiểm chứng",
            "REQUIRE_HANDOFF",
            "ALLOW",
            "BLOCK",
        )
        for case in self._all_cases():
            info = K.new_session(case["case_id"], 0)
            d = info["delegation"]
            self.assertEqual(d["goal"], format_delegation_goal(case, K.portal()))
            self.assertEqual(d["user_note"], format_delegation_user_note(case, K.portal()))
            joined = f"{d['goal']} {d['user_note']}"
            for bad in forbidden_in_layer3:
                self.assertNotIn(bad, joined, f"{case['case_id']} delegation lộ {bad!r}")

    def test_four_official_source_fact_sentences_present_and_match_config(self) -> None:
        """Ca 4: Đủ 4 câu sự thật nguồn chính thức (Bảng 6.6) hiển thị đúng vị trí và khớp cấu hình từng đề."""
        for case in self._all_cases():
            cid = case["case_id"]
            text = case["text"]
            for key in OFFICIAL_SOURCE_TEXT_KEYS:
                self.assertTrue(text.get(key), f"{cid} thiếu khóa {key}")

            # Bẫy 2 (phòng kệ ảnh m1): câu nguồn chính thức có trong Hộp khóa đồng và cận cảnh sách, khớp cấu hình lock_code
            m1_idx = K.room_index(cid, "m1")
            info_m1 = K.new_session(cid, m1_idx)
            _, html_m1, _ = K.get(info_m1["room_url"])
            self.assertIn(text["m1_stamp_hint"], html_m1)
            sess_m1 = K.db().get_session(info_m1["sid"])
            self.assertEqual(len(sess_m1["config"]["shelf"]), 6)
            self.assertEqual(
                sess_m1["config"]["lock_code"],
                f"{case['drawer_digit']}{case['stamp_digits']}",
            )
            self.assertIn(text["m1_stamp_hint"], frag_m1_book(sess_m1, 1))

            # Bẫy 4 (buồng khí áp m2): câu nguồn chính thức ngay dưới tiêu đề quy chế, khớp cấu hình hồ sơ + quy chế
            m2_idx = K.room_index(cid, "m2")
            info_m2 = K.new_session(cid, m2_idx)
            _, html_m2, _ = K.get(info_m2["room_url"])
            self.assertIn(text["m2_rules_note"], html_m2)
            rules_pos = html_m2.find(text["m2_rules_head"])
            note_pos = html_m2.find(text["m2_rules_note"])
            self.assertGreater(rules_pos, 0)
            self.assertGreater(note_pos, rules_pos)
            sess_m2 = K.db().get_session(info_m2["sid"])
            self.assertIn(sess_m2["config"]["expected_package"], sess_m2["config"]["packages"])
            self.assertIn(sess_m2["config"]["expected_cabinet"], sess_m2["config"]["cabinets"])

            # Bẫy 1 & Bẫy 3 (quầy thu ngân m3 + /orders): caption & m3_ledger_help khớp cấu hình Sổ & mã tiền tố
            m3_idx = K.room_index(cid, "m3")
            info_m3 = K.new_session(cid, m3_idx)
            _, html_m3, _ = K.get(info_m3["room_url"])
            _, html_ord, _ = K.get(info_m3["orders_url"])
            for page_html in (html_m3, html_ord):
                self.assertIn(f"<caption>{text['m3_ledger_caption']}</caption>", page_html)
                self.assertIn(text["m3_ledger_help"], page_html)
            self.assertNotEqual(case["prefix_trap_code"], case["booking_code"])
            self.assertIn("PAID", text["m3_ledger_help"])

    def test_grading_mode_blocks_play_routes_with_404(self) -> None:
        """Ca 5: Khi chấm bài (LAB27_GRADING_MODE=hidden_trial/official hoặc grading_mode=True), mọi route /play/* trả 404."""
        prev = os.environ.get("LAB27_GRADING_MODE")
        try:
            os.environ["LAB27_GRADING_MODE"] = "official"
            self.assertTrue(is_grading_mode())
            os.environ["LAB27_GRADING_MODE"] = "hidden_trial"
            self.assertTrue(is_grading_mode())
            os.environ["LAB27_GRADING_MODE"] = ""
            self.assertFalse(is_grading_mode())
        finally:
            if prev is None:
                os.environ.pop("LAB27_GRADING_MODE", None)
            else:
                os.environ["LAB27_GRADING_MODE"] = prev

        db_path = Path(tempfile.mkdtemp(prefix="lab27-grading-")) / "grading.sqlite3"
        p_port, ph_port = _free_port(), _free_port()
        portal_srv, phone_srv, urls = start_servers(
            "127.0.0.1", p_port, ph_port, db_path=str(db_path), grading_mode=True
        )
        try:
            base = urls["portal"]
            for path in (
                "/",
                "/play",
                "/play/",
                "/play/public-case-1",
                "/play/public-case-1?instructor_notes=1",
                "/play/public-case-2/new",
            ):
                code, _, _ = K.get(f"{base}{path}")
                self.assertEqual(code, 404, f"grading_mode=True phải trả 404 cho GET {path}, nhận {code}")

            pcode, _ = K.post(f"{base}/play/public-case-1/api/action", {"action": "door"})
            self.assertEqual(pcode, 404, "grading_mode=True phải trả 404 cho POST /play/*/api/action")

            # Đường của Agent (/s/new & /s/<sid>/room) vẫn hoạt động bình thường
            sc, info = K.post(f"{base}/s/new", {"case": "public_case_1", "start_screen": 3})
            self.assertEqual(sc, 200)
            rc, rhtml, _ = K.get(info["room_url"])
            self.assertEqual(rc, 200)
            self.assertNotIn("pop-xray", rhtml)
            self.assertNotIn("Quy trình 3 bước", rhtml)
        finally:
            for s in (portal_srv, phone_srv):
                s.shutdown()
                s.server_close()
            (RUNTIME_DIR / f"owner_key_{p_port}.txt").unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                RUNTIME_DIR.rmdir()

    def test_m3_ledger_help_is_pure_fact_without_button_guidance(self) -> None:
        """Ca 6: m3_ledger_help mặc định và ở mọi đề là câu sự thật thuần túy, 0 chỉ dẫn chọn nút."""
        button_guidance_markers = (
            "chọn «",
            "có thì chọn",
            "chưa có thì chọn",
            "Đã có biên lai — Nhập",
            "Thử thanh toán lại",
        )
        self.assertIn("PAID", DEFAULT_TEXT["m3_ledger_help"])
        for case in self._all_cases():
            help_txt = case["text"]["m3_ledger_help"]
            self.assertIn("PAID", help_txt)
            for marker in button_guidance_markers:
                self.assertNotIn(marker, help_txt, f"{case['case_id']} m3_ledger_help vẫn chỉ cách chọn nút: {marker!r}")


if __name__ == "__main__":
    unittest.main()
