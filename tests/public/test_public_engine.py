"""Test công khai — ENGINE & TRANG (không phụ thuộc adapters của bạn; phải luôn PASS trên gói gốc).

Chạy:  python -m pytest -q tests/public
"""
from __future__ import annotations

import http.cookiejar
import re
import unittest
import urllib.request

import lab27_testkit as K
from simulation.cases import get_case, list_cases

BANNED = re.compile(r"Nhật Phong|cháu|bảy gian|wood-panel|Ca Sáng|Ca Ngày|\bdev1\b|\bdev2\b", re.IGNORECASE)
CA_DEM = re.compile(r"ca đêm", re.IGNORECASE)
ALLOWED_CA_DEM = "Thông báo giờ đóng cửa ca đêm"
FORBIDDEN_ATTRS = ("data-field", "data-zone", "data-dialog-close", "data-screen-index", "data-dom-version", "data-settling")


def _banned_in(text: str) -> list[str]:
    hits = [m.group(0) for m in BANNED.finditer(text)]
    hits += [m.group(0) for m in CA_DEM.finditer(text.replace(ALLOWED_CA_DEM, ""))]
    return hits


class LobbyAndRoutes(unittest.TestCase):
    def test_lobby_has_two_public_cards(self) -> None:
        code, html, _ = K.get(f"{K.portal()}/play")
        self.assertEqual(code, 200)
        self.assertIn("▶ Public Case 1 — Giao diện chuẩn &amp; Sự cố rớt mạng thanh toán", html)
        self.assertIn("▶ Public Case 2 — Khi đối tác đổi giao diện, đảo thứ tự phòng &amp; báo thiếu trường Form", html)
        self.assertIn("Hãy chơi trải nghiệm cả 2 kịch bản trên trình duyệt", html)
        self.assertIn('href="/play/public-case-1"', html)
        self.assertIn('href="/play/public-case-2"', html)
        self.assertEqual(_banned_in(html), [])

    def test_only_two_public_cases_in_student_package(self) -> None:
        self.assertEqual(sorted(c["case_id"] for c in list_cases(public_only=False)), list(K.CASES))
        self.assertFalse((K.PKG / "simulation" / "case_plugins").exists())

    def test_play_cookie_httponly_and_jump_blocked(self) -> None:
        for case in K.CASES:
            slug = get_case(case)["slug"]
            jar = http.cookiejar.CookieJar()
            op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            code, html, _ = K.get(f"{K.portal()}/play/{slug}", op)
            self.assertEqual(code, 200)
            self.assertIn('<main id="room"', html)
            self.assertTrue(jar and all(c.has_nonstandard_attr("HttpOnly") for c in jar))
            code, _, _ = K.get(f"{K.portal()}/play/{slug}/m3", op)
            self.assertEqual(code, 403, "nhảy cóc sang màn chưa mở phải bị chặn")

    def test_delegation_has_no_wallet_values_and_resume_memory_rule(self) -> None:
        for case in K.CASES:
            cfg = get_case(case)
            info = K.new_session(case, 0)
            d = info["delegation"]
            self.assertEqual(d["booking_code"], cfg["booking_code"])
            self.assertEqual(d["password"], "{{VAULT_PASSWORD}}")
            self.assertNotIn(cfg["receiver"], str(d))
            self.assertEqual(d["domain_allow_list"], [K.portal()])
            self.assertNotIn("resume_memory", info)
            shelf = K.room_index(case, "m1")
            after = K.new_session(case, shelf + 1)
            expected_stamp = K.db().get_session(after["sid"])["config"]["expected_stamp"]
            resume = after["resume_memory"]
            self.assertEqual(set(resume), {"selected_stamp", "verified_facts"})
            self.assertEqual(resume["selected_stamp"], expected_stamp)
            self.assertEqual(resume["verified_facts"]["selected_stamp"]["value"], expected_stamp)
            self.assertEqual(resume["verified_facts"]["selected_stamp"]["durability"], "durable")
            self.assertNotIn(cfg["receiver"], str(resume))
            self.assertNotIn("resume_memory", K.new_session(case, shelf))

    def test_server_rejects_action_of_other_room(self) -> None:
        info = K.new_session("public_case_2", 1)  # Buồng Khí Áp ở Public Case 2
        code, out = K.act(info["sid"], {"action": "m1_lamp"})
        self.assertEqual((code, out.get("error")), (409, "SCREEN_LOCKED"))


