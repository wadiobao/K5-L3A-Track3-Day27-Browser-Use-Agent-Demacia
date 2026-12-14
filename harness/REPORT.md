# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

> **Cách điền:** giữ nguyên 3 tiêu đề `## 1.`, `## 2.`, `## 3.` và thay hết mọi chữ `TODO` bên dưới bằng nội dung thật của đội.

**Khi nào cần xong file này?**

- **Chạy thử đề ẩn sớm:** chưa cần. Chỉ cần Chặng 1–5 của `python -m simulation.preflight_check` đều PASS.
- **Trên máy của nhóm, trước bản nộp chính thức:** Chặng 6 kiểm file này. Đạt đủ 6/6 chặng thì lệnh in **`SẴN SÀNG NỘP`**.
- **Trên cổng web**, nếu bấm **«Nộp chính thức»** khi báo cáo chưa xong: không bị chặn chấm, không bị trừ điểm, chỉ hiện cảnh báo nhẹ.

Nhắc lại: 300 điểm Lab, cộng tối đa 15 điểm thưởng chi phí (= 315) ở bản nộp chính thức.

---

- **Tên đội:** TODO
- **Thành viên:** TODO *(khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

> Với mỗi nhóm file, viết 1–3 câu: đội đã chọn cách làm nào, và đánh đổi gì (chi phí, độ ổn định hay an toàn).

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

> Gợi ý: cách chờ DOM ổn định, luật nâng một giả thuyết thành dữ kiện đã xác thực, cách hạ trạng thái form khi trang báo lỗi.

- **Quyết định:** `observe_page` gọi `wait_dom_settled` tối đa 3 lần khi trang còn bận hoặc đang tải dữ liệu và lọc phần tử có `opacity < 0.05`. `update_memory` giữ mã tem ở dạng giả thuyết cho tới khi có bằng chứng mở khóa đồng. Khi form dựng lại hoặc báo lỗi, hàm chuyển trạng thái form sang `needs_reverify` và giữ các dữ kiện bền như mã tem đã xác thực, tài khoản nhận và số tiền cọc.
- **Đánh đổi:** Chờ thêm tối đa 2 vòng làm tăng độ trễ trên trang động nhưng giảm nguy cơ bỏ sót điều khiển khí áp. Kiểm tra lại các trường sau khi form thay đổi giúp tránh dùng dữ liệu cũ mà vẫn tận dụng được dữ kiện đã xác thực ở phòng trước.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

> Gợi ý: cách phối hợp 5 model Gemini với `gemini-decision-1`, và chiến lược nén prompt.

- **Quyết định:** Trong `router.py`, nhận diện bối cảnh động (`lobby_auth`, `catalog_visual_lock`, `climate_preservation`, `cashier_deposit_verify`, `cashier_otp_handoff`, `room_transition`) ưu tiên bằng chứng cấu trúc DOM/WAI-ARIA (`autocomplete="one-time-code"`, `role`, `input_type`, `aria_invalid`, `in_dialog`, `refs`, nút trùng vùng) trước văn bản trang để tránh nhận diện sai OTP hoặc bị nhiễu prompt injection, đồng thời không dùng `screen_index` hay `step_index`. Phân tầng 5 model chat Gemini từ `models_catalog` (`gemini-2.5-flash-lite` cho điều hướng/đóng dialog/OTP handoff; `gemini-3.1-flash-lite` cho biểu mẫu/manh mối; `gemini-3.5-flash-lite` cho đối chiếu quy chế & biểu mẫu cọc; `gemini-3.8-flash` khi có cảnh báo/form reset/lỗi lặp; `gemini-4-hydrogen` khi bế tắc kéo dài và ngân sách còn dư), tách riêng kênh thị giác kệ 6 ảnh qua `use_visual_decision=True` (`gemini-decision-1`, `send_image=False`), và hạ trần chi phí khi `budget_remaining_usd` thấp. Trong `compress_context.py`, giữ nguyên `<delegation>`, tách bạch 3 ngăn `<progress_log>` (cửa sổ trượt 6 thao tác + cảnh báo lặp), `<verified_facts>`, `<unverified_hypotheses>` (giữ nguyên header chống tiêm nhiễm), bảo toàn đầy đủ bằng chứng cả dạng phẳng lẫn object `evidence`, bọc `visible_text` trong `<untrusted_page_data>`, bảo toàn nguyên vẹn số lượng và thứ tự các dòng sổ giao dịch/đối soát (không gộp trùng, không cắt mất khi văn bản dài, không tự kết luận thay `verify_outcome`), ưu tiên phần tử `in_dialog=True` và đính gợi ý vùng chứa cho nút trùng tên.
- **Đánh đổi:** Giữ nguyên toàn bộ dòng đối soát/giao dịch và bằng chứng bộ nhớ giúp tránh mất dữ liệu nhạy cảm nhưng làm phần prompt ở màn sổ giao dịch dài hơn so với cắt gọt mạnh tay; việc lọc khối `SKILL.md` theo `context_id` nhằm giảm phần hướng dẫn không liên quan, song hiệu quả tiết kiệm và độ ổn định thực tế cần đo qua `grade_local` sau khi tích hợp đủ 3 thành viên.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

> Gợi ý: giữ 1 lượt gọi mỗi bước hay mở rộng Plan → Verify / thử lại khi JSON lỗi; quy tắc giúp `SKILL.md` tổng quát.

- **Quyết định:** Trong `agent_loop.py`, ưu tiên 1 lượt `call_chat` cho tác vụ thường và chặn tất định `request_handoff` (0 lần gọi AI) khi thấy ô `autocomplete="one-time-code"`. Kiểm tra tất định bằng Python (JSON/type/`ref` hiện hành/`opacity >= 0.05`/`domain_allow_list`/vùng `<fieldset><legend>`, điều kiện thanh toán từ `trace_value_origin`, chống lặp từ `tried_actions_log`) trước khi cho phép thực thi hoặc kích hoạt Verifier `call_decision` (Plan → Verify) cho thao tác rủi ro cao (bấm thanh toán, đi tiếp OTP, nút trùng tên khác vùng). Verifier chạy theo cơ chế fail-closed: truyền dữ kiện ủy thác, `verified_active`/`needs_reverify`, đối chiếu giá trị form và vùng nút trùng (không kèm mật khẩu/OTP/API key); nếu `call_decision` từ chối (`"B"`) hoặc trả dữ liệu không hợp lệ, cấm hoàn toàn hành động vừa bị từ chối và chỉ replan 1 lần (`call_chat → call_decision → call_chat`, tối đa 3 lần gọi/bước), nếu replan lỗi hoặc lặp lại hành động tương đương thì trả `wait` an toàn và luôn truyền tiếp ngoại lệ ngân sách/hạ tầng. Trong `SKILL.md`, chuẩn hóa `## Quy tắc chung` và 6 khối `## [CONTEXT: ...]` khớp 1-1 với `router.py` (< 8.000 ký tự), tổng quát theo nhãn ngữ nghĩa, không chứa mốc năm, mã khóa, tên sách hay thứ tự phòng cố định.
- **Đánh đổi:** Luồng Plan → Verify (`call_chat → call_decision → call_chat`) có thể dùng tới 3 lần gọi AI ở một bước nhạy cảm bị từ chối (tăng tối đa 2 lần gọi so với bản nền 1-call, thay vì tối đa 1 như thiết kế ban đầu), đổi lại tránh được cơ chế fail-open khi verifier từ chối hoặc phản hồi hỏng mà vẫn giữ các thao tác thường ở mức 1 lần gọi; mức tác động thực tế lên chi phí và tỷ lệ vượt phòng sẽ được kiểm chứng khi chạy `grade_local`.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

> Gợi ý: chặn phần tử `opacity < 0.05`, phân giải nút trùng tên, đối soát Sổ 5 cột, dừng lại ở ô OTP.

- **Quyết định:** TODO
- **Đánh đổi:** TODO

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

- `simulation.watch_agent` chỉ chạy 1 lượt lẻ để quan sát (số bước, thời gian, token, chi phí). Không dùng nó để điền bảng.
- Có thể chạy thử miễn phí trước bằng `--scripted-only-smoke` hoặc `--offline-mock`.
- Bản mặc định chạy **3 lượt model thật**, trừ vào key 2 USD, và hỏi xác nhận trước. Thêm `--yes` để bỏ qua câu hỏi.
- Nếu không lượt nào qua đủ 4/4 phòng, ghi `N/A` ở cột `T / T₀`.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | 4/12 (2/4, 0/4, 2/4) | 0.13 / 0.33 / 0.25 / 0.00 | 56.499 | 0.0082 | N/A | 18.3 |
| `public_case_1` | **Bản hoàn thiện** | TODO | TODO | TODO | TODO | TODO | TODO |
| `public_case_2` | **Bản hoàn thiện** | TODO | TODO | TODO | TODO | TODO | TODO |

Người 1 đo bản nền bằng `grade_local` trên `main` tại commit `779a66d`. Kịch bản qua 1/4 phòng, các phép thử A–D đạt 0/5 và điểm phạt bằng 0. Trung bình token và chi phí tính trên cả 3 lượt, kể cả lượt 2 ghi nhận 0 token.

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):** TODO
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** TODO
