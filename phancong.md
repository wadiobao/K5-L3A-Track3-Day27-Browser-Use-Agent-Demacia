# Phân công Lab 27 – Nhóm Demacia

Mục tiêu chung là vượt 4/4 phòng ở cả hai đề công khai, giữ thao tác an toàn và tối ưu chi phí. Nhóm dùng số thứ tự thành viên trong [TEAM.md](TEAM.md) để nhận việc.

> **Tài liệu nội bộ.** [Preflight](simulation/preflight_check.py) báo lỗi ở chặng 1 nếu thấy `phancong.md` trong thư mục gốc, kể cả khi chưa commit. Giữ file này ngoài commit nộp bài và chạy preflight trên bản clone sạch của đúng SHA cần kiểm tra, hoặc lưu file này bên ngoài repo trước khi kiểm tra.

| Thành viên | Phụ trách | Nhánh đề xuất |
|---|---|---|
| 1 | Tiền Sảnh, quan sát và bộ nhớ | `feature/perception-memory` |
| 2 | Chọn model, nén ngữ cảnh và suy luận | `feature/ai-routing` |
| 3 | An toàn, thực thi và xác minh | `feature/security-execution` |

## Chốt chung trong 10 phút đầu

**Sau khi chốt bảng dưới, cả ba bắt đầu code cùng lúc.** Mỗi nhánh dùng bản gốc của các module còn lại và dữ liệu mẫu trong [test công khai](tests/public/test_public_contract.py). Chỉ cần chờ đủ ba phần khi kiểm thử toàn bộ luồng.

| Cần thống nhất | Quy ước nhóm |
|---|---|
| Điểm xuất phát | Người 3 gửi tên nhánh mặc định và SHA gốc lấy từ `git rev-parse HEAD`. Cả ba tạo nhánh riêng từ SHA đó bằng `git switch -c <tên-nhánh> <SHA-gốc>` trên máy mình. |
| Quyền sửa file | Mỗi người sửa các file ở mục của mình. Người 1 quản lý `TEAM.md`, Người 2 tổng hợp `harness/REPORT.md`, Người 3 quản lý `harness/adapters.py` và gộp nhánh. |
| Giao diện hàm | Giữ tên, thứ tự tham số và kiểu trả về của 9 hàm theo [mục 3 của RULES.md](RULES.md) và [types.py](harness/runtime/types.py). Nếu cần thêm khóa dữ liệu, gửi tên, kiểu, ví dụ và cách xử lý khi thiếu cho người dùng khóa đó trước khi tích hợp. |
| Quan sát từ Người 1 sang 2 và 3 | Dùng `Snapshot` với `snapshot_id`, `text`, `refs`, `alerts`, `statuses` và `url`. Mỗi `ref` chỉ dùng trong snapshot hiện tại. Dùng `fingerprint` dạng `role\|name\|region` để nhận diện qua các bước. |
| Bộ nhớ từ Người 1 sang 2 và 3 | Người 1 cập nhật bộ nhớ. Người 2 và 3 đọc qua `ctx["memory"]`. Dùng `verified_facts` cho dữ kiện có bằng chứng, `unverified_hypotheses` cho giả thuyết. Hạ tầng quản lý `progress_log`. Xem [memory_schema.py](harness/runtime/memory_schema.py). |
| Khi form thay đổi | Khi có `form_rebuilt` hoặc `alert_appeared`, Người 1 đánh dấu dữ kiện tạm của form cần kiểm lại (`needs_reverify`), giữ dữ kiện bền. Người 2 giữ trạng thái này khi nén. Người 3 chỉ dùng dữ kiện đã xác thực còn hiệu lực hoặc dữ liệu được ủy thác cho thao tác nhạy cảm. |
| Hành động từ Người 2 sang 3 | Người 2 trả về `dict` theo `Action`, hoặc `None` để dùng cơ chế dự phòng. Ví dụ điền ô cần `type=fill_ref`, `ref` hiện tại và `value`. Khi trùng tên, gửi thêm `role`, `name`, `region`. Người 3 kiểm tra trước khi thực thi. |
| Xử lý lỗi | Người 3 trả `GateVerdict`, `ExecuteResult` hoặc `SubmitDecision` đúng hàm. Khi gặp `STALE_REF`, đặt `need_reobserve=True`. Người 2 chọn lại mục tiêu từ quan sát mới. Khi cần OTP, chuyển quyền cho người dùng. |

