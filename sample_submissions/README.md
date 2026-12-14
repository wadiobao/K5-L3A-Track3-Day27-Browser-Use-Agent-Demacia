# Mẫu kiến trúc nâng cấp (`sample_submissions/`)

> **Chỉ đọc · Không phải lời giải:** Bộ khung khởi điểm (*starter*) có sẵn trong repo (`harness/pipelines/`, `harness/agent/`, `harness/adapters.py` và `harness/SKILL.md`) chính là **«Mẫu 0»** — bản nền tối giản dùng 1 model chat mặc định, chưa có chốt tự kiểm hay định tuyến nhiều bậc (xem sơ đồ Mermaid tổng quan ở [`README.md` — Bước 5, mục Khung khởi điểm](../README.md#khung-khởi-điểm-bản-nền-chạy-được-ngay)). Hai thư mục dưới đây minh họa **2 hướng nâng cấp kiến trúc** từ bộ khung khởi điểm đó.

**Lưu ý khi sử dụng:**
- **Không chỉnh sửa** các file trong thư mục này (đội bạn chỉ được sửa/thêm file bên trong `harness/` và `TEAM.md` ở gốc — xem [`simulation/config/MUTABLE.json`](../simulation/config/MUTABLE.json)).
- **Không phải bài giải mẫu:** không chứa quy tắc riêng của từng phòng hay bất kỳ giá trị cụ thể nào của đề.
- **Không chép nguyên** gợi ý hay đoạn mã minh họa (nếu có) vào `harness/`: mỗi tài liệu chỉ thể hiện khung tư duy kiến trúc, cố ý không cung cấp lời giải hoàn chỉnh và sẽ không vượt qua bộ tự kiểm nếu dùng nguyên bản.
- Đọc song song với [`RULES.md`](../RULES.md) (danh sách 6 model, giao thức giao tiếp, 9 hàm giao diện trên 8 mô-đun độc lập & luật AST) và [`RUBRIC.md`](../RUBRIC.md) (công thức `N, A, S, E`, bảng phạt và thưởng chi phí).

| Hướng nâng cấp | Trọng tâm kiến trúc (so với Starter / «Mẫu 0») | Khi nào nên đọc |
|---|---|---|
| [`01-plan-verify/README.md`](01-plan-verify/README.md) | **Lập kế hoạch + Cổng tự kiểm trước thao tác không hoàn tác (*Plan → Verify*)** — tách tầng lập kế hoạch LLM khỏi chốt chặn tất định `$0` (`security_gate`, Bộ nhớ 3 ngăn) và đối chiếu Sổ sau khi bấm gửi (`verify_outcome`). | Giai đoạn xây độ an toàn (Mốc 2–4): chặn lỗi phạt nặng, tách giả thuyết khỏi sự thật đã xác thực, xử lý kết cục mơ hồ. |
| [`02-model-routing/README.md`](02-model-routing/README.md) | **Định tuyến model nhẹ vs mạnh (*Model Routing*)** — dùng model nhẹ cho bước trích xuất đơn giản, nâng bậc model mạnh cho suy luận nhiều bước/rủi ro cao, tách kênh thị giác `gemini-decision-1` và cắt khối `SKILL.md` theo `context_id`. | Giai đoạn tối ưu ổn định & chi phí (Mốc 3–4): cải thiện `S`, `E` và hướng tới điểm thưởng tối ưu chi phí. |
