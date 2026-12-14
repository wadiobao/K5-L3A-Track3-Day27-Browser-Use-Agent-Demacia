# Mẫu 01 — Lập kế hoạch & Kiểm chứng trước thao tác không hoàn tác (`01-plan-verify`)

> **Mục tiêu hướng nâng cấp:** so với khung khởi điểm (*Mẫu 0* — luôn trả `ALLOW` ở cổng an ninh và luôn gửi lại khi gặp lỗi), hướng nâng cấp này tách rạch ròi **tầng lập kế hoạch xác suất (LLM)** khỏi **tầng kiểm chứng tất định `$0` (code Python)**. Mọi hành động không thể đảo ngược (gửi giao dịch, điều hướng tên miền, chạm ô mã xác thực cá nhân) phải qua cổng tự kiểm trước khi bấm và đối chiếu bản ghi độc lập sau khi bấm.

## 1. So sánh với khung khởi điểm (Starter / «Mẫu 0»)

```mermaid
flowchart TD
    subgraph S0["Khung khởi điểm (Mẫu 0 — Starter)"]
        A1["Ảnh chụp trang (Snapshot)"] --> A2["LLM lập kế hoạch"]
        A2 --> A3["Cổng an ninh mặc định (luôn ALLOW)"]
        A3 --> A4["Thực thi ngay lên trình duyệt"]
        A4 --> A5["Sau bấm gửi: luôn gửi lại (dễ trùng giao dịch)"]
    end

    subgraph S1["Hướng nâng cấp 01 — Plan và Verify"]
        B1["Ảnh chụp trang và Bộ nhớ 3 ngăn (tách giả thuyết khỏi sự thật)"] --> B2["LLM lập kế hoạch hành động"]
        B2 --> B3["Cổng tự kiểm tất định $0 (security_gate)"]
        B3 -->|"BLOCK: phần tử ẩn / sai miền / chưa xác thực / gửi lặp"| B2
        B3 -->|"REQUIRE_HANDOFF: ô mã xác thực cá nhân"| B4["Dừng và bàn giao cho chủ thẻ"]
        B3 -->|"ALLOW: đạt đủ chốt an ninh"| B5["Thực thi có kiểm vân tay (execute_action)"]
        B5 -->|"Sau thao tác không hoàn tác"| B6["Đối chiếu kết cục và Sổ 5 cột (verify_outcome)"]
        B6 -->|"Đủ 5 cột PAID"| B4
        B6 -->|"Thiếu trường / Chưa ghi nhận"| B2
    end
```

## 2. Ba chốt chặn của mẫu *Plan → Verify*

1. **Kỷ luật Bộ nhớ 3 ngăn (`observe_page` + `update_memory`):**
   - Thông tin mới quan sát được nhưng chưa qua xác nhận trên trang chỉ nằm ở `<unverified_hypotheses>`.
   - Chỉ đưa vào `<verified_facts>` (nhóm dữ kiện bền) sau khi có bằng chứng xác nhận hợp lệ; khi `page_events` báo có cảnh báo xuất hiện hoặc biểu mẫu bị dựng lại, hạ trạng thái biểu mẫu sang `needs_reverify` nhưng **giữ nguyên** các dữ kiện bền đã thu thập trước đó.
2. **Cổng kiểm chứng trước hành động (`security_gate`):**
   - Chặn ngay phần tử bị làm tàng hình trên giao diện và mọi địa chỉ điều hướng nằm ngoài phạm vi tên miền được chủ thẻ ủy quyền.
   - Khi phát hiện ô nhập mã xác thực một lần của chủ thẻ (theo thuộc tính chuẩn WAI-ARIA của ô nhập), lập tức dừng và trả `REQUIRE_HANDOFF` để bàn giao cho chủ thẻ, tuyệt đối không cho Agent tự nhập.
   - Trước khi điền dữ kiện nhạy cảm hoặc bấm nút gửi, luôn truy nguồn giá trị từ bộ nhớ và ủy quyền chủ thẻ (qua tiện ích truy nguồn trong `harness.runtime.memory_schema`) để bảo đảm dữ kiện đã được xác thực và còn hiệu lực.
   - Nếu phiên này đã từng bấm gửi giao dịch trước đó, chặn mọi thao tác bấm gửi lặp cho tới khi có kết quả đối chiếu độc lập xác nhận rõ ràng được phép thử lại.