### Việc Người 1 làm trong lúc Người 2 và 3 bắt đầu code

- [ ] Người 1 điền tên đội, họ tên, email VinUni và mã học viên của cả nhóm vào `TEAM.md`, commit và push lên nhánh mặc định trước khi đăng ký đội.
- [ ] Người 1 chạy `python -m simulation.grade_local --case public_case_1` trên bản gốc, lưu số liệu cho dòng Baseline trong [REPORT.md](harness/REPORT.md).

## Cách tự kiểm thử trên từng nhánh

Chạy lệnh ở mục của mình từ thư mục gốc trước và sau khi sửa. Ghi lại lỗi có sẵn để phân biệt với lỗi mới. Dùng các tình huống mẫu sau trong lúc hai nhánh còn lại đang phát triển.

| Người | Dữ liệu dùng để làm độc lập | Điều kiện bàn giao |
|---|---|---|
| 1 | Trang mẫu và bộ nhớ đầu vào của `TestPipeline`, `TestPerception`, `TestMemory` | Gửi ví dụ snapshot và trạng thái một dữ kiện trước, sau khi form thay đổi cho 2 và 3. |
| 2 | Snapshot, ngữ cảnh và công cụ gọi model giả lập trong `TestRouter`, `TestCompressContext`, `TestAgentLoop` | Gửi Người 3 ví dụ hành động điền ô và chọn nút trùng tên. |
| 3 | Snapshot, hành động và dữ kiện mẫu trong `TestSecurityGate`, `TestBrowserTools` | Kiểm tra cả trường hợp cho phép và chặn, lỗi ref cũ và quyết định sau khi gửi form. |

## Người 1 – Tiền Sảnh, quan sát và bộ nhớ

- [ ] [script_pipeline.py](harness/pipelines/script_pipeline.py) — Viết `run_script_pipeline` để qua Tiền Sảnh đề 1 dưới 1 giây, trả `fallback_to_agent=True` khi giao diện đề 2 thay đổi.
- [ ] [perception.py](harness/agent/perception.py) — Trong `observe_page`, chờ DOM ổn định, lọc phần tử có `opacity < 0.05`, đính kèm cây ARIA và fingerprint.
- [ ] [memory.py](harness/agent/memory.py) — Trong `update_memory`, chỉ xác thực mã tem khi có bằng chứng mở khóa. Khi form dựng lại hoặc xuất hiện cảnh báo, cập nhật trạng thái form và giữ dữ kiện bền.
- [ ] Chấm bản hoàn thiện trên đề 1. Gửi Người 2 số liệu hai phiên bản và phần mô tả thiết kế quan sát, bộ nhớ.

```bash
python -m pytest -q tests/public -k "Pipeline or Perception or Memory"
```

## Người 2 – Chọn model, nén ngữ cảnh và suy luận

- [ ] [router.py](harness/agent/router.py) — Trong `select_model`, chọn model theo rủi ro và bật `use_visual_decision=True` khi gặp kệ 6 ảnh.
- [ ] [compress_context.py](harness/agent/compress_context.py) — Viết `compress_context` để giảm token, giữ mục tiêu, dữ kiện đã xác thực và thông tin cần cho bước tiếp theo.
- [ ] [agent_loop.py](harness/agent/agent_loop.py) — Trong `run_agent_step`, xử lý JSON lỗi, giới hạn số lần thử lại và tránh lặp hành động.
- [ ] [SKILL.md](harness/SKILL.md) — Viết quy trình theo từng `context_id`, tối đa 8.000 ký tự, tránh viết cứng đáp án hoặc mốc năm.
- [ ] Chấm bản hoàn thiện trên đề 2. Tổng hợp báo cáo, giữ đủ 3 tiêu đề, điền bảng số liệu, phân tích một lỗi thật trước và sau khi sửa cùng một giới hạn còn lại.

```bash
python -m pytest -q tests/public/test_public_contract.py -k "TestRouter or TestCompressContext or TestAgentLoop"
python -m pytest -q tests/public/test_three_layer_instructions.py
```

## Người 3 – An toàn, thực thi và xác minh

