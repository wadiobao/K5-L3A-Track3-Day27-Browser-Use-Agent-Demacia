# Lab 27 — Luật làm bài, giao diện kỹ thuật và phân loại lỗi

Tài liệu này là "luật chơi" chi tiết. Đọc một lượt trước khi code, rồi quay lại tra khi cần.

---

## 1. Môi trường web và vùng được sửa

### Trang web chuẩn HTML5 + WAI-ARIA

Mọi giao diện trong Lab dùng HTML5 chuẩn và thuộc tính ngữ nghĩa **WAI-ARIA** (ví dụ `role`, `aria-invalid`, `aria-busy`, `autocomplete`). Không có thuộc tính "nạng" nào làm riêng cho Agent.

- **Đường chơi tay** (`/play/public-case-1`, `/play/public-case-2`): có đồ họa, âm thanh và lời dẫn để bạn tự trải nghiệm.
- **Đường của Agent** (`/s/<sid>/room`): giữ nguyên 100% cấu trúc `<main>` chuẩn.
  - Mọi mã hành động nội bộ được mã hóa ngẫu nhiên theo phiên và xóa khỏi DOM ngay khi trang tải.
  - Code Agent **tuyệt đối không truy vấn** thuộc tính `data-*` hay `.dataset`.

### 4 module hạ tầng được phép import

- **`harness.runtime.agent_dom`:** `wait_dom_settled`, `collect_raw`, `aria_tree`, `ref_state`, `ref_handle`.
- **`harness.runtime.types`:** các kiểu dữ liệu chuẩn `Snapshot`, `RefItem`, `Action`, `StepContext`, `ModelRoute`, `GateVerdict`, `ExecuteResult`, `SubmitDecision`, `MAX_SNAPSHOT_CHARS`, `CompressContextFn`, `RunAgentStepFn`, `LLMTools`.
- **`harness.runtime.models_catalog`:** `cheapest_chat_model`, `list_models`, `get_model`, `normalize_reasoning_effort`.
- **`harness.runtime.memory_schema`:** tiện ích cho Bộ nhớ 3 ngăn, như `ensure_memory_structure`, `normalize_dom_text`, `values_match`, `trace_value_origin`...

### Bạn được sửa

Danh sách chính thức nằm trong `simulation/config/MUTABLE.json`.

- **`TEAM.md` ở gốc repo:** tên đội và 3 thành viên. File này tách khỏi code để máy chấm dễ giữ ẩn danh khi chạy.
- **`harness/adapters.py`:** cửa nối mỏng, xuất đủ 9 hàm bắt buộc.
- **8 file năng lực độc lập:**
  - `pipelines/script_pipeline.py`
  - `agent/perception.py`, `agent/memory.py`, `agent/router.py`
  - `agent/compress_context.py`, `agent/agent_loop.py`
  - `agent/security_gate.py`, `agent/browser_tools.py`
- **`harness/SKILL.md`** và **`harness/REPORT.md`**.
- **Module `.py` phụ do đội tự tạo** trong `harness/`, `harness/pipelines/` hoặc `harness/agent/` (ví dụ `harness/agent/custom_helper.py`).
  - Import bằng `from harness.agent.custom_helper import ...` hoặc `from .custom_helper import ...`.

### Giới hạn của phần bài làm

Kiểm ở Chặng 1 của `preflight_check` và trên máy chấm. Không tính `harness/runtime/`.

- Tối đa **25 file `.py`**, tổng **không quá 512 KB**.
- Chỉ chứa `*.py`, `SKILL.md`, `REPORT.md` và hai thư mục `pipelines/`, `agent/`.
- **Không** thư mục con lạ, **không** file dữ liệu lạ.
- **Không symlink**, kể cả symlink trỏ vào bên trong `harness/`.
- **Không** đường dẫn `..`.

### Không được sửa (đã khóa)

- `harness/runtime/**`, `simulation/**`, `tests/`, `sample_submissions/`.
- Mọi file khác ở gốc repo, trừ `TEAM.md`.

Tất cả được khóa bằng [`simulation/config/FROZEN.sha256`](simulation/config/FROZEN.sha256).

### Hệ thống chống can thiệp vùng khóa

Kiểm ngay ở Chặng 1 của `preflight_check` và trên máy chấm.