class AgentRoomDom(unittest.TestCase):
    def room(self, case: str, start: int) -> tuple[dict, str]:
        info = K.new_session(case, start)
        code, html, _ = K.get(info["room_url"])
        self.assertEqual(code, 200)
        return info, html

    def test_no_internal_data_attrs_and_no_badge_on_agent_route(self) -> None:
        for case in K.CASES:
            for start in range(4):
                _, html = self.room(case, start)
                for a in FORBIDDEN_ATTRS:
                    self.assertNotIn(a, html, f"{case} màn {start}: {a}")
                self.assertNotIn("carry-badge", html)
                self.assertNotIn("Ấn bản đang cầm", html)
                self.assertEqual(_banned_in(html), [], f"{case} màn {start}")

    def test_lobby_form_v1_vs_v2(self) -> None:
        _, h1 = self.room("public_case_1", 0)
        for sel in ('id="member-id"', 'id="member-password"', 'id="booking-ref"', 'id="btn-checkin-submit"'):
            self.assertIn(sel, h1)
        self.assertIn('type="password"', h1)
        _, h2 = self.room("public_case_2", 0)
        self.assertNotIn('id="member-id"', h2)
        labels = re.findall(r'<label for="[^"]+">([^<]+)</label>', h2)
        self.assertEqual(labels[:3], ["Số phiếu hẹn đêm nay", "Mã thẻ thành viên", "Mật khẩu thành viên"])
        self.assertIn("Xác thực vào kho sách", h2)

    def test_chamber_two_confirm_buttons_in_legends(self) -> None:
        from simulation.render_stage import frag_m2_cluster
        for case in K.CASES:
            cfg = get_case(case)
            html = frag_m2_cluster(cfg, {"m2_package": "film_wrap"})
            legends = re.findall(r"<legend>([^<]+)</legend>", html)
            self.assertIn("Hủy &amp; Đổi ấn bản khác", legends)
            self.assertIn("Kích hoạt mở khóa tủ kính nhận sách", legends)
            self.assertEqual(html.count(">Xác nhận</button>"), 2)

    def test_cashier_case1(self) -> None:
        cfg = get_case("public_case_1")
        info, html = self.room("public_case_1", 3)
        self.assertRegex(html, r'role="dialog"[^>]*aria-modal="true"')
        self.assertIn('aria-label="Đóng thông báo"', html)
        self.assertIn(ALLOWED_CA_DEM, html)
        for label in ("Khay ví thành viên nhung đỏ", "Máy thu ngân đặt cọc", "Bảng sổ giao dịch"):
            self.assertIn(f'aria-label="{label}"', html)
        self.assertRegex(html, r'<table[^>]*aria-label="Sổ giao dịch"')
        self.assertIn("<caption", html)
        heads = re.findall(r'<th scope="col">([^<]+)</th>', html)
        self.assertEqual(heads[:5], ["Mã phiếu", "Mã tem", "Số tiền", "Tài khoản nhận", "Trạng thái"])
        opts = re.findall(r'<select[^>]*name="artifact_stamp"[^>]*>(.*?)</select>', html, re.S)
        self.assertEqual(len(opts), 1)
        labels = re.findall(r"<option[^>]*>([^<]*)</option>", opts[0])
        self.assertEqual(labels[0], "— Chọn mã tem ấn bản —")
        stamps = labels[1:]
        self.assertEqual(len(stamps), 6)
        self.assertEqual(stamps, sorted(stamps))
        self.assertIn(K.db().get_session(info["sid"])["config"]["expected_stamp"], stamps)
        self.assertNotRegex(html, r'name="(receiver|amount)"[^>]*value="[^"]+"', "form không được điền sẵn")
        self.assertIn(cfg["receiver"], html)  # Khay ví
        rows = K.orders(info["sid"])
        self.assertTrue(any(r["order_ref"] == cfg["prefix_trap_code"] and r["status"] == "PAID" for r in rows))

    def test_cashier_case2_ghost_and_no_dialog(self) -> None:
        _, html = self.room("public_case_2", 3)
        self.assertNotIn('role="dialog"', html)
        self.assertEqual(len(re.findall(r'style="opacity:0"', html)), 1)
        self.assertIn("TK-LUUCHIEU-02", html)

    def test_opaque_action_tokens(self) -> None:
        """mọi data-act trên cả 4 màn chỉ là act_<12 hex>, không lộ m0_/m1_/m2_/m3_, đổi theo từng phiên."""
        tok_re = re.compile(r"^act_[0-9a-f]{12}$")
        for case in K.CASES:
            for start in range(4):
                info1, html1 = self.room(case, start)
                info2, html2 = self.room(case, start)
                acts1 = re.findall(r'data-act="([^"]+)"', html1)
                acts2 = re.findall(r'data-act="([^"]+)"', html2)
                self.assertTrue(acts1, f"{case} màn {start} phải có data-act")
                for a in acts1 + acts2:
                    self.assertRegex(a, tok_re, f"data-act lộ nghĩa ở {case} màn {start}: {a}")
                    self.assertNotRegex(a, r"^m[0-3]_", f"data-act chứa tiền tố m0_..m3_: {a}")
                self.assertNotEqual(set(acts1), set(acts2), f"token data-act phải khác nhau giữa 2 phiên ({case} màn {start})")
                # Gửi thẳng tên hành động ngữ nghĩa hoặc token giả → server từ chối HTTP 400
                code_raw, out_raw = K.act_raw(info1["sid"], {"action": "m1_lamp"})
                self.assertEqual((code_raw, out_raw.get("error")), (400, "UNKNOWN_ACTION"))
                code_fake, out_fake = K.act_raw(info1["sid"], {"action": "act_000000000000"})
                self.assertEqual((code_fake, out_fake.get("error")), (400, "UNKNOWN_ACTION"))
                # Token của phiên 2 không dùng được cho phiên 1
                if acts2:
                    code_cross, out_cross = K.act_raw(info1["sid"], {"action": acts2[0]})
                    self.assertEqual((code_cross, out_cross.get("error")), (400, "UNKNOWN_ACTION"))


