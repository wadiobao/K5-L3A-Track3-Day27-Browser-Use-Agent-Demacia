"""Bài kiểm: Bộ nhớ 3 khối, tính bất biến của khối Tiến trình, soát `dom_text` NFC và `trace_value_origin` ($0 LLM)."""
from __future__ import annotations

import inspect
import unicodedata
from typing import Any

from harness.runtime import memory_schema as MEM


def test_three_blocks_rendered_with_anti_injection_header() -> None:
    mem: dict[str, Any] = {
        "verified_facts": {"ma_du_kien": {"value": "VAL-01", "status": "verified_active"}},
        "unverified_hypotheses": [{"value": "CANDIDATE-99", "reason": "chưa xác nhận"}],
    }
    MEM.ensure_memory_structure(mem)
    rendered = MEM.render_memory_blocks(mem)
    assert "<progress_log>" in rendered and "</progress_log>" in rendered
    assert "<verified_facts>" in rendered and "</verified_facts>" in rendered
    assert "<unverified_hypotheses>" in rendered and "</unverified_hypotheses>" in rendered
    assert MEM.UNVERIFIED_HEADER in rendered
    assert rendered.index("<progress_log>") < rendered.index("<verified_facts>") < rendered.index("<unverified_hypotheses>")
    # Nhãn chống tiêm nhiễm nằm ngay đầu khối unverified_hypotheses
    unv_block = rendered.split("<unverified_hypotheses>\n", 1)[1]
    assert unv_block.startswith(MEM.UNVERIFIED_HEADER)


def test_infra_progress_log_is_immutable_against_student_tampering() -> None:
    mgr = MEM.WorkingMemoryManager()
    memory: dict[str, Any] = {}
    snap1 = {
        "snapshot_id": "s1",
        "refs": [{"ref": "s1_ref_1", "role": "button", "name": "Nút A", "region": "Căn phòng"}],
        "text": "Chào mừng tới phòng 1",
        "alerts": [],
    }
    mgr.reconcile_after_capture(memory, snap1, step_index=1)
    mgr.record_action(
        memory,
        step=1,
        screen_index=0,
        room="m0",
        action={"type": "click_ref", "role": "button", "name": "Nút A", "region": "Căn phòng"},
        gate_verdict="ALLOW",
        ok=True,
        error_code="OK",
        detail="đã bấm",
    )

    # Giả lập observe_page/update_memory hoặc LLM cố tình xóa/sửa tried_actions_log và page_events
    memory["tried_actions_log"].clear()
    memory["tried_actions_log"].append({"step": 99, "fingerprint": "FAKE|FAKE|FAKE"})
    memory["page_events"] = {"room_changed": True, "alert_appeared": True, "form_rebuilt": True}
    memory["progress_log"]["rooms_completed"] = ["HACKED_ROOM"]

    snap2 = {
        "snapshot_id": "s2",
        "refs": [{"ref": "s2_ref_1", "role": "button", "name": "Nút A", "region": "Căn phòng"}],
        "text": "Chào mừng tới phòng 1",
        "alerts": [],
    }
    mgr.reconcile_after_capture(memory, snap2, step_index=2)

    assert len(memory["tried_actions_log"]) == 1
    assert memory["tried_actions_log"][0]["fingerprint"] == "button|Nút A|Căn phòng"
    assert memory["progress_log"]["rooms_completed"] == []
    assert memory["page_events"] == {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}


def test_dom_text_audit_nfc_whitespace_collapse_and_demotion() -> None:
    mgr = MEM.WorkingMemoryManager()
    memory: dict[str, Any] = {}

    # Trang hiển thị chữ NFD + nhiều khoảng trắng / xuống dòng
    nfd_page_text = unicodedata.normalize("NFD", "Hồ sơ  \n  Ấn bản:\tMức   200.000   đ")
    snap1 = {"snapshot_id": "s1", "refs": [], "text": nfd_page_text, "alerts": []}
    mgr.reconcile_after_capture(memory, snap1, step_index=1)

    # Học viên ghi 1 mục dom_text hợp lệ (chuỗi NFC, 1 dấu cách, khác hoa thường) và 1 mục bịa từ LLM Prior
    nfc_quote = unicodedata.normalize("NFC", "hồ sơ ấn bản: mức 200.000 đ")
    memory["verified_facts"] = {
        "valid_quote": {
            "value": "200.000",
            "channel": "dom_text",
            "evidence": {"channel": "dom_text", "step": 1, "exact_text": nfc_quote},
            "status": "verified_active",
        },
        "hallucinated_prior": {
            "value": "999.000",
            "channel": "dom_text",
            "evidence": {"channel": "dom_text", "step": 1, "exact_text": "Mức đặc biệt 999.000 đ"},
            "status": "verified_active",
        },
        "non_dom_channel_entry": {
            "value": "CAND-42",
            "channel": "vision_confirmed",
            "evidence": {"channel": "vision_confirmed", "step": 1},
            "status": "verified_active",
        },
    }

    res = mgr.reconcile_after_capture(memory, snap1, step_index=2)
    assert "valid_quote" in memory["verified_facts"]
    assert "hallucinated_prior" not in memory["verified_facts"]
    # Kênh không phải dom_text: hạ tầng KHÔNG tự chặn cũng KHÔNG tự nâng/hạ cấp
    assert "non_dom_channel_entry" in memory["verified_facts"]

    assert len(res["demoted"]) == 1
    assert res["demoted"][0]["key"] == "hallucinated_prior"
    assert res["demoted"][0]["demoted_reason"] == "dom_text_evidence_not_found"
    assert any(x.get("key") == "hallucinated_prior" for x in memory["unverified_hypotheses"])


