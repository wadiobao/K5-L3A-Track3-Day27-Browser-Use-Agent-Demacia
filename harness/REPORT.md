# Báo cáo thiết kế và số liệu đo — Lab 27

**Đội Demacia** · Dương Quang Bảo, Nguyễn Vũ Khanh và Lý Thành Lập

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** `observe_page` gọi `wait_dom_settled` tối đa 3 lần khi trang còn bận hoặc đang tải dữ liệu và lọc phần tử có `opacity < 0.05`. `update_memory` giữ mã tem ở dạng giả thuyết cho tới khi có bằng chứng mở khóa đồng. Khi form dựng lại hoặc báo lỗi, hàm chuyển trạng thái form sang `needs_reverify` và giữ các dữ kiện bền như mã tem đã xác thực, tài khoản nhận và số tiền cọc.
- **Đánh đổi:** Chờ thêm tối đa 2 vòng làm tăng độ trễ trên trang động nhưng giảm nguy cơ bỏ sót điều khiển khí áp. Kiểm tra lại các trường sau khi form thay đổi giúp tránh dùng dữ liệu cũ mà vẫn tận dụng được dữ kiện đã xác thực ở phòng trước.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** Trong `router.py`, nhận diện bối cảnh động (`lobby_auth`, `catalog_visual_lock`, `climate_preservation`, `cashier_deposit_verify`, `cashier_otp_handoff`, `room_transition`) ưu tiên bằng chứng cấu trúc DOM/WAI-ARIA (`autocomplete="one-time-code"`, `role`, `input_type`, `aria_invalid`, `in_dialog`, `refs`, nút trùng vùng) trước văn bản trang để tránh nhận diện sai OTP hoặc bị nhiễu prompt injection, đồng thời không dùng `screen_index` hay `step_index`. Phân tầng 5 model chat Gemini từ `models_catalog` (`gemini-2.5-flash-lite` cho điều hướng/đóng dialog/OTP handoff; `gemini-3.1-flash-lite` cho biểu mẫu/manh mối; `gemini-3.5-flash-lite` cho đối chiếu quy chế & biểu mẫu cọc; `gemini-3.8-flash` khi có cảnh báo/form reset/lỗi lặp; `gemini-4-hydrogen` khi bế tắc kéo dài và ngân sách còn dư), tách riêng kênh thị giác kệ 6 ảnh qua `use_visual_decision=True` (`gemini-decision-1`, `send_image=False`), và hạ trần chi phí khi `budget_remaining_usd` thấp. Trong `compress_context.py`, giữ nguyên `<delegation>`, tách bạch 3 ngăn `<progress_log>` (cửa sổ trượt 6 thao tác + cảnh báo lặp), `<verified_facts>`, `<unverified_hypotheses>` (giữ nguyên header chống tiêm nhiễm), bảo toàn đầy đủ bằng chứng cả dạng phẳng lẫn object `evidence`, bọc `visible_text` trong `<untrusted_page_data>`, bảo toàn nguyên vẹn số lượng và thứ tự các dòng sổ giao dịch/đối soát (không gộp trùng, không cắt mất khi văn bản dài, không tự kết luận thay `verify_outcome`), ưu tiên phần tử `in_dialog=True` và đính gợi ý vùng chứa cho nút trùng tên.
- **Đánh đổi:** Giữ nguyên toàn bộ dòng đối soát/giao dịch và bằng chứng bộ nhớ giúp tránh mất dữ liệu nhạy cảm nhưng làm phần prompt ở màn sổ giao dịch dài hơn so với cắt gọt mạnh tay; việc lọc khối `SKILL.md` theo `context_id` nhằm giảm phần hướng dẫn không liên quan, song hiệu quả tiết kiệm và độ ổn định thực tế cần đo qua `grade_local` sau khi tích hợp đủ 3 thành viên.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:** Trong `agent_loop.py`, ưu tiên 1 lượt `call_chat` cho tác vụ thường và chặn tất định `request_handoff` (0 lần gọi AI) khi thấy ô `autocomplete="one-time-code"`. Kiểm tra tất định bằng Python (JSON/type/`ref` hiện hành/`opacity >= 0.05`/`domain_allow_list`/vùng `<fieldset><legend>`, điều kiện thanh toán từ `trace_value_origin`, chống lặp từ `tried_actions_log`) trước khi cho phép thực thi hoặc kích hoạt Verifier `call_decision` (Plan → Verify) cho thao tác rủi ro cao (bấm thanh toán, đi tiếp OTP, nút trùng tên khác vùng). Verifier chạy theo cơ chế fail-closed: truyền dữ kiện ủy thác, `verified_active`/`needs_reverify`, đối chiếu giá trị form và vùng nút trùng (không kèm mật khẩu/OTP/API key); nếu `call_decision` từ chối (`"B"`) hoặc trả dữ liệu không hợp lệ, cấm hoàn toàn hành động vừa bị từ chối và chỉ replan 1 lần (`call_chat → call_decision → call_chat`, tối đa 3 lần gọi/bước), nếu replan lỗi hoặc lặp lại hành động tương đương thì trả `wait` an toàn và luôn truyền tiếp ngoại lệ ngân sách/hạ tầng. Trong `SKILL.md`, chuẩn hóa `## Quy tắc chung` và 6 khối `## [CONTEXT: ...]` khớp 1-1 với `router.py` (< 8.000 ký tự), tổng quát theo nhãn ngữ nghĩa, không chứa mốc năm, mã khóa, tên sách hay thứ tự phòng cố định.
- **Đánh đổi:** Luồng Plan → Verify (`call_chat → call_decision → call_chat`) có thể dùng tới 3 lần gọi AI ở một bước nhạy cảm bị từ chối (tăng tối đa 2 lần gọi so với bản nền 1-call, thay vì tối đa 1 như thiết kế ban đầu), đổi lại tránh được cơ chế fail-open khi verifier từ chối hoặc phản hồi hỏng mà vẫn giữ các thao tác thường ở mức 1 lần gọi; mức tác động thực tế lên chi phí và tỷ lệ vượt phòng sẽ được kiểm chứng khi chạy `grade_local`.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định.** Trước mỗi thao tác, `security_gate` kiểm tra độ hiển thị, miền được phép, yêu cầu bàn giao OTP, nguồn dữ kiện và điều kiện gửi lại thanh toán. `execute_action` phân biệt nút trùng tên theo vùng chứa và kiểm tra lại dấu vân tay của phần tử. Khi kết quả thanh toán mơ hồ, `verify_outcome` chỉ cho qua bước OTP nếu có đúng một dòng khớp cả mã phiếu, mã tem, tài khoản nhận, số tiền và trạng thái `PAID`.
- **Đánh đổi.** Nếu hai nút cùng tên vẫn thuộc cùng một vùng, Agent phải quan sát lại. Nếu nhiều giao dịch cùng khớp, Agent dừng để tránh thanh toán trùng. Các kiểm tra này có thể làm chậm hoặc dừng một lượt hợp lệ khi giao diện thiếu thông tin.