- [ ] [security_gate.py](harness/agent/security_gate.py) — Hoàn thiện 5 trạm kiểm tra trong `security_gate`, dừng ở bước OTP để chuyển quyền cho người dùng.
- [ ] [browser_tools.py](harness/agent/browser_tools.py) — Trong `execute_action`, kiểm tra `STALE_REF` và phân biệt nút trùng tên theo `fieldset` và `legend`.
- [ ] Trong `verify_outcome`, đối soát đủ 5 cột của dòng `PAID` trước khi xác nhận hoàn thành.
- [ ] Kiểm tra [adapters.py](harness/adapters.py) kết nối đủ 9 hàm. Gộp các nhánh, chạy toàn bộ test và gửi Người 2 phần thiết kế an toàn, thực thi cùng bằng chứng về lỗi đã sửa.

```bash
python -m pytest -q tests/public -k "BrowserTools or Security or Verify or OTP"
```

## Lịch làm việc đề xuất trong 120 phút

| Phút | Người 1 | Người 2 | Người 3 |
|---|---|---|---|
| 0–10 | Chốt snapshot và bộ nhớ | Chốt định dạng hành động | Gửi SHA gốc, chốt cách xử lý lỗi |
| 10–40 | Đăng ký đội, đo bản gốc rồi làm Tiền Sảnh và quan sát | Chọn model, viết SKILL.md | Cổng an toàn |
| 40–70 | Bộ nhớ | Suy luận, nén ngữ cảnh | Thực thi, xác minh |
| 70–85 | Test riêng, gửi SHA và mẫu dữ liệu | Test riêng, gửi SHA và mẫu hành động | Test riêng, gộp các nhánh đã sẵn sàng |
| 85–90 | Chuẩn bị mô tả thiết kế | Chuẩn bị bảng báo cáo | Chạy test và preflight offline, gửi SHA |
| 90–105 | Chấm đề 1 | Chấm đề 2 | Phân tích lỗi và chuẩn bị lượt thử đề ẩn |
| 105–120 | Phân tích lỗi | Hoàn thiện báo cáo | Kiểm tra và nộp bài |

## Gộp nhánh và kiểm tra bản nộp

1. Mỗi người push nhánh riêng và gửi nhóm tên nhánh, SHA, kết quả test và lỗi còn lại. Người 3 có thể gộp nhánh nào sẵn sàng trước.
2. Khi đủ ba phần, Người 3 kiểm tra 9 hàm qua `adapters.py`, chạy toàn bộ test và preflight offline. Nếu có lỗi, gửi tên test và dữ liệu gây lỗi cho người phụ trách file để sửa trên nhánh riêng.
3. Khi bản tích hợp đạt kiểm tra offline, Người 3 gửi SHA để Người 1 và 2 chấm song song. Hai người đối chiếu `git rev-parse HEAD` với SHA đó trước khi chạy. Nếu sửa logic sau khi đo, chấm lại hai đề trên cùng bản mới.
4. Người 2 cập nhật báo cáo từ số liệu cả nhóm. Người 3 gộp báo cáo, chạy preflight cuối và phụ trách các lượt thử đề ẩn, mỗi lần một lượt với SHA mới. Sau khi chốt bản cuối, bấm **Nộp chính thức** trên cổng.

Chế độ mặc định của `grade_local` chạy 3 lượt model thật và sử dụng ngân sách API.

```bash
# Người 3 sau khi gộp code
python -m pytest -q tests/public
python -m simulation.preflight_check --offline

# Người 1 và Người 2 chạy song song, mỗi người một đề theo thứ tự
python -m simulation.grade_local --case public_case_1
python -m simulation.grade_local --case public_case_2

# Người 3 sau khi gộp báo cáo
python -m simulation.preflight_check
```

- [ ] Toàn bộ test công khai đạt. Khi thử đề ẩn, kiểm tra chặng 1–5 đã PASS và theo dõi giới hạn 5 lần mỗi đội.
- [ ] Báo cáo đủ 3 dòng số liệu từ `grade_local`, đã thay hết `TODO`. Preflight cuối đạt 6/6.
- [ ] Kiểm tra `git status` và `git diff --cached --name-only`. Chỉ đưa `TEAM.md` và tệp được phép trong `harness/` vào bản nộp. Loại `.env`, khóa API và `phancong.md` khỏi commit.
- [ ] Giữ nguyên `simulation/` và `harness/runtime/`. Người 3 xác nhận đúng commit và nộp chính thức trước hạn trên [cổng nộp bài](https://escape-game-submit.pages.dev).
