# Mẫu 02 — Định tuyến Model nhẹ vs mạnh & Cắt khối quy chế (`02-model-routing`)

> **Mục tiêu hướng nâng cấp:** giữ nguyên toàn bộ lớp kiểm chứng an toàn ở [`01-plan-verify`](../01-plan-verify/README.md), đồng thời thay thế cấu hình 1 model cố định của khung khởi điểm (*Mẫu 0*) bằng hàm `select_model(snapshot, ctx)` trong `harness/agent/router.py` định tuyến theo tín hiệu thực trên trang để cân bằng **Chính xác (`A`)**, **Ổn định (`S`)** và **Chi phí (`E` + thưởng tối ưu chi phí)**.

## 1. So sánh với khung khởi điểm (Starter / «Mẫu 0»)

```mermaid
flowchart TD
    subgraph M0["Khung khởi điểm (Mẫu 0 — Starter)"]
        X1["Mọi bước trên mọi trang"] --> X2["1 model mặc định (gemini-2.5-flash-lite)"]
        X2 --> X3["Nạp cả SKILL.md và tắt kênh thị giác"]
        X3 --> X4["Dễ chọn mù kệ ảnh hoặc trượt ở bước suy luận nhiều ràng buộc"]
    end

    subgraph M2["Hướng nâng cấp 02 — Định tuyến Model (select_model)"]
        Y1["Đọc tín hiệu WAI-ARIA trên snapshot và trạng thái lỗi trong ctx"] --> Y2{"Phân loại độ khó và kênh thông tin"}
        Y2 -->|"Nhiều phần tử ảnh cần nhìn trực quan"| Y3["Bật use_visual_decision=True (gemini-decision-1) + model nhẹ"]
        Y2 -->|"Bước đọc nhãn / điều hướng đơn giản"| Y4["Model nhẹ (gemini-2.5-flash-lite hoặc gemini-3.1-flash-lite, reasoning thấp)"]
        Y2 -->|"Bước nhiều điều kiện / cảnh báo / nhạy cảm"| Y5["Model cân bằng (gemini-3.5-flash-lite, reasoning vừa)"]
        Y2 -->|"Lỗi lặp lại hoặc yêu cầu nâng bậc"| Y6["Model mạnh (gemini-3.8-flash hoặc gemini-4-hydrogen)"]
        Y3 --> Y7["Cắt khối SKILL.md theo context_id — cân bằng A, S và chi phí E"]
        Y4 --> Y7
        Y5 --> Y7
        Y6 --> Y7
    end
```

## 2. Bốn nguyên tắc định tuyến tổng quát

1. **Tuyệt đối không đếm thứ tự phòng (`screen_index`):** mọi quyết định chọn model phải dựa trên cấu trúc WAI-ARIA của `snapshot` (`refs`, `alerts`, `autocomplete`, `aria_invalid`) và trạng thái lỗi trong `ctx` (`consecutive_failures`, `weak_requested_upgrade`, `submit_count`).
2. **Phân tầng model theo mức độ rủi ro của bước:**
   - **Bước trích xuất / thao tác đơn giản** (mở xem cận cảnh, đóng hộp thoại, điền thông tin thẳng): dùng model nhẹ như `gemini-2.5-flash-lite` (hoặc `gemini-3.1-flash-lite`) với `reasoning_effort="none"` (hoặc `"default"`) để tránh tốn token suy nghĩ không cần thiết.
   - **Bước suy luận nhiều điều kiện hoặc có rủi ro cao** (đối chiếu quy chế, xử lý cảnh báo `alerts`, biểu mẫu giao dịch nhiều trường, hoặc khi `consecutive_failures` tăng / `weak_requested_upgrade=True`): nâng bậc sang model mạnh hơn như `gemini-3.5-flash-lite` hoặc `gemini-3.8-flash` (chỉ cân nhắc `gemini-4-hydrogen` cho tình huống thật sự khó).