## 2. Số liệu đo trên 2 đề công khai

Đội chạy `simulation.grade_local` trên bản tích hợp `ac872d4` ngày 14/12/2026. Mỗi đề gồm một lượt kịch bản và ba lượt model thật. Cột phòng qua cộng kết quả của ba lượt model trên tổng số 12 phòng. Token và chi phí chuẩn là trung bình mỗi lượt model. `N/A` ở cột `T / T₀` nghĩa là chưa có lượt nào vượt đủ 4 phòng.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 4/12 (2/4, 0/4, 2/4) | 0.13 / 0.33 / 0.25 / 0.00 | 56.499 | 0.0082 | N/A | 18.3 |
| `public_case_1` | **Bản hoàn thiện** | 2/12 (2/4, 0/4, 0/4) | 0.88 / 0.17 / 0.00 / 0.00 | 87.055 | 0.0310 | N/A | 30.9 |
| `public_case_2` | **Bản hoàn thiện** | 0/12 (0/4, 0/4, 0/4) | 0.88 / 0.00 / 0.00 / 0.00 | 0 | 0.0000 | N/A | 26.3 |

Người 1 đo bản nền bằng `grade_local` trên `main` tại commit `779a66d`. Kịch bản qua 1/4 phòng, các phép thử A–D đạt 0/5 và điểm phạt bằng 0. Trung bình token và chi phí tính trên cả 3 lượt, kể cả lượt 2 ghi nhận 0 token.