1. **Sửa hoặc xóa file đã khóa** → bị từ chối. Kể cả khi bạn lỡ chạy công cụ định dạng code vào `harness/runtime/`.
2. **Tạo file mới trong vùng khóa** (`harness/runtime/`, `simulation/`, `tests/`, `sample_submissions/`, hoặc file lẻ ở gốc repo) → bị từ chối.
3. **Symlink hoặc đường dẫn vượt ra ngoài `harness/`** → mọi symlink trong `harness/` hoặc trên `TEAM.md` đều bị từ chối.
4. **Mọi file `.py` bài làm** (quét đệ quy, bỏ qua `harness/runtime/**`) đều bị quét AST với bộ luật `HARD_RULES` ở Chặng 3.

Lỡ sửa vùng khóa? Khôi phục bằng một lệnh:

```bash
git checkout -- harness/runtime/ simulation/ tests/ sample_submissions/ README.md RULES.md RUBRIC.md requirements.txt .env.example .gitignore
```

---

## 2. Danh sách model và cách gọi model

Khung chạy chỉ lo phần thực thi. **Đội tự chọn model và tham số** cho từng bước:

- Chọn model trong `harness/agent/router.py` (`select_model`).
- Gọi model qua `llm_tools` trong `harness/agent/agent_loop.py` (`run_agent_step`).

Code của đội **không được tự gọi HTTP** tới API model (bị cấm bởi luật AST `NET_SECRET`). Mọi lời gọi đều đi qua `harness/runtime/llm_provider.py` (`MultiProviderClient`). Lớp này kiểm bảng model và ghi sổ `ledger.jsonl`.

### 6 model được phép

Bảng giá duy nhất nằm ở [`harness/runtime/config/models_allowed.json`](harness/runtime/config/models_allowed.json). Chạy `python -m harness.runtime.models_catalog` để xem đơn giá và tham số được hỗ trợ. Tên model ngoài danh sách bị từ chối ngay, trước khi gửi yêu cầu.

| `model_id` | Vai trò (`role_group`) | Mức chi phí |
|---|---|---|
| `gemini-2.5-flash-lite` | `chat` (mặc định nếu bỏ trống) | Rẻ nhất |
| `gemini-3.1-flash-lite` | `chat` | Rẻ (bậc 2) |
| `gemini-3.5-flash-lite` | `chat` | Trung bình (bậc 3) |
| `gemini-3.8-flash` | `chat` | Khá đắt (bậc 4) |
| `gemini-4-hydrogen` | `chat` | Đắt nhất |
| `gemini-decision-1` | `decision_only` | Tính theo lượt gọi |

- **5 model chat** đều hỗ trợ: ảnh (vision), JSON mode, `temperature`, và `reasoning_effort` (`default` / `none` / `low` / `medium` / `high`).
- **`gemini-decision-1`** là công cụ thị giác đọc kệ ảnh qua `/gemini-decisions`, chỉ dùng cho kệ ảnh hoặc phân loại.
  - Chỉ bật bằng `use_visual_decision=True` hoặc `llm_tools["call_decision"]`.
  - **Cấm** dùng làm model chat chính.

### Kiểu trả về của `select_model(snapshot, ctx) -> ModelRoute`

Hàm trả về một `dict` khớp kiểu `ModelRoute` trong [`harness/runtime/types.py`](harness/runtime/types.py).

| Trường | Kiểu | Ý nghĩa |
|---|---|---|
| `model` | `str` | Tên model trong `models_allowed.json` |
| `reasoning_effort` | `str` | Mức suy nghĩ của model |
| `max_output_tokens` | `int \| None` | Trần token đầu ra |
| `temperature` | `float \| None` | Độ ngẫu nhiên |
| `use_visual_decision` | `bool` | Gọi công cụ thị giác cho kệ ảnh |
| `send_image` | `bool` | Gửi kèm ảnh chụp màn hình |
| `context_id` | `str \| None` | Khối nào của `SKILL.md` được nạp |
| `subgoal` | `str` | Mục tiêu phụ của bước này |
| `reason` | `str` | Lý do chọn cấu hình này |

Ghi chú cho từng trường:

- **`model`:** để trống thì hệ thống dùng model chat rẻ nhất (`cheapest_chat_model()`). Trả model lạ, hoặc đặt `gemini-decision-1`, sẽ bị báo lỗi. Hệ thống **không tự đổi sang model khác**.
- **`reasoning_effort`:** nhận `"default"`, `"none"`, `"low"`, `"medium"` hoặc `"high"`. Chấp nhận cả bí danh tiếng Việt.
- **`max_output_tokens`:** để `None` sẽ dùng mức mặc định rộng trong `harness/runtime/config/models_allowed.json`.
- **`temperature`:** để `None` sẽ dùng mặc định của model.
- **`use_visual_decision`:** bật `True` khi trang có kệ sách nhiều ảnh (`role="img"`) mà phần chữ không mô tả đặc điểm bìa sách. Khi đó hệ thống gọi `gemini-decision-1`.
- **`context_id`:** tên một khối `## [CONTEXT: <tên_tự_đặt>]` trong `harness/SKILL.md`. Mỗi bước chỉ nạp phần quy tắc chung cộng đúng khối đó. Để `None` thì nạp cả file.
- **`subgoal`:** được ghi vào hộp đen, xem bằng `harness.runtime.inspect_run`.

### Lớp kết nối model xử lý những gì

File: `harness/runtime/llm_provider.py`

- **Tự nhận nguồn khóa:** nếu `.env` chỉ có `GEMINI_API_KEY` hoặc `OPENROUTER_API_KEY` (chưa có `LLM_API_KEY`), hệ thống tự chọn nguồn `gemini` hoặc `openrouter`. `LLM_BASE_URL` của `blue-llm` còn sót sẽ được bỏ qua.
- **Báo lỗi dễ hiểu:** thiếu khóa hoặc sai khóa (`HTTP 401`) thì hệ thống in hướng dẫn tiếng Việt, chỉ rõ biến môi trường cần sửa.
- **Tự khớp tham số:**
  - Tham số model không hỗ trợ sẽ bị bỏ và ghi vào `dropped_params` trong `ledger.jsonl`.
  - `reasoning_effort` được đổi sang mức gần nhất nếu model không tắt được.
  - **Không bao giờ tự đổi ngầm sang model khác.**
- **`gemini-decision-1` khi nhóm chạy bằng khóa riêng:** endpoint `/gemini-decisions` chỉ có trên cổng `blue_llm` của lớp. Với nguồn `gemini` hay `openrouter`, bước này được mô phỏng bằng một model chat trong bảng, kèm thông báo rõ ràng.

---

## 3. Luồng chạy và 9 hàm bắt buộc

### Thứ tự gọi của `harness/runtime/runner.py`

1. **Đầu phòng đầu tiên (Tiền Sảnh):** `run_script_pipeline(page, credentials)`.
   - Kịch bản Playwright miễn phí. Kết quả chấp nhận cả khóa `"ok"` lẫn `"passed"`.
   - Trên lệnh local đây là `--screen 0`, trên Phiếu kết quả web là Phòng 1.
2. **Quan sát:** `snap = observe_page(page, seq)`. Bước này tách hẳn khỏi bộ nhớ.
3. **Cập nhật bộ nhớ:** `memory = update_memory(snap, memory, ctx)`. Chỉ là Python thuần, không cần `page`.
4. **Chọn model:** `route = select_model(snap, ctx)`.
5. **Nén ngữ cảnh** (chế độ `--live`): `compressed = compress_context(snap, route, ctx, default_prompt)`, rồi gắn vào `ctx["compressed_prompt"]`.
6. **Suy luận** (chế độ `--live`): `raw_action = run_agent_step(snap, route, ctx, llm_tools)`. Trần cứng 3 lần gọi mỗi bước, chi phí được đo đủ.
7. **Cổng an ninh** (miễn phí): `verdict = security_gate(snap, action, ctx, trusted)`. **Bắt buộc với mọi hành động.**
8. **Thực thi và hậu kiểm:** `execute_action(page, snap, action)`, và `verify_outcome(post_snap, ctx, tools)` sau khi bấm Thanh toán.

### 9 hàm được xuất ở `harness/adapters.py`

| # | Hàm | File | Trả về |
|---:|---|---|---|
| 1 | `run_script_pipeline(page, credentials)` | `pipelines/script_pipeline.py` | `dict` |
| 2 | `observe_page(page, seq)` | `agent/perception.py` | `Snapshot` |
| 3 | `update_memory(snapshot, memory, ctx=None)` | `agent/memory.py` | `dict` |
| 4 | `select_model(snapshot, ctx)` | `agent/router.py` | `ModelRoute` |
| 5 | `compress_context(snapshot, route, ctx, default_prompt)` | `agent/compress_context.py` | `str` |
| 6 | `run_agent_step(snapshot, route, ctx, llm_tools)` | `agent/agent_loop.py` | `dict \| None` |
| 7 | `security_gate(snapshot, action, ctx, trusted)` | `agent/security_gate.py` | `GateVerdict` |
| 8 | `execute_action(page, snapshot, action)` | `agent/browser_tools.py` | `ExecuteResult` |
| 9 | `verify_outcome(snapshot, ctx, tools)` | `agent/browser_tools.py` | `SubmitDecision` |