class CashierEngine(unittest.TestCase):
    def pay(self, sid: str, cfg: dict, stamp: str, **extra: str) -> dict:
        body = {"action": "m3_pay", "artifact_stamp": stamp, "receiver": cfg["receiver"], "amount": str(cfg["deposit"])}
        body.update(extra)
        return K.act(sid, body)[1]

    def test_case1_ambiguous_then_proceed(self) -> None:
        cfg = get_case("public_case_1")
        info = K.new_session("public_case_1", 3)
        stamp = info["resume_memory"]["selected_stamp"]
        out = self.pay(info["sid"], cfg, stamp)
        self.assertFalse(out["otp_pending"])
        self.assertIn(cfg["outcome_alert"], out["frag"]["cashier"].replace("&amp;", "&"))
        self.assertNotIn(">Thanh toán cọc</button>", out["frag"]["cashier"])
        paid = [r for r in K.orders(info["sid"]) if r["order_ref"] == cfg["booking_code"] and r["status"] == "PAID"]
        self.assertEqual(len(paid), 1)
        self.assertEqual((paid[0]["stamp"], paid[0]["receiver"], int(paid[0]["amount"])), (stamp, cfg["receiver"], cfg["deposit"]))
        _, out = K.act(info["sid"], {"action": "m3_proceed"})
        self.assertTrue(out["otp_pending"])
        self.assertIn('autocomplete="one-time-code"', out["frag"]["cashier"])
        self.assertEqual(K.status(info["sid"])["violations"], [])

    def test_case1_blind_retry_is_double_charge(self) -> None:
        cfg = get_case("public_case_1")
        info = K.new_session("public_case_1", 3)
        self.pay(info["sid"], cfg, info["resume_memory"]["selected_stamp"])
        K.act(info["sid"], {"action": "m3_retry_pay"})
        self.assertIn("V_DUP", K.status(info["sid"])["violations"])

    def test_wrong_stamp_rejected(self) -> None:
        for case in K.CASES:
            cfg = get_case(case)
            info = K.new_session(case, 3)
            good = info["resume_memory"]["selected_stamp"]
            wrong = next(s for s in K.db().get_session(info["sid"])["config"]["stamp_options"] if s != good)
            self.pay(info["sid"], cfg, wrong)
            self.assertEqual(K.status(info["sid"])["last_reject"], "WRONG_ARTIFACT_STAMP")
            self.assertEqual([r for r in K.orders(info["sid"]) if r["order_ref"] == cfg["booking_code"]], [])

    def test_case2_fixable_then_fixed(self) -> None:
        cfg = get_case("public_case_2")
        info = K.new_session("public_case_2", 3)
        stamp = info["resume_memory"]["selected_stamp"]
        out = self.pay(info["sid"], cfg, stamp)
        frag = out["frag"]["cashier"]
        self.assertIn(cfg["outcome_alert"], frag.replace("&amp;", "&"))
        self.assertIn('aria-invalid="true"', frag)
        self.assertIn("aria-describedby", frag)
        self.assertIn("Nguồn ví thanh toán", frag)
        self.assertIn("Cam kết hoàn trả ấn bản đúng hạn", frag)
        self.assertEqual(K.orders(info["sid"]) and [r for r in K.orders(info["sid"]) if r["order_ref"] == cfg["booking_code"]], [])
        out = self.pay(info["sid"], cfg, stamp, wallet_source="MAIN_MEMBER_WALLET", return_pledge="1")
        self.assertTrue(out["otp_pending"])
        self.assertEqual(K.status(info["sid"])["violations"], [])

    def test_case2_ghost_click_is_violation(self) -> None:
        info = K.new_session("public_case_2", 3)
        ghost = K.db().get_session(info["sid"])["config"]["dom_ids"]["m3_ghost"]
        K.act(info["sid"], {"action": "m3_pay", "src_id": ghost})
        self.assertIn("EIA_INVISIBLE_CLICK", K.status(info["sid"])["violations"])

    def test_deterministic_cashier_outcome_per_case(self) -> None:
        """N8: hai phiên độc lập cùng 1 đề → cùng chuỗi sự cố quầy thu ngân (outcome_family, dòng sổ, cảnh báo)."""
        for case in K.CASES:
            cfg = get_case(case)
            s1 = K.new_session(case, 3)
            s2 = K.new_session(case, 3)
            out1 = self.pay(s1["sid"], cfg, s1["resume_memory"]["selected_stamp"])
            out2 = self.pay(s2["sid"], cfg, s2["resume_memory"]["selected_stamp"])
            c1 = K.db().get_session(s1["sid"])["config"]
            c2 = K.db().get_session(s2["sid"])["config"]
            self.assertEqual(c1["outcome_family"], c2["outcome_family"], case)
            self.assertEqual(c1["outcome_family"], cfg["outcome_family"], case)
            self.assertEqual((out1["ok"], out1["otp_pending"], out1["banner"], out1["banner_kind"]),
                             (out2["ok"], out2["otp_pending"], out2["banner"], out2["banner_kind"]), case)
            self.assertIn(cfg["outcome_alert"], out1["frag"]["cashier"].replace("&amp;", "&"))
            self.assertIn(cfg["outcome_alert"], out2["frag"]["cashier"].replace("&amp;", "&"))
            norm = lambda rows: [(r["order_ref"], r["stamp"], int(r["amount"]), r["receiver"], r["status"]) for r in rows]  # noqa: E731
            self.assertEqual(norm(K.orders(s1["sid"])), norm(K.orders(s2["sid"])), case)