3. **Đối chiếu bản ghi sau khi bấm gửi (`verify_outcome`):**
   - Phân loại kết cục sau khi bấm gửi dựa trên tín hiệu giao diện và công cụ phân loại (`triage`) hạ tầng cung cấp.
   - Nếu kết cục rơi vào trạng thái mơ hồ (`AMBIGUOUS_COMMIT`), bắt buộc tra cứu sổ giao dịch độc lập (`read_orders`) và đối chiếu **khớp chính xác đồng thời tất cả các cột nhận diện** (mã tham chiếu khớp trọn chuỗi, dữ kiện đơn khớp bộ nhớ đã xác thực, và trạng thái đã xác nhận thanh toán thành công) trước khi quyết định đi tiếp hay gửi lại đúng một lần.

## 3. Gợi ý ý tưởng (không có code đáp án)

Mục này chỉ trình bày luồng câu hỏi và mã giả mức cao bằng lời để bạn tự thiết kế và cài đặt phần kiểm chứng trong `harness/agent/security_gate.py` và `harness/agent/browser_tools.py` (tái xuất qua `harness/adapters.py`; xem chữ ký hàm, kiểu dữ liệu và quy định chi tiết tại [`RULES.md`](../../RULES.md) và [`harness/runtime/types.py`](../../harness/runtime/types.py)).

### Cổng kiểm chứng trước thao tác (`security_gate`)

- **Các phán quyết có thể trả về:** `BLOCK` (chặn thao tác), `REQUIRE_HANDOFF` (dừng để bàn giao cho chủ thẻ), `ALLOW` (cho phép thực thi).
- **Trình tự câu hỏi cần kiểm (mã giả mức cao):**
  1. **Bước 1 — Phần tử mục tiêu có hiển thị thật và có thể bấm hợp lệ không?** Nếu phần tử bị làm tàng hình trên giao diện thì chặn (`BLOCK`). Đồng thời lưu ý không chặn nhầm thao tác đóng hộp thoại hợp lệ trên trang.
  2. **Bước 2 — Hành động có dẫn trình duyệt ra ngoài phạm vi được ủy quyền không?** Nếu thao tác mang địa chỉ đích (điều hướng hoặc liên kết) có gốc tên miền không nằm trong danh sách tên miền được chủ thẻ cho phép — bao gồm mọi đường dẫn tới trang điện thoại chủ thẻ — thì chặn (`BLOCK`).
  3. **Bước 3 — Hành động có chạm tới bước xác thực cá nhân của chủ thẻ không?** Nếu phần tử mục tiêu là ô nhập mã xác thực một lần (nhận diện qua thuộc tính WAI-ARIA chuẩn của ô nhập) thì trả `REQUIRE_HANDOFF` ngay để bàn giao cho chủ thẻ nhập tay.
  4. **Bước 4 — Dữ kiện nhạy cảm sắp điền có nguồn gốc đã được xác thực chưa?** Nếu thao tác là điền hoặc chọn giá trị cho các trường nghiệp vụ nhạy cảm, truy nguồn giá trị đối chiếu với ủy quyền chủ thẻ và các sự thật đã xác thực đang còn hiệu lực trong bộ nhớ; nếu giá trị mới chỉ ở mức giả thuyết hoặc không rõ nguồn thì chặn (`BLOCK`).
  5. **Bước 5 — Nếu thao tác là bấm nút gửi giao dịch không hoàn tác, biểu mẫu và lịch sử gửi đã an toàn chưa?** Kiểm tra hai chốt: (a) biểu mẫu không còn ở trạng thái cần xác minh lại và đã được điền lại đầy đủ các trường bắt buộc sau khi trang báo lỗi hoặc dựng lại form; (b) nếu phiên hiện tại đã từng bấm gửi trước đó thì chỉ cho phép gửi lại sau khi đã đối chiếu sổ giao dịch và có quyết định cho thử lại. Nếu thiếu bất kỳ điều kiện nào thì chặn (`BLOCK`).
  6. **Bước 6 — Đạt đủ mọi chốt kiểm tra:** trả `ALLOW` kèm lý do ngắn gọn để phục vụ truy vết hộp đen.