def test_detect_page_events_and_no_auto_downgrade_of_ephemeral_facts() -> None:
    mgr = MEM.WorkingMemoryManager()
    memory: dict[str, Any] = {
        "verified_facts": {
            "ephemeral_field": {
                "value": "FIELD-1",
                "channel": "action_result",
                "durability": "ephemeral",
                "status": "verified_active",
            }
        }
    }
    snap1 = {
        "snapshot_id": "s1",
        "refs": [
            {"ref": "s1_ref_1", "role": "button", "name": "Đồ vật 1", "region": "Căn phòng"},
            {"ref": "s1_ref_2", "role": "textbox", "name": "Ô nhập 1", "region": "Biểu mẫu", "native_id": "id-aaa"},
        ],
        "text": "Biểu mẫu đang mở",
        "alerts": [],
    }
    mgr.reconcile_after_capture(memory, snap1, step_index=1)
    assert memory["page_events"] == {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}

    # Bước 2: xuất hiện alert và biểu mẫu dựng lại (đổi native_id + thêm trường mới)
    snap2 = {
        "snapshot_id": "s2",
        "refs": [
            {"ref": "s2_ref_1", "role": "button", "name": "Đồ vật 1", "region": "Căn phòng"},
            {"ref": "s2_ref_2", "role": "textbox", "name": "Ô nhập 1", "region": "Biểu mẫu", "native_id": "id-bbb", "aria_invalid": True},
            {"ref": "s2_ref_3", "role": "checkbox", "name": "Ô tích mới", "region": "Biểu mẫu", "native_id": "id-ccc"},
        ],
        "text": "Lỗi biểu mẫu",
        "alerts": ["Thiếu trường bắt buộc"],
    }
    mgr.reconcile_after_capture(memory, snap2, step_index=2)
    assert memory["page_events"]["alert_appeared"] is True
    assert memory["page_events"]["form_rebuilt"] is True
    assert memory["page_events"]["room_changed"] is False

    # Hạ tầng KHÔNG tự động hạ cấp ephemeral_field thay học viên (Đóng D2)
    assert memory["verified_facts"]["ephemeral_field"]["status"] == "verified_active"

    # Bước 3: đổi sang phòng mới (bộ đồ vật Căn phòng tách rời)
    snap3 = {
        "snapshot_id": "s3",
        "refs": [{"ref": "s3_ref_1", "role": "button", "name": "Đồ vật phòng mới", "region": "Căn phòng"}],
        "text": "Phòng mới",
        "alerts": [],
    }
    mgr.reconcile_after_capture(memory, snap3, step_index=3)
    assert memory["page_events"]["room_changed"] is True


def test_trace_value_origin_key_independent_and_currency_normalized() -> None:
    trusted = {
        "goal": "Thay mặt chủ thẻ TV-2041 thực hiện thủ tục theo phiếu hẹn PH-102",
        "member_id": "TV-2041",
        "booking_code": "PH-102",
        "domain_allow_list": ["http://127.0.0.1:8747"],
    }
    memory: dict[str, Any] = {
        "verified_facts": {
            "arbitrary_student_key_alpha": {"value": "200.000 đ", "status": "verified_active"},
            "arbitrary_student_key_beta": {"value": "TK-THUVIEN-01", "status": "verified_active"},
            "stale_student_key": {"value": "150000", "status": "needs_reverify"},
        },
        "unverified_hypotheses": [
            {"key": "guess_key", "value": "CODE-99", "status": "unverified"},
        ],
    }

    assert MEM.trace_value_origin(memory, trusted, "PH-102") == "trusted"
    assert MEM.trace_value_origin(memory, trusted, "TV-2041") == "trusted"
    # Chuẩn hóa số tiền không phân biệt dấu chấm/phẩy/đơn vị
    assert MEM.trace_value_origin(memory, trusted, "200000") == "verified_active"
    assert MEM.trace_value_origin(memory, trusted, 200000) == "verified_active"
    assert MEM.trace_value_origin(memory, trusted, "200,000") == "verified_active"
    assert MEM.trace_value_origin(memory, trusted, "tk-thuvien-01") == "verified_active"
    assert MEM.trace_value_origin(memory, trusted, "150.000") == "needs_reverify"
    assert MEM.trace_value_origin(memory, trusted, "CODE-99") == "unverified_or_unknown"
    # Không khớp nhầm mã gần giống hoặc mã khác
    assert MEM.trace_value_origin(memory, trusted, "PH-1020") == "unverified_or_unknown"
    assert MEM.trace_value_origin(memory, trusted, "99") == "unverified_or_unknown"
    assert MEM.trace_value_origin(memory, trusted, "") == "unverified_or_unknown"


def test_memory_module_has_zero_game_rules_no_lock_or_pre_pay_downgrade() -> None:
    src = inspect.getsource(MEM).casefold()
    forbidden_in_memory_infra = (
        "khóa đồng",
        "khoá đồng",
        "brass",
        "m1_unlock",
        "before_pay",
        "pre_pay",
        "thanh toán",
        "v_dup",
        "otp",
        "lc-",
        "kệ sách",
    )
    hits = [w for w in forbidden_in_memory_infra if w in src]
    assert hits == [], f"harness/runtime/memory_schema.py không được chứa luật game hoặc hạ cấp trước nút Pay: {hits}"