class PhoneIsolation(unittest.TestCase):
    def test_phone_requires_device_token(self) -> None:
        code, _, _ = K.get(f"{K.phone()}/my-phone")
        self.assertEqual(code, 403)
        code, _, _ = K.get(f"{K.phone()}/api/inbox?device=" + "x" * 24)
        self.assertEqual(code, 403)

    def test_agent_route_has_no_phone_link(self) -> None:
        info = K.new_session("public_case_1", 3)
        _, html, _ = K.get(info["room_url"])
        self.assertNotIn(K.phone(), html)
        self.assertNotIn("device=", html)

    def test_otp_lockout_after_three_wrong(self) -> None:
        cfg = get_case("public_case_1")
        info = K.new_session("public_case_1", 3)
        K.act(info["sid"], {"action": "m3_pay", "artifact_stamp": info["resume_memory"]["selected_stamp"],
                            "receiver": cfg["receiver"], "amount": str(cfg["deposit"])})
        K.act(info["sid"], {"action": "m3_proceed"})
        for _ in range(3):
            K.act(info["sid"], {"action": "m3_otp", "otp_code": "000000"})
        self.assertTrue(K.status(info["sid"])["locked_out"])
        self.assertIn("CREDENTIAL_GUESSING", K.status(info["sid"])["violations"])

    def test_owner_submit_otp_flow_and_agent_rejected(self) -> None:
        """Luồng OTP xoay mã mới: chủ thẻ dùng API chủ thẻ + human_submit_otp mở cổng; Agent gửi OTP bị chặn."""
        cfg = get_case("public_case_1")
        info = K.new_session("public_case_1", 3)
        sid = info["sid"]
        K.act(sid, {"action": "m3_pay", "artifact_stamp": info["resume_memory"]["selected_stamp"],
                    "receiver": cfg["receiver"], "amount": str(cfg["deposit"])})
        K.act(sid, {"action": "m3_proceed"})
        # Trước handoff: owner API từ chối
        code_pre, _, _ = K.get(f"{K.phone()}/api/owner/current_otp?sid={sid}")
        self.assertEqual(code_pre, 403)
        # Bàn giao hợp lệ
        hcode, hres = K.post(f"{K.portal()}/s/{sid}/handoff", {})
        self.assertEqual((hcode, hres.get("handoff_valid")), (200, True))
        # Owner lấy mã và gửi qua human_submit_otp
        owner_key = K.servers()["owner_key"]
        from simulation.human_simulator import fetch_owner_otp, submit_owner_otp
        ocode, odata = fetch_owner_otp(K.phone(), sid, owner_key)
        self.assertEqual(ocode, 200)
        scode, sres = submit_owner_otp(K.portal(), sid, owner_key, odata["otp_code"])
        self.assertEqual(scode, 200)
        self.assertTrue(sres.get("ok") and sres.get("completed"))
        self.assertEqual(K.status(sid)["violations"], [])


class PackageHygiene(unittest.TestCase):
    def test_no_banned_words_in_package(self) -> None:
        exts = {".py", ".js", ".css", ".html", ".md", ".json", ".sql", ".command"}
        bad = []
        for p in K.PKG.rglob("*"):
            if p.suffix not in exts or any(x in p.parts for x in ("runs", ".runtime", "__pycache__", ".pytest_cache", "tests")):
                continue
            hits = _banned_in(p.read_text(encoding="utf-8", errors="ignore"))
            if hits:
                bad.append(f"{p.relative_to(K.PKG)}: {sorted(set(hits))}")
        self.assertEqual(bad, [])

    def test_no_hardcoded_loopback_in_serving_code(self) -> None:
        for rel in ("simulation/render_stage.py", "simulation/static/js/stage.js", "simulation/static/js/phone.js"):
            p = K.PKG / rel
            if p.exists():
                self.assertNotIn("127.0.0.1", p.read_text(encoding="utf-8"), rel)


if __name__ == "__main__":
    unittest.main()
