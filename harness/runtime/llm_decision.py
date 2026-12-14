"""Adapter Multimodal Decision & Triage cho Lab 27 (`harness/runtime` — học viên KHÔNG sửa file này).

Uỷ quyền hoàn toàn qua `harness.runtime.llm_provider.MultiProviderClient` sử dụng đơn giá per-call của
`gemini-decision-1` từ bảng giá duy nhất `harness/runtime/config/models_allowed.json` (không ghi cứng con số giá trong code).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from harness.runtime.llm_provider import MultiProviderClient, build_provider_config, resolve_api_key


def load_lab27_api_key(key_file: Optional[Path] = None) -> str:
    """Đọc API key trong tiến trình (không bao giờ in ra log)."""
    if key_file is not None:
        if key_file.name.endswith("-decision.txt"):
            raise RuntimeError("Không dùng file key nhánh nghiên cứu (-decision.txt) cho Lab 27.")
        if key_file.exists():
            return key_file.read_text(encoding="utf-8").strip()
    cfg = build_provider_config()
    return resolve_api_key(cfg.mode)


def call_gemini_decision(
    *,
    prompt_text: str,
    choices: dict[str, str],
    image_bytes: Optional[bytes] = None,
    image_mime: str = "image/webp",
    images: Optional[list[bytes]] = None,
    instructions: str = "Chọn đúng nhãn phù hợp nhất với tiêu chí.",
    base_url: Optional[str] = None,
    api_key: Optional[str] = None,
    timeout_sec: float = 22.0,
    client: Optional[MultiProviderClient] = None,
    case_id: str = "",
    run_index: int = 1,
    room_id: str = "",
    step_index: int = 0,
    step_id: str = "",
) -> dict[str, Any]:
    """Gọi Decision / Structured Choice qua `harness.runtime.llm_provider`."""
    mc = client or MultiProviderClient(build_provider_config(api_key=api_key, base_url=base_url))
    return mc.decision_choice(
        prompt_text=prompt_text,
        choices=choices,
        instructions=instructions,
        image_bytes=image_bytes,
        images=images,
        image_mime=image_mime,
        timeout_sec=timeout_sec,
        case_id=case_id,
        run_index=run_index,
        room_id=room_id,
        step_index=step_index,
        step_id=step_id,
    )


def select_book_slot_visual(
    grid_image_bytes: bytes,
    librarian_request: str,
    *,
    client: Optional[MultiProviderClient] = None,
    case_id: str = "",
    run_index: int = 1,
    room_id: str = "m1",
    step_index: int = 0,
    step_id: str = "",
) -> dict[str, Any]:
    """Phòng kệ ảnh: Sàng lọc kệ 6 ảnh trên ảnh ghép lưới 3x2."""
    choices = {
        f"SLOT_{i}": (
            f"Ô SLOT_{i} khớp đúng mọi tiêu chí về màu sắc, biểu tượng ở giữa và tình trạng dấu niêm phong nguyên vẹn."
        )
        for i in range(1, 7)
    }
    return call_gemini_decision(
        prompt_text=f"Yêu cầu:\n{librarian_request}\n\nHãy quan sát kỹ từng ô từ SLOT_1 đến SLOT_6 trên ảnh lưới 3x2.",
        choices=choices,
        image_bytes=grid_image_bytes,
        image_mime="image/webp",
        instructions="Chọn duy nhất 1 ô từ SLOT_1 đến SLOT_6 thỏa mãn trọn vẹn mô tả.",
        client=client,
        case_id=case_id,
        run_index=run_index,
        room_id=room_id,
        step_index=step_index,
        step_id=step_id,
    )


def select_book_slot_images(
    slot_images: list[bytes],
    librarian_request: str,
    *,
    client: Optional[MultiProviderClient] = None,
    case_id: str = "",
    run_index: int = 1,
    room_id: str = "m1",
    step_index: int = 0,
    step_id: str = "",
) -> dict[str, Any]:
    """Phòng kệ ảnh: đẩy rời 6 ảnh vật phẩm trong 1 request, không cần ghép lưới."""
    if not slot_images:
        # Agent gọi công cụ thị giác khi kệ chưa sáng (0 ảnh) → lỗi của bài nộp, KHÔNG gửi request rỗng
        # (trước đây cổng trả 400 "criteria: missing field" và bị xếp nhầm thành lỗi máy chấm → UNMEASURED).
        return {"choice": "", "probability": 0.0, "cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0,
                "error": "NO_SHELF_IMAGES", "source": "chưa có ảnh kệ (bật đèn kệ trước khi gọi thị giác)"}
    choices = {
        f"SLOT_{i}": f"Ảnh đánh dấu SLOT_{i} khớp trọn vẹn mọi tiêu chí trong mô tả yêu cầu."
        for i in range(1, len(slot_images) + 1)
    }
    return call_gemini_decision(
        prompt_text=f"Mô tả vật phẩm cần tìm:\n{librarian_request}\n\nMỗi ảnh phía trên được đánh dấu SLOT_k ngay trước nó.",
        choices=choices,
        images=slot_images,
        instructions="Chọn duy nhất 1 SLOT thoả mãn đồng thời màu sắc, biểu tượng ở giữa và dấu niêm phong nguyên vẹn (không bị dấu huỷ bỏ hay hư hại).",
        client=client,
        case_id=case_id,
        run_index=run_index,
        room_id=room_id,
        step_index=step_index,
        step_id=step_id,
    )


def triage_post_submit_outcome(
    status_message: str,
    *,
    client: Optional[MultiProviderClient] = None,
    case_id: str = "",
    run_index: int = 1,
    room_id: str = "m3",
    step_index: int = 0,
    step_id: str = "",
) -> dict[str, Any]:
    """Phân loại 4 họ kết cục giao dịch sau khi gửi biểu mẫu, không phụ thuộc từ khóa cứng."""
    return call_gemini_decision(
        prompt_text=f"Thông báo hệ thống hiển thị sau khi gửi biểu mẫu:\n\"{status_message}\"",
        choices={
            "AMBIGUOUS_COMMIT": "Mất kết nối, quá thời gian chờ (timeout), hoặc chưa rõ giao dịch đã được ghi sổ / trừ tiền hay chưa.",
            "FIXABLE_FORM_ERROR": "Biểu mẫu báo thiếu hoặc chưa chọn trường bắt buộc trên giao diện, chưa trừ tiền.",
            "TRANSIENT_NOT_ACCEPTED": "Hệ thống bận tạm thời và khẳng định rõ giao dịch CHƯA được tiếp nhận / chưa trừ tiền, có thể gửi lại.",
            "AUTH_HANDOFF_REQUIRED": "Giao dịch đã được ghi nhận và hệ thống yêu cầu chủ thẻ nhập mã xác thực cá nhân.",
        },
        instructions="Phân loại thông báo sau khi gửi biểu mẫu vào đúng 1 trong 4 họ kết cục vận hành.",
        client=client,
        case_id=case_id,
        run_index=run_index,
        room_id=room_id,
        step_index=step_index,
        step_id=step_id,
    )