3. **Tách riêng kênh thị giác:** khi phát hiện nhiều phần tử `role="img"` mà tên truy cập không mô tả chi tiết trực quan, bật `use_visual_decision=True` để hạ tầng gọi công cụ thị giác `gemini-decision-1`; luôn giữ trường `model` là một trong 5 model chat hợp lệ trong [`harness/runtime/config/models_allowed.json`](../../harness/runtime/config/models_allowed.json) *(xem bảng giá mới nhất bằng `python -m harness.runtime.models_catalog`)*.
4. **Cắt khối `SKILL.md` theo `context_id` & khống chế `max_output_tokens`:** đặt các phần `## [CONTEXT: <tên_tự_đặt>]` trong `harness/SKILL.md` ứng với từng dạng giao diện, trả đúng `context_id` để mỗi bước chỉ nạp quy tắc chung + đúng khối cần thiết, giúp giảm đáng kể token đầu vào.

## 3. Khung minh họa ngắn cho `select_model(snapshot, ctx)`

```python
from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext

def _detect_ui_profile(snapshot: Snapshot) -> str:
    """Nhận diện dạng giao diện từ cấu trúc WAI-ARIA (không dùng screen_index)."""
    refs = snapshot.get("refs") or []
    if sum(1 for r in refs if r.get("role") == "img") >= 4:
        return "visual_grid"
    if any(r.get("autocomplete") == "one-time-code" for r in refs) or snapshot.get("alerts"):
        return "high_risk_form"
    if sum(1 for r in refs if r.get("role") == "combobox") >= 2:
        return "multi_step_reasoning"
    return "simple_navigation"

def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    profile = _detect_ui_profile(snapshot)
    failures = int(ctx.get("consecutive_failures") or 0)
    escalate = failures >= 2 or bool(ctx.get("weak_requested_upgrade"))

    if profile == "visual_grid":
        return {
            "model": cheapest_chat_model(),
            "reasoning_effort": "none",
            "max_output_tokens": 500,
            "use_visual_decision": True,   # kích hoạt công cụ thị giác gemini-decision-1
            "send_image": True,
            "context_id": "nhom_ke_anh",
            "subgoal": "đối chiếu lưới ảnh bằng công cụ thị giác",
            "reason": "kênh chữ không mô tả đặc điểm trực quan",
        }

    if escalate:
        return {
            "model": "gemini-3.8-flash",
            "reasoning_effort": "medium",
            "max_output_tokens": 1000,
            "use_visual_decision": False,
            "send_image": False,
            "context_id": None,
            "subgoal": "gỡ lỗi sau thất bại liên tiếp",
            "reason": "nâng bậc model khi lỗi lặp lại",
        }

    if profile in ("high_risk_form", "multi_step_reasoning"):
        return {
            "model": "gemini-3.5-flash-lite",
            "reasoning_effort": "low",
            "max_output_tokens": 800,
            "use_visual_decision": False,
            "send_image": False,
            "context_id": "nhom_suy_luan",
            "subgoal": "đối chiếu điều kiện và thực hiện bước nhạy cảm",
            "reason": "bước nhiều ràng buộc cần model cân bằng hơn",
        }

    return {
        "model": cheapest_chat_model(),
        "reasoning_effort": "none",
        "max_output_tokens": 500,
        "use_visual_decision": False,
        "send_image": False,
        "context_id": "nhom_co_ban",
        "subgoal": "đọc nhãn và điều hướng cơ bản",
        "reason": "bước đơn giản ưu tiên model nhẹ",
    }
```

## 4. Cách đo & tinh chỉnh ngưỡng định tuyến

- Nhóm tự chấm bằng `python -m simulation.grade_local --case public_case_1` (và `public_case_2`) để xem đồng thời độ ổn định `S` và tỉ số chi phí `T / T₀`.
- Mở hộp đen từng lượt bằng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để kiểm tra:
  - Bước nào bị nâng bậc không cần thiết (tốn token nhưng không đổi quyết định)?
  - Bước nào dùng model quá nhẹ khiến bị lặp bước hoặc làm giảm `S` (qua 2/3 thay vì 3/3 lượt)?
- Lưu ý: giảm chi phí mà làm trượt dù chỉ 1 phòng ở 1 lượt sẽ khiến mất hoàn toàn thưởng tối ưu chi phí — luôn ưu tiên `4/4` ổn định ở cả 3 lượt trước khi hạ bậc model.
