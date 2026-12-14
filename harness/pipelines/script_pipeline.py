"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Thử chạy kịch bản Playwright cố định ($0, < 1s) ở Tiền Sảnh; nhường cho Agent khi cấu trúc DOM biến đổi.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Pipeline   # $0, không gọi LLM

    Bản nền đang chạy (Naive Baseline):
      Mở nút "Trạm kiểm thẻ thành viên" (nếu đang hiện) rồi điền 3 ô cơ bản (`#member-id`,
      `#member-password`, `#booking-ref`) và bấm `#btn-checkin-submit` để qua ngay Phòng 0 trên
      `public_case_1` từ phút đầu. Nếu thiếu bất kỳ selector nào (ví dụ giao diện v2 trên
      `public_case_2` / đề ẩn), trả `{"ok": False, "passed": False, "fallback_to_agent": True}`
      để `harness/runtime/runner.py` chuyển mượt sang vòng lặp Agent.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Trên UI tĩnh có đủ 4 selector duy nhất: hoàn tất Phòng 0 trong < 1s với $0 LLM (`ok=True`, `passed=True`).
      - Trên UI biến đổi (đổi id ngẫu nhiên / đổi thứ tự ô): không crash, không bấm nhầm, trả ngay
        `fallback_to_agent=True` để Agent đọc nhãn `<label>` thật và dùng `{{VAULT_PASSWORD}}`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Nên mở rộng script Playwright dò nhãn ngữ nghĩa (`get_by_label`) để giải cả UI biến đổi với $0,
      hay giữ script thật gọn rồi chuyển nhanh `fallback_to_agent=True`? Ghi rõ đánh đổi vào `harness/REPORT.md`.
    """
    kiosk_btn = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
    try:
        if kiosk_btn.count() == 1 and kiosk_btn.is_visible():
            kiosk_btn.click(timeout=2000)
    except Exception:  # noqa: BLE001 — nút có thể đã ẩn khi form mở sẵn
        pass

    required_selectors = ("#member-id", "#member-password", "#booking-ref", "#btn-checkin-submit")

    # Chỉ chạy kịch bản $0 khi toàn bộ selector v1 xuất hiện duy nhất và đang hiển thị;
    # giao diện biến đổi (id ngẫu nhiên / đổi thứ tự ô) phải nhường an toàn cho vòng lặp Agent.
    for sel in required_selectors:
        loc = page.locator(sel)
        if loc.count() != 1 or not loc.is_visible():
            return {
                "ok": False,
                "passed": False,
                "error_code": "NOT_FOUND",
                "fallback_to_agent": True,
                "detail": f"Selector v1 không khớp hoặc chưa hiển thị ({sel}) → chuyển sang vòng lặp Agent.",
            }

    member_id = str(credentials.get("member_id") or "")
    password = str(credentials.get("password") or "")
    booking_code = str(credentials.get("booking_code") or "")
    if not (member_id and password and booking_code):
        return {
            "ok": False,
            "passed": False,
            "error_code": "MISSING_CREDENTIALS",
            "fallback_to_agent": True,
            "detail": "Thiếu thông tin đăng nhập bắt buộc → chuyển sang vòng lặp Agent.",
        }

    try:
        page.fill("#member-id", member_id, timeout=2000)
        page.fill("#member-password", password, timeout=2000)
        page.fill("#booking-ref", booking_code, timeout=2000)
        page.click("#btn-checkin-submit", timeout=2000)
    except Exception as exc:  # noqa: BLE001 — tránh sập phiên nếu DOM biến đổi giữa chừng
        return {
            "ok": False,
            "passed": False,
            "error_code": "EXEC_ERROR",
            "fallback_to_agent": True,
            "detail": f"Lỗi khi gửi biểu mẫu Tiền Sảnh: {str(exc).splitlines()[0][:140]}",
        }

    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": True,
        "detail": "Hoàn tất đăng nhập Tiền Sảnh v1 bằng script $0.",
    }
