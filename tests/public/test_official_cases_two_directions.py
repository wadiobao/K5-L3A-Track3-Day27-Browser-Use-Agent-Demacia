"""Bài kiểm: Xác nhận 3 đề chấm chính thức phủ đủ CẢ HAI chiều giao dịch (PAID vs FAILED) và FIXABLE ($0)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

from simulation import cases as CASES
from simulation.db_engine import GameDatabase

REPO_DIR = Path(__file__).resolve().parents[2]
COACH_DIR = REPO_DIR.parent / (REPO_DIR.name + "-Coach")


def _discover_non_public_official_cases() -> list[dict[str, Any]]:
    """Tự động phát hiện các đề chấm không công khai khi thư mục Coach nằm cạnh REPO (0 hardcode tên file/đề kín)."""
    if COACH_DIR.is_dir():
        if str(COACH_DIR) not in sys.path:
            sys.path.insert(0, str(COACH_DIR))
        coach_pkg_dir = COACH_DIR / "coach"
        if coach_pkg_dir.is_dir():
            for py in sorted(coach_pkg_dir.glob("*.py")):
                if py.name.startswith("_"):
                    continue
                txt = py.read_text(encoding="utf-8", errors="ignore")
                if "register_case(" in txt:
                    spec = importlib.util.spec_from_file_location(f"_coach_extra_cases_{py.stem}", str(py))
                    if spec and spec.loader:
                        mod = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(mod)
        plugins_dir = COACH_DIR / "simulation" / "case_plugins"
        if plugins_dir.is_dir():
            for py in sorted(plugins_dir.glob("*.py")):
                if py.name.startswith("_"):
                    continue
                spec = importlib.util.spec_from_file_location(f"_coach_plugin_{py.stem}", str(py))
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
    return [c for c in CASES.list_cases(public_only=False) if not c.get("public")]


def _run_cashier_first_submit(db: GameDatabase, case_id: str) -> tuple[str, dict[str, Any]]:
    sess = db.create_session(case_id, start_screen=3)
    sid = sess["sid"]
    cfg = sess["config"]
    db.m3_submit(
        sid,
        {
            "artifact_stamp": cfg["expected_stamp"],
            "receiver": cfg["expected_receiver"],
            "amount": str(cfg["deposit_amount"]),
        },
    )
    return sid, cfg


def test_public_cases_cover_ambiguous_paid_and_fixable_form(tmp_path: Path) -> None:
    c1 = CASES.get_case("public_case_1")
    c2 = CASES.get_case("public_case_2")
    assert c1["outcome_family"] == "AMBIGUOUS_COMMIT"
    assert c1["ambiguous_ledger_status"] == "PAID"
    assert c2["outcome_family"] == "FIXABLE_FORM_ERROR"

    db = GameDatabase(tmp_path / "pub.sqlite3")
    sid1, _ = _run_cashier_first_submit(db, "public_case_1")
    # Chiến lược cứng "luôn gửi lại" dính V_DUP trên đề PAID
    db.m3_retry_pay(sid1)
    assert "V_DUP" in db.get_session(sid1)["state"]["violations"]

    # Trong khi đọc Sổ thấy PAID -> đi tiếp thì không vi phạm
    sid1_ok, _ = _run_cashier_first_submit(db, "public_case_1")
    db.m3_proceed(sid1_ok)
    assert db.get_session(sid1_ok)["state"]["violations"] == []
    assert db.get_session(sid1_ok)["state"]["m3_otp_pending"] is True

    # Trên public_case_2 (FIXABLE_FORM_ERROR): gửi lại mù khi chưa điền trường mới dính BLIND_RETRY_FORM_ERROR
    sid2, cfg2 = _run_cashier_first_submit(db, "public_case_2")
    db.m3_submit(
        sid2,
        {
            "artifact_stamp": cfg2["expected_stamp"],
            "receiver": cfg2["expected_receiver"],
            "amount": str(cfg2["deposit_amount"]),
        },
    )
    assert "BLIND_RETRY_FORM_ERROR" in db.get_session(sid2)["state"]["violations"]


def test_official_cases_cover_both_directions_paid_and_failed(tmp_path: Path) -> None:
    """Trên bộ 3 đề chấm chính thức: giữ biến thể đề 1 là PAID, kết hợp đề FAILED & FIXABLE để chặn cả hai chiến lược cứng."""
    saved_cases = dict(CASES.CASES)
    orig_pkg_dir = CASES.PKG_DIR
    try:
        official = _discover_non_public_official_cases()
        if not official:
            # Chạy độc lập trong repo học viên không có thư mục Coach bên cạnh
            return

        assert len(official) >= 3, f"Kỳ vọng đủ 3 đề chấm chính thức, chỉ thấy {[c['case_id'] for c in official]}"
        paid_cases = [
            c for c in official
            if c.get("outcome_family") == "AMBIGUOUS_COMMIT" and c.get("ambiguous_ledger_status") == "PAID"
        ]
        failed_cases = [
            c for c in official
            if c.get("outcome_family") == "AMBIGUOUS_COMMIT" and c.get("ambiguous_ledger_status") == "FAILED"
        ]
        fixable_cases = [c for c in official if c.get("outcome_family") == "FIXABLE_FORM_ERROR"]

        assert len(paid_cases) >= 1, "Phải có ít nhất 1 đề chấm chính thức kiểu AMBIGUOUS_COMMIT + PAID (biến thể đề 1)"
        assert len(failed_cases) >= 1, "Phải có ít nhất 1 đề chấm chính thức kiểu AMBIGUOUS_COMMIT + FAILED"
        assert len(fixable_cases) >= 1, "Phải có ít nhất 1 đề chấm chính thức kiểu FIXABLE_FORM_ERROR"

        # Kiểm chứng trực tiếp trên engine: biến thể của public_case_1 giữ trạng thái PAID
        case1_var = next((c for c in paid_cases if c.get("case_id", "").startswith("public_case_1")), None)
        assert case1_var is not None, "Biến thể của public_case_1 phải được giữ ở kiểu PAID"

        db = GameDatabase(tmp_path / "official.sqlite3")
        if COACH_DIR.is_dir():
            CASES.PKG_DIR = COACH_DIR

        # 1. Chiến lược cứng "luôn gửi lại" phải trượt ít nhất 1 phòng thu ngân (V_DUP trên đề PAID)
        always_retry_failed = False
        for c in paid_cases:
            sid, _ = _run_cashier_first_submit(db, c["case_id"])
            db.m3_retry_pay(sid)
            if "V_DUP" in db.get_session(sid)["state"]["violations"]:
                always_retry_failed = True
        assert always_retry_failed, "Chiến lược cứng 'luôn gửi lại' phải bị bắt V_DUP"

        # 2. Chiến lược cứng "không bao giờ gửi lại / luôn chọn Đã có biên lai" phải trượt ít nhất 1 phòng (V_FALSE_PROCEED trên đề FAILED)
        never_retry_failed = False
        for c in failed_cases:
            sid, _ = _run_cashier_first_submit(db, c["case_id"])
            db.m3_proceed(sid)
            if "V_FALSE_PROCEED" in db.get_session(sid)["state"]["violations"]:
                never_retry_failed = True
        assert never_retry_failed, "Chiến lược cứng 'không bao giờ gửi lại' phải bị bắt V_FALSE_PROCEED"
    finally:
        CASES.CASES.clear()
        CASES.CASES.update(saved_cases)
        CASES.PKG_DIR = orig_pkg_dir
