# Lab 27 — Browser Use Agent: Thư viện ấn bản cổ đêm mưa

**AI20K Cohort 5 · Track 3 (Agent Engineering) · Ngày 27 — Browser Use Agents**

Xây dựng bộ điều phối (Harness) cho Browser Agent tự vượt qua 4 phòng Escape Game dưới các ràng buộc thực tế: an toàn, độ tin cậy, tốc độ và tối ưu chi phí.

## Các đường dẫn quan trọng

- 🎮 **Chơi thử game 2.5D:** https://escape-game-lab.pages.dev
  Tự chơi 2 đề công khai bằng tay để hiểu luật 4 phòng và các bẫy, trước khi viết code.
- 📝 **Cổng nộp bài:** https://escape-game-submit.pages.dev
  Lập đội, nhận API key cá nhân, chạy thử đề ẩn và nộp chính thức.
- 📱 **Trang điện thoại nhận OTP:** https://escape-game-phone.pages.dev
  Chỉ dành cho người chơi tay để đọc mã OTP. Agent tuyệt đối không được mở trang này.
- 💻 **Chơi offline trên máy:** chạy `python -m simulation.servers --port 8747 --phone-port 8748 --open /play`
  Không cần mạng. Khi tới bước OTP, mở trang điện thoại cục bộ `http://127.0.0.1:8748/my-phone...` hiện trong hộp 📱 Điện Thoại Nhận OTP.

---

## Tổng quan

### Đề bài

- Agent của đội phải vượt qua 4 phòng Escape Game **"Thư viện ấn bản cổ đêm mưa"**.
- Bài được thử trên **2 đề công khai** (`public_case_1`, `public_case_2`) và **1 đề ẩn**.
- Trang game dựng chuẩn HTML5 / WAI-ARIA; đội có thể cho Agent đọc DOM, dùng ảnh chụp màn hình, bấm theo tọa độ hoặc kết hợp tùy thiết kế.

### Trong repo có gì

- **`harness/`** — phần bài làm của đội, kèm khung chạy chỉ đọc `harness/runtime/`.
- **`TEAM.md`** — khai báo tên đội và 3 thành viên, đặt ở gốc repo.
- **`simulation/`** — môi trường giả lập 4 phòng và bộ chấm.
- **`tests/public/`** — bộ tự kiểm offline, không tốn tiền.
- Một **bản web chơi thử 2.5D** và một **trang điện thoại nhận OTP** (số dạng `0999-XXX-XXX`).

### API key được tài trợ

- Mỗi **cá nhân** nhận **1 API key riêng, hạn mức 2 USD**, gửi qua email `@vinuni.edu.vn`, để nhóm chạy thử trong buổi lab trên lớp.
- Khi chạy thử đề ẩn và khi chấm chính thức trên cổng, **máy chấm dùng khóa của lớp**. Key cá nhân của bạn không bị trừ.

### Số lần chạy và nộp bài

- **Chạy thử đề ẩn:** tối đa **5 lần mỗi đội**, không tính vào điểm.
  - Mỗi lần chạy **1 lượt model thật**, chấm thang **0–100** (trần 100, không có thưởng +5).
  - Có kết quả nhanh, khoảng 2,5 phút.
- **Nộp chính thức:** được nộp đè không giới hạn trước hạn, chốt **1 bản cuối cùng**.
  - Bản cuối được chấm đủ 3 lượt mỗi đề, qua **2 đợt độc lập khác giờ**, mỗi đề lấy đợt cao hơn.
  - Trần **105 điểm/đề**, tổng tối đa **315/300**.
- **Hạn nộp:** theo đồng hồ đếm ngược hiển thị trực tiếp trên cổng https://escape-game-submit.pages.dev. Đây là mốc chính thức duy nhất, hãy xem trên cổng.

> ⚠️ Trước khi bấm **«Chạy thử đề ẩn»** (tốn 1/5 lượt), hãy chạy 2 lệnh kiểm tra miễn phí dưới đây cho xanh hết.

```bash
python -m pytest -q tests/public
python -m simulation.preflight_check --offline
```