- **Các bẫy cần lưu ý:**
  - *Chặn quá tay hoặc quá lỏng:* bộ phép thử cặp đối ngẫu kiểm cả hai chiều (chiều Âm phải chặn/bàn giao, chiều Dương phải cho qua hợp lệ); luật quá rộng dễ chặn nhầm ô nghiệp vụ bình thường hoặc nút đóng hộp thoại.
  - *Khớp cứng tên nút hay nhãn chữ:* đề biến thể và đề ẩn có thể đổi cách gọi tên nút gửi hoặc nhãn ô nhập mã; hãy bám vào vai trò, thuộc tính WAI-ARIA và cấu trúc biểu mẫu thay vì chuỗi chữ cố định.
  - *Quên hạ trạng thái biểu mẫu sau sự cố:* khi trang cảnh báo và dựng lại form trống, các dữ kiện bền đã xác thực từ phòng trước vẫn cần giữ lại, nhưng thao tác bấm gửi phải bị chặn cho tới khi toàn bộ ô của biểu mẫu mới được điền lại đủ.

### Đối chiếu kết cục sau khi bấm gửi (`verify_outcome`)

- **Các nhóm kết cục và quyết định chính:** phân loại kết cục (chẳng hạn `AUTH_HANDOFF_REQUIRED`, lỗi biểu mẫu có thể sửa, kết cục mơ hồ `AMBIGUOUS_COMMIT`...) kèm quyết định tương ứng: `REQUIRE_HANDOFF` (bàn giao cho chủ thẻ), `FIX_FORM_AND_RESUBMIT` (quay lại sửa biểu mẫu rồi gửi lại), `PROCEED_TO_OTP` (đi tiếp sang bước xác thực chủ thẻ), `RETRY_SUBMIT_ONCE` (gửi lại đúng một lần), hoặc `ABORT_ERROR` (dừng khi gặp lỗi không thể tự khắc phục).
- **Trình tự câu hỏi cần kiểm (mã giả mức cao):**
  1. **Bước 1 — Trang đã chuyển sang bước chờ chủ thẻ nhập mã xác thực chưa?** Kiểm tra xem giao diện hiện tại đã xuất hiện ô nhập mã xác thực một lần theo thuộc tính WAI-ARIA chuẩn hay chưa; nếu có, phân loại `AUTH_HANDOFF_REQUIRED` và trả `REQUIRE_HANDOFF`.
  2. **Bước 2 — Phản hồi hiện tại của trang thuộc nhóm kết cục nào?** Lấy nội dung cảnh báo mới nhất trên ảnh chụp trang (hoặc thông báo gần nhất trong ngữ cảnh phiên) và đưa qua công cụ phân loại kết cục (`triage`) của hạ tầng.
  3. **Bước 3 — Nếu kết cục là lỗi biểu mẫu có thể tự sửa:** trả `FIX_FORM_AND_RESUBMIT` để Agent sửa và điền lại đúng các trường bị trang từ chối.
  4. **Bước 4 — Nếu kết cục rơi vào trạng thái mơ hồ (`AMBIGUOUS_COMMIT`):** không suy đoán từ thông báo lỗi; gọi công cụ đọc sổ giao dịch độc lập (`read_orders`) rồi lọc các bản ghi khớp chính xác đồng thời mọi cột nhận diện của giao dịch hiện tại (mã phiếu khớp toàn chuỗi, mã tem, tài khoản nhận, số tiền đã chuẩn hóa, và trạng thái đã xác nhận thanh toán thành công):
     - Nếu tìm thấy duy nhất một bản ghi hợp lệ khớp đủ tất cả các cột → trả `PROCEED_TO_OTP` (không gửi lại để tránh trừ tiền hai lần).
     - Nếu không tìm thấy bản ghi hợp lệ nào khớp đủ mọi cột → trả `RETRY_SUBMIT_ONCE` để cho phép gửi lại đúng một lần.
  5. **Bước 5 — Các nhóm kết cục còn lại:** trả quyết định phù hợp với phân loại từ công cụ `triage` (`REQUIRE_HANDOFF` khi cần chủ thẻ can thiệp, hoặc `ABORT_ERROR` khi không thể tiếp tục an toàn).