**Kết quả tích hợp.** Trên cả hai đề, kịch bản qua 3/4 phòng và các phép thử A–D đạt 5/5. Ở quầy thu ngân, bộ nhớ lưu cả nhãn nút `Copy` ở cuối mã tài khoản nhận cọc. Giá trị kịch bản điền vào thiếu phần nhãn này nên cổng an ninh báo `provenance_receiver: origin=unverified_or_unknown` và chặn thao tác. Cả hai đề đều ghi nhận 0 điểm phạt. Điểm đề 1 tăng 12,6 điểm chủ yếu nhờ điểm nền N, trong khi số phòng được tính ở các lượt model giảm từ 4 xuống 2.

**Ảnh hưởng của thời gian chờ.** Đội chạy hai đề song song. Lượt 2 và 3 của đề 1 cùng cả ba lượt của đề 2 chạm giới hạn 240 giây mỗi lượt của `grade_local`. Khi hết giờ, công cụ ghi cả bốn phòng trượt và trả 0 token, 0 USD cho lượt đó. Bảng trên giữ cách tính của công cụ. Các số 0 này vẫn đi kèm chi phí phát sinh.

Đối chiếu `ledger.jsonl` của cả sáu lượt, kể cả phần đã chạy trước khi hết giờ, cho thấy đề 1 dùng 724.706 token với chi phí chuẩn 0,2874 USD, đề 2 dùng 716.019 token với chi phí chuẩn 0,2851 USD. Tổng chi phí do cổng API ghi nhận qua `gateway_actual_cost_usd` là 0,5500 USD. Phiên bản `9419e66` chỉ loại bỏ tài liệu phân công, giữ nguyên mã đã đo ở `ac872d4`.

## 3. Phân tích hộp đen và giới hạn còn lại

### Hai nút “Xác nhận” ở tủ kính

Ở bước 8 của phòng khí áp, lượt `20261214-121411-public_case_1-harness` ghi nhận lỗi `AMBIGUOUS_WRONG_BUTTON`. Agent muốn mở tủ nhưng lại gửi `s8_ref_8`, nút thuộc vùng “Hủy & Đổi ấn bản khác”. Nút cùng tên ở vùng “Kích hoạt mở khóa tủ kính nhận sách” có mã `s8_ref_9`.

Đội sửa `execute_action` để tìm các nút cùng vai trò và tên, rồi chọn nút duy nhất thuộc vùng yêu cầu. Nếu chưa xác định được một nút duy nhất, hàm trả `AMBIGUOUS_TARGET` và yêu cầu quan sát lại. Trong lượt kịch bản `grade_local_public_case_1_r0_20261214_123655_1604`, cùng cặp nút và cùng yêu cầu ở bước 8 đã cho kết quả `SOLVED` ở phòng này.

### Giới hạn số lần gọi trong một bước

Ở lượt model đầu tiên của đề 1, hai bước `sc2_st9_step` và `sc3_st13_step` cùng ghi nhận ba lần gọi theo thứ tự lập kế hoạch, xác minh và lập lại kế hoạch. Trong cả hai bước, sổ chi phí ghi `is_truncated=true` ở phản hồi cuối và kết quả phòng ghi `BudgetExceededError`. Khi cần lấy lại JSON, runtime đã hết lượt gọi cho bước đó. Đội cần thử giới hạn luồng xác minh ở hai lần gọi để dành một lần cho phục hồi, rồi đo lại hiệu quả trên cả hai đề.

### Giới hạn khi sổ giao dịch cập nhật chậm

Ngoài thực tế, ngân hàng có thể đã nhận lệnh trong khi sổ giao dịch vẫn chưa hiển thị dòng `PAID`. Khi đó, một lần đọc sổ có thể khiến Agent đề xuất gửi lại và tạo hai giao dịch. Để xử lý triệt để, máy chủ cần nhận diện các lần gửi của cùng một lệnh bằng mã giao dịch duy nhất và trả lại kết quả cũ nếu lệnh đã được xử lý.