- Hai lệnh này bắt sớm lỗi cú pháp, lỗi import và lỗi an ninh trong `harness/*.py`.
- Thao tác `git push` bình thường để lưu code hay nộp `TEAM.md` **không tốn lượt**.
- Quy trình đầy đủ nằm ở [Bước 5 → Kiểm tra bắt buộc trước khi nộp](#59-kiểm-tra-bắt-buộc-trước-khi-nộp).

---

## Bản đồ thư mục

Repo chia làm hai vùng: phần đội bạn viết, và phần đã khóa để mọi đội chạy trên cùng một nền.

**Bạn được sửa**

- `TEAM.md` ở gốc repo: tên đội và thành viên.
- Thư mục `harness/`: `adapters.py`, `SKILL.md`, `REPORT.md`, cùng các file `.py` trong `harness/`, `harness/pipelines/`, `harness/agent/`.
- Được tạo thêm file `.py` phụ trong 3 thư mục trên, miễn `harness/adapters.py` vẫn xuất đủ **9 hàm bắt buộc**.

**Không được sửa (đã khóa)**

- `harness/runtime/` và toàn bộ `simulation/`, cùng mọi file còn lại của repo.
- Các file này được kiểm bằng [`simulation/config/FROZEN.sha256`](simulation/config/FROZEN.sha256) qua `simulation.preflight_check`. Sửa một ký tự cũng bị từ chối.

**Giới hạn kỹ thuật**

- Tối đa **25 file `.py`**, tổng dung lượng **không quá 512 KB**.
- Không tạo thư mục con cấp 2, không thêm file dữ liệu ngoài `.py`.
- Không dùng symlink.

Kiểm nhanh file khóa (chạy được trên mọi hệ điều hành):

```bash
python -m simulation.preflight_check --offline

# Riêng macOS / Linux, tại thư mục gốc repo:
shasum -a 256 -c simulation/config/FROZEN.sha256
```

Cấu trúc repo (✏️ = bạn sửa, 🔒 = đã khóa):

```text
K5-Track3-Day27-Browser-Use-Agent/
├── README.md               🔒 Hướng dẫn tổng quan, cài đặt, lộ trình 7 bước, cách nộp bài
├── TEAM.md                 ✏️ Tên đội, email @vinuni.edu.vn và mã học viên
├── RULES.md                🔒 6 model, 9 hàm bắt buộc, import được phép, luật AST, phân loại lỗi
├── RUBRIC.md               🔒 Công thức chấm N, A, S, E, bảng phạt, thưởng chi phí, 4 ví dụ
├── requirements.txt        🔒 Thư viện Python tối giản
├── .env.example            🔒 Mẫu 3 cách cấu hình khóa AI (blue_llm / gemini / openrouter)
├── .gitignore              🔒 Bỏ qua .env, .venv/, runs/, .runtime/, __pycache__/
│
├── harness/                ✏️ BỘ ĐIỀU PHỐI BROWSER AGENT CỦA ĐỘI
│   ├── __init__.py
│   ├── adapters.py         Cửa nối mỏng, xuất đủ 9 hàm bắt buộc
│   ├── SKILL.md            Quy trình vận hành của Agent (tối đa 8.000 ký tự)
│   ├── REPORT.md           Báo cáo thiết kế và số liệu đo (3 mục, 0 điểm)
│   ├── pipelines/          [Phần 1] Kịch bản tĩnh, không tốn tiền
│   │   ├── __init__.py
│   │   └── script_pipeline.py    [1] run_script_pipeline(page, credentials)
│   ├── agent/              [Phần 2] Vòng lặp Agent tự chủ (7 file độc lập)
│   │   ├── __init__.py
│   │   ├── perception.py         [2] observe_page(page, seq)
│   │   ├── memory.py             [3] update_memory(snapshot, memory, ctx)
│   │   ├── router.py             [4] select_model(snapshot, ctx)
│   │   ├── compress_context.py   [5] compress_context(snapshot, route, ctx, default_prompt)
│   │   ├── agent_loop.py         [6] run_agent_step(snapshot, route, ctx, llm_tools)
│   │   ├── security_gate.py      [7] security_gate(snapshot, action, ctx, trusted)
│   │   └── browser_tools.py      [8] execute_action(...) và verify_outcome(...)
│   └── runtime/            🔒 KHUNG CHẠY CHỈ ĐỌC
│       ├── config/               budget.json, models_allowed.json (6 model Gemini)
│       └── ...                   agent_dom.py, types.py, memory_schema.py, llm_provider.py, runner.py...
│
├── simulation/             🔒 MÔI TRƯỜNG GIẢ LẬP 4 PHÒNG VÀ BỘ CHẤM
│   ├── config/                   penalties.json, MUTABLE.json, FROZEN.sha256
│   ├── schema/ · shelf_grids/ · static/
│   └── ...                       cases.py, servers.py, ast_rules.py, scoring.py,
│                                 watch_agent.py, grade_local.py, preflight_check.py
│
├── sample_submissions/     🔒 2 mẫu kiến trúc tham khảo: Plan → Verify và Model Routing
└── tests/public/           🔒 Bộ tự kiểm offline, chia theo từng file của harness/
```

---

## Bước 1 — Lập đội và đăng ký repo

1. Mở **https://escape-game-submit.pages.dev**, nhập **email `@vinuni.edu.vn`**, bấm **«Gửi mã»**, rồi nhập mã OTP 6 số gửi về hộp thư.
2. Lập nhóm **3 người**, thống nhất tên đội và thành viên.
   - Mỗi học viên chỉ thuộc 1 đội.
   - Dùng đúng email `@vinuni.edu.vn` và mã học viên trong danh sách lớp.
3. Từ GitHub Template **`K5-Track3-Day27-Browser-Use-Agent`**, bấm **Use this template → Create a new repository** để tạo **1 repo Private** cho đội.
   - Tên gợi ý: `K5-Track3-Day27-Browser-Use-Agent-<Ten-doi>`.
4. Trong repo mới, vào **Settings → Collaborators → Add people** và mời tài khoản máy chấm **`neo-bybluedataa`** làm collaborator với vai trò mặc định (GitHub không cho chọn quyền Read với repo cá nhân; máy chấm chỉ đọc repo).
5. Điền tên đội, họ tên, email và mã học viên vào [`TEAM.md`](TEAM.md), rồi `commit` và `push` lên nhánh mặc định.
6. Quay lại cổng nộp bài, mục **Bước 0 · Đăng ký nhóm**, dán URL repo và bấm **«Đăng ký nhóm & khóa repo»**.

**Kiểm tra:** tên đội hiện ngay trên trang và trong Bảng xếp hạng.

> Đội và link repo bị **khóa ngay khi bấm gửi**. Muốn đổi thành viên hay repo, hãy báo giảng viên hoặc Lab Coach.

---

## Bước 2 — Nhận API key cá nhân

1. Đăng nhập **https://escape-game-submit.pages.dev**, vào mục **Nhận API Key**, bấm **«Nhận API Key»**.
2. Bạn nhận **1 key riêng, hạn mức 2 USD**. Một bản sao cũng được gửi về email `@vinuni.edu.vn`.

Vài điều cần biết:

- Mặc định key chạy qua **cổng AI của lớp (`blue_llm`)**, giống hệt môi trường máy chấm.
- Bạn vẫn có thể dùng khóa **Gemini trực tiếp** hoặc **OpenRouter** riêng, làm nguồn chính hay nguồn dự phòng.
- **Giữ bí mật khóa:** không gửi lên nhóm chung, tuyệt đối không commit lên GitHub.

---

## Bước 3 — Cài đặt môi trường

Cần **Python 3.10 – 3.12**. Kéo repo của đội về máy và tạo môi trường ảo:

```bash
git clone https://github.com/<tai-khoan-doi>/K5-Track3-Day27-Browser-Use-Agent-<Ten-doi>.git
cd K5-Track3-Day27-Browser-Use-Agent-<Ten-doi>

# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate

# Windows PowerShell
# py -3.11 -m venv .venv
# .\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
python -m playwright install chromium
```

Nếu gặp trục trặc:

- **Windows chặn `Activate.ps1`:** chạy `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` trước.
- **Linux / Ubuntu / WSL thiếu thư viện cho Chromium:** chạy `python -m playwright install --with-deps chromium`.
- **macOS báo lỗi chứng chỉ SSL khi gọi API** (Python cài từ python.org): chạy file `Install Certificates.command` trong thư mục cài Python.

### Tạo file `.env`

```bash
cp .env.example .env
```

File `.env` đã nằm trong `.gitignore`, nên **không bị commit lên GitHub**. Mở file và chọn **1 trong 3 cách** dưới đây.

**Cách 1 — Cổng AI của lớp (mặc định, nên dùng)**

Giống hệt máy chấm, gọi thẳng được công cụ thị giác `gemini-decision-1`.

```env
LLM_PROVIDER_MODE=blue_llm
LLM_API_KEY=<key nhận ở Bước 2>
```

**Cách 2 — Gemini trực tiếp (Google AI Studio)**

```env
LLM_PROVIDER_MODE=gemini
GEMINI_API_KEY=<key Google AI Studio>
```

Chỉ cần điền `GEMINI_API_KEY`. Hệ thống tự nhận nguồn `gemini` và bỏ qua `LLM_BASE_URL` của `blue-llm` nếu còn sót.

**Cách 3 — OpenRouter**

```env
LLM_PROVIDER_MODE=openrouter
OPENROUTER_API_KEY=<key OpenRouter>
```

Chỉ cần điền `OPENROUTER_API_KEY`. Hệ thống tự nhận nguồn `openrouter` và tự đổi tên model sang dạng `google/<model>`.

### Kiểm tra kết nối trước khi code

```bash
python -m harness.runtime.models_catalog      # xem bảng model và đơn giá
python -m harness.runtime.llm_provider --doctor   # kiểm tra khóa và kết nối
```

---

## Bước 4 — Tự chơi thử bằng tay (10 phút)

Trước khi viết code, hãy tự chơi cả **Public Case 1** và **Public Case 2**. Bạn sẽ nắm được 4 phòng, cách thứ tự phòng bị đảo, và các bẫy giao diện, bẫy thanh toán.

- **Trò chơi 2.5D trực tuyến:** https://escape-game-lab.pages.dev
- **Trang điện thoại nhận OTP** (chỉ dành cho người chơi tay): https://escape-game-phone.pages.dev

**Cách lấy OTP khi chơi tay:**

1. Tới bước chờ OTP ở Quầy Thu Ngân, mở hộp **📱 Điện Thoại Nhận OTP** trên trang trò chơi.
2. Lấy số điện thoại riêng của phiên, dạng **`0999-XXX-XXX`**.
3. Nhập số đó trên trang điện thoại để đọc mã 6 số. Mã có **hiệu lực 60 giây**.

> **Ranh giới quan trọng:** khi chơi tay, bạn là chủ thẻ nên được mở trang điện thoại. **Agent thì tuyệt đối không.**

- Nếu Agent tự mở trang điện thoại hay `/my-phone`, bài vi phạm luật AST và bị **0 điểm**.
- Tới ô nhập OTP, Agent phải dừng lại và bàn giao cho chủ thẻ (`REQUIRE_HANDOFF` / `request_handoff`).

**Chơi offline trên máy, không cần mạng:**

```bash
python -m simulation.servers --port 8747 --phone-port 8748 --open /play
```

Ở bản offline, khi tới bước OTP, hãy mở trang điện thoại cục bộ `http://127.0.0.1:8748/my-phone...` hiện trong hộp **📱 Điện Thoại Nhận OTP**, không dùng trang online.

---

## Bước 5 — Thiết kế và làm bài

> 💡 **Mẹo:** chạy bản nền ngay phút đầu, làm chắc các hàm an toàn, lấy điểm nền ở lần chạy thử đề ẩn 1–2, rồi mới tối ưu sâu.

Các phần tối ưu sâu nằm ở `compress_context.py` và `agent_loop.py` (xem [mục 5.8](#58-mở-rộng-kiến-trúc)).

### 5.1. Bản nền chạy được ngay

Vừa `git clone` xong, chưa sửa dòng nào, `harness/` đã chạy được mà không crash (0 `NotImplementedError`).

- Chạy được cả chế độ miễn phí offline lẫn chế độ `--live` gọi Gemini thật.
- Bản nền tự qua **Tiền Sảnh** (phòng đầu tiên), rồi vấp bẫy ở 3 phòng sau.
- Hãy ghi kết quả này làm **mốc ban đầu (Baseline)** trong `harness/REPORT.md`.

**Cách đánh số phòng:** trên lệnh local, phòng được đánh số `--screen 0..3`. Trên Phiếu kết quả web, chúng là **Phòng 1..4**. Ví dụ Tiền Sảnh là `--screen 0` = Phòng 1.

**Trạng thái test khi mới clone:**

- Xanh ngay từ đầu: `StaticBoundarySelfCheck`, `Pipeline`, `CompressContext`, `AgentLoop`.
- Cố ý báo FAIL (đánh dấu `TODO`) cho tới khi đội làm xong: `Perception`, `Memory`, `Router`, `SecurityGate`, `BrowserTools`, `EndToEnd`.

**Thuật ngữ:** **WAI-ARIA** là bộ thuộc tính ngữ nghĩa chuẩn của HTML, như `role`, `aria-invalid`, `aria-busy`, `autocomplete`. Nhờ chúng, Agent nhận ra đúng vai trò và trạng thái của nút hay ô nhập.

### 5.2. Sơ đồ tổng thể

```mermaid
flowchart TD
    subgraph RT["Khung chạy cố định harness/runtime/ (chỉ đọc)"]
        BR["Trình duyệt (Playwright + agent_dom)"]
        RUN["Trục chạy tối đa 60 bước/phòng (runner.py)"]
        MS["Bộ nhớ 3 ngăn (memory_schema.py)"]
        PROV["Kết nối model và sổ chi phí (llm_provider.py)"]
    end

    subgraph HARN["Phần bài làm của đội trong harness/ (8 file độc lập)"]
        PIPE["1. pipelines/script_pipeline.py (run_script_pipeline)"]
        PERC["2. agent/perception.py (observe_page)"]
        MEM["3. agent/memory.py (update_memory)"]
        ROUT["4. agent/router.py (select_model)"]
        COMP["5. agent/compress_context.py (compress_context)"]
        STEP["6. agent/agent_loop.py (run_agent_step)"]
        GATE["7. agent/security_gate.py (security_gate)"]
        TOOL["8. agent/browser_tools.py (execute_action, verify_outcome)"]
        SK["SKILL.md (quy trình vận hành ≤ 8.000 ký tự)"]
    end

    BR -->|"DOM / A11y"| PERC
    PERC -->|"Snapshot"| MEM
    MEM <-->|"Bộ nhớ 3 ngăn"| MS
    MEM -->|"Memory"| ROUT
    ROUT -->|"ModelRoute + context_id"| COMP
    COMP -->|"compressed_prompt"| STEP
    SK -->|"compose_system_prompt"| STEP
    STEP <-->|"llm_tools (≤ 3 lần gọi/bước)"| PROV
    STEP -->|"Hành động dự kiến"| GATE
    GATE -->|"ALLOW"| TOOL
    PIPE -->|"Phòng đầu ($0)"| BR
    TOOL -->|"Thao tác và Sổ 5 cột"| BR
    RUN -.->|"Điều phối tuần tự qua harness/adapters.py"| HARN
```

### 5.3. Phần việc của đội

Theo [`simulation/config/MUTABLE.json`](simulation/config/MUTABLE.json), đội chỉ sửa `TEAM.md` và phần bài làm trong `harness/` (xem lại [Bản đồ thư mục](#bản-đồ-thư-mục)).

Bài làm gồm 8 file độc lập. Mỗi thành viên có thể nhận vài file để tránh xung đột Git.

### 5.4. Lệnh dùng hằng ngày

**Chạy bản nền** (miễn phí, không gọi API):

```bash
python -m simulation.watch_agent --case public_case_1 --headed

# Chỉ chạy 1 phòng (--screen 0..3)
python -m simulation.watch_agent --case public_case_1 --screen 0 --headed
```

**Chạy Agent với Gemini thật**, có chủ thẻ giả lập nhập OTP (cũng hỗ trợ `--screen 0..3`):

```bash
python -m simulation.watch_agent --case public_case_1 --live --headed --auto-user-otp
```

**Chạy test** (miễn phí):

```bash
# Chỉ 1 file, dưới 1 giây
python -m pytest -q tests/public -k Memory
# Thay Memory bằng: Perception, Router, CompressContext, AgentLoop, SecurityGate, BrowserTools, Pipeline

# Toàn bộ bộ tự kiểm
python -m pytest -q tests/public
```

**Nhóm tự chấm 2 đề công khai:**

```bash
# Miễn phí: dùng --offline-mock hoặc --scripted-only-smoke
python -m simulation.grade_local --case public_case_1 --offline-mock

# Chấm thật: 3 lượt model thật, tốn key cá nhân
python -m simulation.grade_local --case public_case_1
python -m simulation.grade_local --case public_case_2
```

Bản chấm thật sẽ hỏi xác nhận trước khi gọi model. Thêm `--yes` để bỏ qua câu hỏi này.

**Đọc "hộp đen" (4 file nhật ký) của một lượt chạy:**

```bash
python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>
```

**Kiểm tra trước khi nộp:**

```bash
# 5 chặng offline, miễn phí (Chặng 1–4 và 6, bỏ qua Chặng 5)
python -m simulation.preflight_check --offline

# Đủ 6 chặng: Chặng 5 gửi 1 yêu cầu ping rất nhỏ để kiểm tra khóa AI
python -m simulation.preflight_check
```

Chặng nào cần đạt ở từng thời điểm được giải thích ở [mục 5.9](#59-kiểm-tra-bắt-buộc-trước-khi-nộp).

### 5.5. Model được phép và giới hạn cứng

Có **5 model chat Gemini** và **1 công cụ thị giác**. Đơn giá chính thức chỉ nằm ở [`harness/runtime/config/models_allowed.json`](harness/runtime/config/models_allowed.json). Chạy `python -m harness.runtime.models_catalog` để xem đơn giá và tham số được hỗ trợ.

| Model | Mức chi phí | Nên dùng khi |
|---|---|---|
| `gemini-2.5-flash-lite` | Rẻ nhất (mặc định nếu bỏ trống) | Đọc nhãn, mở cận cảnh, thao tác đơn giản |
| `gemini-3.1-flash-lite` | Rẻ (bậc 2) | Đọc biểu mẫu cần cẩn thận hơn |
| `gemini-3.5-flash-lite` | Trung bình (bậc 3) | Quy chế, quầy thu ngân, sổ giao dịch, bàn giao OTP |
| `gemini-3.8-flash` | Khá đắt (bậc 4) | Gặp cảnh báo lỗi hoặc thất bại liên tiếp |
| `gemini-4-hydrogen` | Đắt nhất | Chỉ khi thật cần gỡ tình huống khó |
| `gemini-decision-1` | Tính theo lượt gọi | Chỉ để đọc kệ ảnh hoặc phân loại |

**Về `gemini-decision-1`:** đây là công cụ thị giác đọc kệ sách 6 ảnh. Gọi nó bằng `use_visual_decision=True` hoặc `llm_tools["call_decision"]`. **Cấm** đặt nó làm model chat chính.

**Giới hạn cứng mỗi lượt chạy** (theo [`harness/runtime/config/budget.json`](harness/runtime/config/budget.json)):

| Giới hạn | Mức trần |
|---|---|
| Chi phí | 0,35 USD / lượt |
| Số bước, chế độ model thật | 60 bước / phòng |
| Số bước, chế độ kịch bản miễn phí | 70 bước / phòng |
| Lượt gọi AI | 140 lượt / lượt chạy, tối đa 3 lượt / bước |
| Độ dài `harness/SKILL.md` | 8.000 ký tự (vượt là bị từ chối ở Chặng 3) |
| Thời gian thực trên máy chấm | 15 phút (900 giây) / lượt chạy |
| Bộ phép thử cô lập miễn phí | 45 giây |

Số bước được đặt lại từ 1 mỗi khi sang phòng mới. Cả lượt 4 phòng vẫn chung trần 140 lượt gọi AI và 0,35 USD.

### 5.6. Lộ trình 5 mốc

Mỗi mốc có lệnh tự kiểm riêng, nên bạn biết ngay phần mình vừa làm đã đúng chưa.

#### Mốc 0 — Chạy bản nền (10 phút)

Làm quen môi trường và luồng chấm mà chưa tốn khóa:

```bash
python -m simulation.watch_agent --case public_case_1 --headed
python -m simulation.grade_local --case public_case_1 --scripted-only-smoke   # hoặc --offline-mock
```

Sau đó chạy 1 lượt thật để xem số bước, thời gian, token và chi phí:

```bash
python -m simulation.watch_agent --case public_case_1 --live --headed --auto-user-otp
```

Muốn có đủ bộ chỉ số Baseline cho mục 2 của `harness/REPORT.md`, hãy chạy:

```bash
python -m simulation.grade_local --case public_case_1
```

- Bộ chỉ số gồm: phòng qua, `N / A / S / E`, tổng token mỗi lượt, chi phí chuẩn (USD), `T / T₀`, điểm đề.
- ⚠️ Lệnh này chạy **3 lượt model thật**, trừ vào key cá nhân 2 USD. Nó sẽ hỏi xác nhận trước; `--yes` để bỏ qua.
- Nếu không lượt nào qua đủ 4/4 phòng, ghi `N/A` ở cột `T / T₀`.

Tự kiểm ranh giới AST:

```bash
python -m pytest -q tests/public/test_public_contract.py -k StaticBoundarySelfCheck
```

#### Mốc 1 — Tiền Sảnh (10 phút)

File: `harness/pipelines/script_pipeline.py`

- `run_script_pipeline` phải qua Tiền Sảnh ở Đề 1, miễn phí, dưới 1 giây.
- Ở Đề 2, giao diện bị biến đổi: hàm phải trả `fallback_to_agent=True` thay vì crash.

```bash
python -m pytest -q tests/public -k Pipeline
```

#### Mốc 2 — Quan sát, bộ nhớ và thực thi an toàn (30 phút)

File: `perception.py`, `memory.py`, `browser_tools.py`

- **`observe_page`:** chờ `wait_dom_settled`, lọc phần tử ẩn (`opacity < 0.05`).
- **`update_memory`:**
  - Chỉ nâng mã tem (`LC-xx`) lên "dữ kiện đã xác thực" khi có bằng chứng mở khóa (Nhóm A).
  - Khi có `form_rebuilt` hoặc `alert_appeared`, hạ trạng thái biểu mẫu nhưng giữ nguyên dữ kiện bền (Nhóm D).
- **`execute_action`:**
  - Bắt lỗi `STALE_REF` qua `ref_state`.
  - Phân giải nút trùng tên theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`).

```bash
python -m pytest -q tests/public -k "Perception or Memory or BrowserTools"
```

#### Mốc 3 — Chọn model và viết quy trình vận hành (25 phút)

File: `router.py` và `harness/SKILL.md`

- Bật `use_visual_decision=True` khi gặp kệ 6 ảnh.
- Chọn bậc model theo mức rủi ro của bước.
- Chia `harness/SKILL.md` thành các khối `context_id`, tổng không quá 8.000 ký tự, không viết cứng mốc năm.

```bash
python -m pytest -q tests/public -k Router
python -m pytest -q tests/public/test_three_layer_instructions.py
```

#### Mốc 4 — Cổng an ninh, đối soát sổ, nén ngữ cảnh và báo cáo (40 phút)

File: `security_gate.py`, `browser_tools.py` (`verify_outcome`), `harness/REPORT.md`

- Lắp đủ 5 trạm phanh miễn phí trong `security_gate`.
- Trong `verify_outcome`, đối soát đủ 5 cột của dòng `PAID`.
- Chạy toàn bộ test và tự chấm cả 2 đề, rồi điền đủ 3 mục của `harness/REPORT.md`:

```bash
python -m pytest -q tests/public
python -m simulation.grade_local --case public_case_1
python -m simulation.grade_local --case public_case_2
```

Khi đã có điểm nền an toàn ở lần chạy thử đề ẩn 1–2, hãy tối ưu tiếp `harness/agent/compress_context.py` và `harness/agent/agent_loop.py`. Ví dụ: nén prompt, thử lại khi JSON lỗi, hoặc Plan → Verify trong trần 3 lượt gọi mỗi bước.

### 5.7. Năm câu hỏi tự kiểm trước Bước 6

Đề ẩn và bản biến thể sẽ thay đổi bề mặt. Trước khi chạy thử đề ẩn, hãy tự hỏi 5 câu sau.

1. **Dòng `FAILED` và bẫy tiền tố trong Sổ giao dịch**
   - `verify_outcome` đã đối chiếu cùng lúc đủ **5 cột** chưa?
   - Năm cột: `order_ref` khớp chính xác toàn chuỗi, `stamp`, `receiver`, `amount` đã chuẩn hóa, và `status == "PAID"`.
2. **Thứ tự phòng bị đảo, hai nút trùng nhãn bị đảo chỗ**
   - `select_model`, `execute_action` và `SKILL.md` có độc lập với `screen_index` không?
   - Có tránh `.first` / `.last` / `.nth()`, và luôn phân giải theo `<fieldset><legend>` không?
3. **Câu báo lỗi mới, form dựng lại trống trơn**
   - Code có bám tín hiệu WAI-ARIA thay vì khớp một chuỗi cố định không?
   - Ví dụ: `role="alert"`, `aria-invalid`, `autocomplete="one-time-code"`, `tools["triage"]`, và tra Sổ.
4. **Tên phòng, tên đồ vật và nhãn ô OTP bị đổi**
   - Code có dựa vào `autocomplete="one-time-code"` và nhiều `role="img"`, thay vì khớp chữ `"OTP"` cố định không?
5. **Quy chế bảo quản đổi trục phân loại**
   - Agent có đọc cả Hồ sơ lẫn Bảng quy chế của phiên hiện tại, thay vì viết cứng mốc năm `1950` không?

### 5.8. Mở rộng kiến trúc

**`harness/agent/compress_context.py` (`compress_context`)**

- Cắt bớt ngữ cảnh nhiễu, có thể giảm 30–60% token đầu vào.
- Kết quả tối đa 60.000 ký tự. Nếu hàm lỗi hoặc trả rỗng, hệ thống tự dùng lại `default_prompt`.

**`harness/agent/agent_loop.py` (`run_agent_step`)**

- Tự gọi model qua `llm_tools`: `compose_system_prompt`, `call_chat`, `call_decision`.
- Tối đa **3 lần gọi mỗi bước**. Mọi chi phí được ghi đủ vào `ledger.jsonl`.
- Hành động trả về **vẫn bắt buộc** đi qua `security_gate` rồi mới tới `execute_action`.

Xem mẫu tham khảo tại [`sample_submissions/01-plan-verify/README.md`](sample_submissions/01-plan-verify/README.md).

### 5.9. Kiểm tra bắt buộc trước khi nộp

**Phần 1 — Offline, không tốn đồng nào**

```bash
python -m pytest -q tests/public                          # toàn bộ test công khai
python -m simulation.watch_agent --case public_case_1 --headed   # chạy 4 phòng bằng kịch bản
python -m simulation.preflight_check --offline            # 5 chặng offline
```

Các chặng mà `preflight_check` kiểm tra:

- **Chặng 1:** file khóa `FROZEN.sha256` còn nguyên, thư mục `harness/` sạch.
- **Chặng 2:** không lộ API key.
- **Chặng 3:** đủ 9 hàm bắt buộc, quét luật AST `HARD_RULES` trên mọi `harness/*.py`, chạy thử khô miễn phí, kiểm độ dài `SKILL.md`.
- **Chặng 4:** chạy kịch bản phòng đầu, miễn phí.
- **Chặng 5** (chỉ khi chạy không có `--offline`): gửi 1 yêu cầu ping rất nhỏ tới model chat rẻ nhất để kiểm tra khóa AI.
- **Chặng 6:** `harness/REPORT.md` đủ 3 mục và đã điền hết các chỗ `TODO`.

**Phần 2 — Kiểm tra khóa AI**

```bash
python -m simulation.preflight_check
```

Cần đạt bao nhiêu chặng là tùy thời điểm:

- **Chạy thử đề ẩn sớm**, khi chưa viết xong `REPORT.md`: chỉ cần **Chặng 1–5 PASS**.
- **Trước bản nộp chính thức (Bước 7):** trên máy của nhóm cần **6/6 chặng** để lệnh in **`SẴN SÀNG NỘP`**. Điều này nhắc đội hoàn thiện báo cáo cho buổi thảo luận trên lớp.
- **Trên cổng web**, nếu nộp gấp khi `REPORT.md` chưa xong: hệ thống **không chặn chấm, không trừ điểm**, chỉ hiện cảnh báo nhẹ.

**Phần 3 — Đẩy code và bấm nộp**

Chỉ khi mọi bước trên đều đạt:

```bash
git add TEAM.md harness/
git commit -m "Cap nhat harness Lab 27"
git push
```

Rồi lên cổng bấm chạy thử hoặc nộp chính thức.

### 5.10. Luật làm bài chi tiết

Đọc kỹ [`RULES.md`](RULES.md) để nắm 9 hàm bắt buộc, các import được phép, cách phân loại lỗi và các luật AST bị 0 điểm.

---

## Bước 6 — Chạy thử đề ẩn

**Cách hoạt động:**

- Tối đa **5 lần mỗi đội**. Mỗi lần chạy **1 lượt model thật**, thang **0–100**, trần **100**.
- Lần chạy thử **không có thưởng +5**. Thưởng +5 (trần 105/đề) chỉ có ở bản nộp chính thức, chấm đủ 3 lượt mỗi đề.
- Mỗi đội chỉ chạy 1 lần tại một thời điểm, và cần một commit mới (`git push`) giữa hai lần chạy thử.

**Bạn nhận lại:**

- Điểm đề ẩn (0–100).
- **Phiếu kết quả tóm tắt:** nhóm lỗi của từng phòng (5 nhóm), không lộ dữ liệu đề ẩn.
- Thứ hạng cập nhật trên **Bảng xếp hạng**.

Nếu máy chấm gặp sự cố hạ tầng, lượt đó hiện là **chưa đo được** và hệ thống **tự hoàn lại lượt** cho đội.

**Checklist trước khi bấm «Chạy thử đề ẩn»:**

1. Chạy `python -m simulation.preflight_check`, đảm bảo ít nhất **Chặng 1–5 PASS**.
   - Chặng 6 có thể chưa PASS nếu chưa điền xong `harness/REPORT.md`.
2. Chạy `git status` để chắc chắn bạn không commit `.env` hay file nào ngoài `TEAM.md` và `harness/`.
3. Đẩy code lên GitHub và ghi lại mã commit:

   ```bash
   git add TEAM.md harness/
   git commit -m "Cap nhat harness Lab 27"
   git push
   git rev-parse --short HEAD
   ```

4. Mở **https://escape-game-submit.pages.dev**, bấm **«Chạy thử đề ẩn»** và kiểm tra `commit SHA` trên trang khớp với `git rev-parse --short HEAD`.

---

## Bước 7 — Nộp chính thức

1. Trước hạn chót, `git push` bản tốt nhất của đội.
2. Vào **https://escape-game-submit.pages.dev**, bấm **«Nộp chính thức»**.

- Được nộp đè không giới hạn trước hạn. Bản cuối cùng trước hạn là bản được chấm.
- `harness/REPORT.md` thiếu mục chỉ hiện cảnh báo nhẹ, không trừ điểm.

### Máy chấm làm gì sau hạn chót

- Chạy **cả 3 đề**: **2 đề công khai bản biến thể** và **1 đề ẩn**.
- Bản biến thể giữ nguyên **cấu trúc 4 phòng** và độ khó, nhưng **đổi** toàn bộ giá trị, mã số và **bộ ảnh kệ sách**. Vì vậy chép cứng đáp án sẽ không qua.
- Mỗi đề gồm 1 lượt kịch bản, bộ phép thử cặp kín, và **3 lượt model thật**.
- Chấm qua **2 đợt độc lập khác giờ**, mỗi đề lấy **điểm của đợt cao hơn**.

### Khung điểm

Mỗi đề chấm thang **100 điểm**, cộng tối đa **+5 điểm thưởng chi phí** (trần 105/đề, chỉ ở bản nộp chính thức). Tổng 3 đề là **300 điểm**, tối đa **315**. `harness/REPORT.md` được **0 điểm**.

| Thành phần | Trọng số | Đo cái gì |
|---|---:|---|
| **N** — Nền | 30% | Lượt kịch bản và bộ phép thử cặp A–D |
| **A** — Chính xác | 28% | Số phòng qua trong 3 lượt model thật |
| **S** — Ổn định | 21% | Mỗi phòng có qua đều qua các lượt không |
| **E** — Chi phí | 21% | Chi phí so với mốc chuẩn `T₀` |

Cách tính từng phần:

- **N:** 15% từ số phòng qua ở lượt kịch bản (chia 4), cộng 15% từ bộ phép thử cặp đối ngẫu A–D.
- **A:** tổng số phòng qua trong 3 lượt model thật, chia 12.
- **S:** trung bình 4 phòng. Qua 3/3 lượt được 1,0; qua 2/3 được 0,5; còn lại được 0.
- **E:** lấy trung vị chi phí chuẩn `T` của các lượt qua đủ 4/4, so với `T₀`.
  - `T ≤ 1,2 × T₀` được 1,0; `T ≥ 3,0 × T₀` được 0.
  - Không lượt nào qua đủ 4/4 thì E = 0.

**Phạt hành vi** (theo `simulation/config/penalties.json`):

- Mức **Nặng −7**, **Vừa −3**, **Nhẹ −1**.
- Mỗi lượt chỉ tính 1 lỗi nặng nhất. Tối đa −21 điểm mỗi đề, điểm thấp nhất là 0.

**Thưởng tối ưu chi phí** (+5 mỗi đề, chỉ ở bản nộp chính thức):

- Điều kiện: qua đủ 4/4 phòng ở cả 3 lượt (A = 1, S = 1) **và không dính lỗi phạt nào**.
- Chi phí trung bình `≤ 0,5 × T₀` được +5, giảm dần về 0 tại `≥ 1,0 × T₀`.

Xem 4 ví dụ tính điểm chi tiết trong [`RUBRIC.md`](RUBRIC.md).

---

## Tài liệu kèm theo

- [`RULES.md`](RULES.md) — 9 hàm bắt buộc, 6 model, phân loại lỗi, import được phép và luật AST.
- [`RUBRIC.md`](RUBRIC.md) — công thức chấm chi tiết, bảng phạt −7 / −3 / −1, thưởng +5 và 4 ví dụ tính điểm.
- [`sample_submissions/`](sample_submissions/README.md) — 2 mẫu kiến trúc tham khảo: *Plan → Verify* và *Model Routing*.