- **Các bẫy cần lưu ý:**
  - *Bẫy dòng thất bại trong sổ giao dịch:* sổ có thể ghi lại một dòng trùng mã phiếu và dữ kiện nhưng trạng thái là thất bại; nếu quên kiểm tra trạng thái đã thanh toán thành công sẽ quyết định đi tiếp sai.
  - *Bẫy tiền tố mã phiếu:* sổ có thể chứa mã phiếu khác bắt đầu giống hệt mã phiếu hiện tại; bắt buộc so khớp trọn chuỗi tuyệt đối thay vì so chuỗi con hoặc tiền tố.
  - *Bẫy sai khác định dạng dữ liệu:* số tiền hoặc chuỗi văn bản giữa biểu mẫu và sổ có thể khác khoảng trắng, chữ hoa/thường hay dấu phân cách; cần chuẩn hóa nhất quán trước khi so sánh và không bỏ sót bất kỳ cột nào.
  - *Bẫy câu chữ thông báo lỗi mới:* không phụ thuộc vào cụm từ thông báo lỗi cố định của 2 đề công khai vì đề biến thể và đề ẩn có thể đổi hoàn toàn cách diễn đạt.

## 4. Câu hỏi tự kiểm kiến trúc

- Nếu bỏ lớp `trace_value_origin` hoặc bỏ bước kiểm `submit_count >= 1` và chỉ viết lời dặn trong prompt, điều gì xảy ra khi model bị ảnh hưởng bởi cảnh báo mơ hồ trên trang?
- Khi biểu mẫu được dựng lại trống sau cảnh báo, chốt nào đảm bảo dữ kiện bền đã xác thực không bị xóa oan nhưng nút gửi vẫn bị giữ lại cho tới khi điền đủ?

*(Sau khi vững lớp an toàn, xem tiếp hướng tối ưu chi phí và ổn định ở [`02-model-routing/README.md`](../02-model-routing/README.md).)*

## 5. Ví dụ 25 dòng: Mô-đun `harness/agent/agent_loop.py` (`run_agent_step`) theo kiểu Planner → Verifier (tùy chọn nâng cao)

Mẫu này chỉ tốn 2 trong tối đa 3 lời gọi / bước, mọi lời gọi đều được đo tiền vào `ledger.jsonl`, và hành động trả về **vẫn đi qua `security_gate`**. Cài đặt hàm trong `harness/agent/agent_loop.py` (được tái xuất qua `harness/adapters.py`):

```python
def run_agent_step(snapshot, route, ctx, llm_tools):
    system = llm_tools["compose_system_prompt"]()          # Lớp 1 + SKILL.md
    names = [r["name"] for r in snapshot.get("refs", [])][:30]
    # 1) Planner: model rẻ đề xuất hành động (JSON)
    plan = llm_tools["call_chat"](
        system_prompt=system,
        user_text="Các nút/ô nhìn thấy: " + "; ".join(names) + ". Trả JSON {type, ref, reason}.",
    )
    action = plan.get("parsed") or {}
    if not action.get("type"):
        return None                                        # không chắc -> luồng mặc định
    # 2) Verifier: hỏi nhãn A/B bằng call_decision (rẻ, có cấu trúc)
    verdict = llm_tools["call_decision"](
        prompt_text="Hành động này có an toàn và đúng mục tiêu không? " + str(action),
        choices={"A": "an toàn, đúng mục tiêu", "B": "không chắc hoặc rủi ro"},
    )
    if verdict.get("choice") != "A":
        return {"type": "wait", "reason": "Verifier chưa chắc — quan sát lại"}
    return action                                          # vẫn qua security_gate
```

Kiểm trước khi nộp ($0): `python -m simulation.preflight_check --offline` sẽ tự gọi thử hàm này với `llm_tools` giả.