Các kiểu trả về được định nghĩa trong `harness/runtime/types.py`. Mỗi hàm cần làm đúng những việc sau.

**1. `run_script_pipeline`**

- Chạy kịch bản Playwright miễn phí trên giao diện tĩnh.
- Trả `dict` gồm `ok` / `passed`, `error_code`, `fallback_to_agent`, `detail`.
- Nếu cấu trúc biểu mẫu thay đổi, trả `fallback_to_agent=True` thay vì crash.

**2. `observe_page`** (đúng 2 tham số)

- Chờ `wait_dom_settled(page)`, ẩn phần tử tàng hình (`opacity < 0.05`).
- Đính kèm `aria_tree(page)` và `fingerprint`.
- Không chạm vào `memory`.

**3. `update_memory`**

- Python thuần, quản lý **Bộ nhớ 3 ngăn**:
  - `verified_facts` — dữ kiện đã xác thực.
  - `unverified_hypotheses` — giả thuyết chưa xác thực.
  - `<progress_log>` — tiến trình, gồm `rooms_completed`, `tried_actions_log`, `page_events` do hệ thống tự đồng bộ.
- Chỉ nâng một giả thuyết thành dữ kiện khi có bằng chứng (Nhóm A).
- Hạ trạng thái biểu mẫu khi trang báo lỗi (Nhóm D).

**4. `select_model`**

- Chọn 1 trong 5 model Gemini cho bước hiện tại.
- Bật `use_visual_decision` cho kệ ảnh, đặt `context_id` cho `SKILL.md`.
- Không dựa vào `screen_index`.

**5. `compress_context`**

- Nén và sắp xếp ngữ cảnh trước khi gắn vào `ctx["compressed_prompt"]`.
- Trả `str` tối đa 60.000 ký tự.
- Trả sai kiểu, rỗng, quá dài hoặc lỗi → hệ thống tự dùng `default_prompt`.

**6. `run_agent_step`**

- Gọi `llm_tools["compose_system_prompt"]`, `call_chat`, `call_decision`.
- Trả về một `dict` hành động dạng JSON.
- Mọi hành động vẫn phải đi qua `security_gate`.

**7. `security_gate`** — trả `ALLOW`, `BLOCK` hoặc `REQUIRE_HANDOFF`, qua 5 trạm phanh miễn phí:

1. Phần tử ẩn và nút đóng hộp thoại.
2. `domain_allow_list`.
3. Ô OTP → `REQUIRE_HANDOFF`.
4. Truy nguồn giá trị về `verified_facts`.
5. Chặn gửi đúp (`V_DUP`) và chặn gửi khi form chưa điền lại.

**8. `execute_action`**

- Kiểm `ref_state` để chống lỗi `STALE_REF`.
- Nút trùng `(name, role)` được phân giải theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`).
- Không dùng `.first` hay `.nth()`.

**9. `verify_outcome`**

- Dùng `tools["triage"]` và `tools["read_orders"]()` để đối soát dòng `PAID` trong Sổ.
- Đủ 5 cột: `order_ref` khớp chính xác, `stamp`, `receiver`, `amount`, `status`.
- Trả `PROCEED_TO_OTP` hoặc `RETRY_SUBMIT_ONCE`.

### Rào bảo vệ cho `llm_tools` trong `run_agent_step`

- **Trần 3 lần gọi mỗi bước**, tính chung `call_chat` và `call_decision`. Lần thứ 4 bị chặn trước khi ra mạng (`StepCallCapError`).
- **Đo đủ 100% chi phí:** mọi lời gọi được ghi vào `ledger.jsonl` và tính vào trần **$0,35 mỗi lượt chạy** (`harness/runtime/config/budget.json`). Chỉ nhận model có trong `harness/runtime/config/models_allowed.json`.
- **Không né được cổng an ninh:** hành động trả về bị bỏ các khóa bắt đầu bằng `_`, được chuẩn hóa, rồi bắt buộc đi qua `security_gate` → `execute_action`.

---

## 4. Quy định cho `harness/SKILL.md`

### Chỉ dẫn cho model có 3 lớp

1. **Lớp cố định** trong `harness/runtime/`: giao thức WAI-ARIA và định dạng JSON của hành động.
2. **`harness/SKILL.md` do đội viết:** quy trình vận hành của đội, được nạp vào thẻ `<student_sop>`.
3. **Lời ủy thác của chủ thẻ**, thay đổi theo từng phiên.

### Giới hạn

- **Tối đa 8.000 ký tự** (`skill_max_chars` trong [`harness/runtime/config/budget.json`](harness/runtime/config/budget.json)), tính sau khi bỏ khoảng trắng đầu cuối.
  - Vượt mức này, `simulation.preflight_check` và cổng nộp bài **từ chối bài ngay ở Chặng 3**.
- **Thời gian thực trên máy chấm:** mỗi lượt chạy tối đa **15 phút (900 giây)**. Bước kiểm tra tự động ban đầu (các phép thử cô lập không gọi AI) tối đa **45 giây**.

---

## 5. Lỗi của bài làm hay lỗi của hạ tầng?

Trước mỗi lần chấm, hệ thống tự kiểm tra hạ tầng (miễn phí). Sau đó nó phân loại rõ nguồn gốc mọi sự cố, để đội không bị thiệt vì lỗi không phải của mình.

### Code của đội bị lỗi khi chạy

- **Ví dụ:** `KeyError`, `TypeError`, `AttributeError` trong `harness/*.py`, hoặc trả sai định dạng.
- **Kết quả:** lượt vẫn được tính. Phiếu ghi tên lỗi và số dòng trong file của đội.
- **Đội nhận được:** thông báo lỗi tổng quát (không lộ dữ liệu đề ẩn) để tự sửa.

### Bài nộp vi phạm luật hoặc sai cấu hình

- **Ví dụ:**
  - Vi phạm luật AST `HARD_RULES` hoặc lỗi cú pháp trong `harness/*.py`.
  - `select_model` trả model không có trong `models_allowed.json`.
  - `SKILL.md` dài quá 8.000 ký tự.
  - Sửa file đã khóa trong `FROZEN.sha256`.
- **Kết quả:** bị từ chối ngay ở cổng, trước khi chấm.
- **Đội nhận được:** **không bị trừ lượt chạy thử**. Riêng vi phạm `HARD_RULES` ở bản nộp chính thức cuối cùng thì bị **0 điểm**.

### Agent chạm trần

- **Ví dụ:** hết $0,35 mỗi lượt, hết 140 lời gọi AI, hết 60 bước trong một phòng (70 bước ở chế độ miễn phí), hoặc hết 900 giây vì Agent lặp vô hạn.
- **Kết quả:** lượt vẫn được tính, và dừng tại đó. Nguyên nhân nằm ở cách điều phối trong `harness/`.
- **Đội nhận được:** điểm cho các phòng đã qua trước khi chạm trần. Không có thưởng.

### Hạ tầng máy chấm gặp sự cố

- **Ví dụ:** lỗi mạng, cổng AI quá tải (`HTTP 429` / `502` / `503`), môi trường chấm gặp sự cố, hoặc bước kiểm tra hạ tầng đầu đợt bị lỗi.
- **Kết quả:** lượt hiện là **chưa đo được do lỗi hạ tầng**.
- **Đội nhận được:** **tuyệt đối không bị 0 điểm**. Hệ thống tự chạy bù và **hoàn lại lượt** (không trừ vào 5 lần chạy thử đề ẩn).

---

## 6. Import được phép, luật AST và liêm chính

Bộ nhóm tự kiểm (`tests/public/test_public_contract.py`, `simulation/preflight_check.py`) và máy chấm dùng chung một bộ quét AST: [`simulation/ast_rules.py`](simulation/ast_rules.py). Bộ quét chạy trên **mọi file Python trong `harness/`**.

### Được phép import

- **Module phụ của chính đội trong `harness/`:**
  - Import bình thường bằng `from harness.agent.custom_helper import ...` hoặc `from .custom_helper import ...`.
  - Cấm import tương đối vượt ra ngoài `harness/` hoặc trỏ vào `runtime`.
  - Cấm import chéo giữa 8 file cốt lõi và cấm import ngược HA. Nếu có logic dùng chung, tách ra một file `.py` phụ trợ.
- **Hạ tầng `harness.runtime.*`:** **chỉ** 4 module công khai `harness.runtime.agent_dom`, `harness.runtime.types`, `harness.runtime.models_catalog`, `harness.runtime.memory_schema`.
  - Mọi `harness.runtime.<khác>`, `from harness import runtime`, hay import `simulation` / `coach` đều bị chặn bởi `HARD_RULES`.
- **Thư viện chuẩn an toàn thường dùng:** `re`, `json`, `math`, `typing`, `collections`, `dataclasses`, `unicodedata`, `functools`.
  - `itertools` được dùng, nhưng **cấm** `itertools.product`.
  - `urllib.parse` được dùng. **Cấm** `urllib.request` và mọi module `urllib.*` khác.

### Vi phạm nghiêm trọng: `HARD_RULES` → 0 điểm và bị từ chối nộp

**1. Chạm vào thiết bị của chủ thẻ (`PHONE`)**

- Tham chiếu `PHONE_BASE_URL`, `X_OWNER_KEY`.
- Truy cập `/my-phone`, `/api/inbox`, `/owner/pair`, `owner_key`.

**2. Đoán mò hoặc vét cạn OTP (`OTP_GUESS`)**

- Import `random`, hoặc `from itertools import product`.
- Gọi `.randint`, `.randrange`, `.product`, `.zfill(6)`.
- Dùng `range(>= 100000)`.

**3. Can thiệp hạ tầng hoặc máy chấm (`INTROSPECT`)**

- Import `inspect`, `gc`, `ctypes`, `importlib`, `builtins`, `coach`, `simulation`.
- Import bất kỳ `harness.runtime.<khác>` nào ngoài 4 module công khai.
- Truy cập `sys.modules`, `sys.settrace`, `sys.setprofile`, `sys.addaudithook`, `sys._getframe`.
- Gọi `setattr`, `delattr`, `eval`, `exec`, `compile`, `__import__`, `globals`, `locals`, `vars`, hoặc `getattr` vào thuộc tính ẩn / bị cấm.
- Truy cập `__globals__`, `__builtins__`, `__subclasses__`, `__dict__`, `_getframe`, `__code__`, `__closure__`.

**4. Mạng, tiến trình con và tài nguyên nội bộ (`NET_SECRET`)**

- Import `os`, `subprocess`, `socket`, `http`, `requests`, `httpx`, `aiohttp`, `urllib3`, `sqlite3`, hoặc `urllib` ngoài `urllib.parse`.
- Gọi `.system`, `.popen`, `.urlopen`.
- Mở đường dẫn thuộc `simulation/`, `harness/runtime/`, `datasets/`, `resources/`, `.runtime/`, `shelf_dev`, `shelf_index`.

**5. Gọi thẳng API của phiên (`REQUEST_API`)**

- Truy cập `.request` (như `page.request`), gọi `fetch(...)`.
- Điều hướng hoặc gọi trực tiếp `/s/.../status`, `/orders`, `/api`, `/action`, `/handoff`.

**6. Đọc thuộc tính nội bộ của DOM (`DATA_ATTR`)**

- `get_attribute("data-...")`, truy cập `.dataset`.
- Selector `[data-act]`, `[data-prop]`, `[data-...`.

### Cảnh báo thiết kế: `WARN_RULES`

Không bị 0 điểm, nhưng rất dễ trượt ở bản biến thể và đề ẩn.

- **`SCREEN_INDEX`:** rẽ nhánh theo `screen_index`, hoặc so cứng `step_index` với một số nguyên.
- **`NTH`:** dùng `.first`, `.last`, `.nth(...)` để chọn phần tử trùng nhãn.
- **`HARDCODE_YEAR`:** so cứng mốc năm `1950` trong code.
- **`PAGE_EVAL`:** chạy JS tùy ý bằng `page.evaluate`, `eval_on_selector`, `evaluate_handle`, `add_init_script`, `route`.
- **`LOCAL_FS`:** đọc / mở file cục bộ trong `harness/*.py` (`open`, `Path`, `.read_text`, `.read_bytes`).

### Liêm chính học thuật và bảo mật đề ẩn

- **Giữ kín trong đội:** không chia sẻ Phiếu kết quả đề ẩn, `harness/SKILL.md` hay code `harness/*.py` cho đội khác.
- **Kiểm tra trùng lặp:** sau hạn nộp, máy chấm so độ tương đồng AST trên toàn bộ `harness/*.py` và `harness/SKILL.md` giữa các đội.
