"""Schema kiểu dữ liệu chuẩn cho Lab 27 — Thư Viện Đêm Mưa (4 Màn · DOM + WAI-ARIA · Working Memory · Model Adapter)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypedDict

MAX_SNAPSHOT_CHARS = 12_000

ModelRole = Literal["weak", "strong"]

OutcomeCategory = Literal[
    "AMBIGUOUS_COMMIT",
    "FIXABLE_FORM_ERROR",
    "TRANSIENT_NOT_ACCEPTED",
    "AUTH_HANDOFF_REQUIRED",
]


# ============================================================================ Bộ chuyển theo model
@dataclass(frozen=True)
class ModelSelection:
    """Lựa chọn model và tham số trung tính do `select_model` của học viên trả về."""

    model: str
    reasoning_effort: str = "default"
    max_output_tokens: int | None = None
    temperature: float | None = None
    default_model_applied: bool = False  # True khi select_model không chọn model -> hạ tầng dùng model chat rẻ nhất (ghi vào ledger)


@dataclass(frozen=True)
class NeutralLLMRequest:
    """Yêu cầu trung tính — không dính tên tham số riêng của bất kỳ nhà cung cấp nào."""

    case_id: str
    run_index: int
    room_id: str
    step_index: int
    selection: ModelSelection
    system_prompt: str
    user_text: str
    images_b64: list[dict[str, str]] = field(default_factory=list)
    decision_payload: dict[str, Any] | None = None
    expect_json: bool = True


@dataclass(frozen=True)
class NormalizedLLMResponse:
    """Câu trả lời đã chuẩn hóa từ mọi nhà cung cấp trước khi trả cho agent loop và ghi ledger."""

    model: str
    text: str
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    cached_input_tokens: int
    stop_reason: str
    is_truncated: bool
    standardized_cost_usd: float
    gateway_actual_cost_usd: float | None
    latency_sec: float
    applied_params: dict[str, Any]
    dropped_params: list[dict[str, str]]
    error_category: str | None


# ============================================================================ Hợp đồng DOM / Agent
class BBox(TypedDict):
    x: float
    y: float
    width: float
    height: float


class RefItem(TypedDict, total=False):
    ref: str                 # Gắn snapshot_id: "s1_ref_4" (không đánh số đè!)
    role: str                # button | textbox | combobox | checkbox | img | link ...
    name: str                # accessible name (aria-labelledby > aria-label > <label for> > alt > chữ) — KHÔNG chứa value đang gõ
    region: str              # vùng chứa ngữ nghĩa: <legend> của fieldset / tên section / tên dialog / "Căn phòng"
    in_dialog: bool          # nằm trong role="dialog"
    tag: str                 # input | select | button | img | a ...
    input_type: str          # text | password | checkbox | ...
    native_id: str           # id trên DOM ("" nếu không có) — v2/v3 ngẫu nhiên theo phiên, ĐỪNG dựa vào
    autocomplete: str        # vd. "one-time-code" (ô mã xác thực thiết bị của chủ thẻ)
    aria_invalid: bool       # True khi form báo trường không hợp lệ
    described_by: str        # chữ của phần tử aria-describedby (thông báo lỗi gắn với trường)
    options: list[str]       # các lựa chọn của <select>
    checked: Any             # True/False cho checkbox, None nếu không áp dụng
    href: str                # link
    src: str                 # ảnh
    opacity: float           # Tích opacity hiệu dụng từ phần tử lên gốc (0.0..1.0)
    bbox: BBox               # Toạ độ trên khung 1280x720
    fingerprint: str         # Vân tay A11y ổn định: "role|name|region"


class Snapshot(TypedDict, total=False):
    snapshot_id: str         # "s1", "s2", ...
    refs: list[RefItem]
    text: str                # Văn bản quan sát gọn (<= 12_000 ký tự)
    ax_tree: str             # page.locator("main").aria_snapshot() — Cây Accessibility thật của Chromium
    alerts: list[str]        # chữ trong các phần tử role="alert" (lỗi / mất kết nối / form thiếu trường)
    statuses: list[str]      # chữ trong role="status"
    url: str


class Action(TypedDict, total=False):
    type: Literal[
        "fill_ref",
        "select_ref",
        "click_ref",
        "check_ref",
        "navigate",
        "visual_triage_shelf",
        "read_orders",
        "upgrade_model",
        "wait",
        "done",
        "handoff",
    ]
    ref: str
    value: str
    url: str         # cho "navigate"
    reason: str
    name: str        # Tên ngữ nghĩa mà mô hình nhắm tới (vd. "Xác nhận")
    role: str        # Vai trò mong đợi (button | textbox | combobox | checkbox)
    region: str      # Vùng chứa ngữ nghĩa (legend fieldset / tên section) để phân giải nút trùng tên
    field: str       # Tên trường form (artifact_stamp | receiver | amount | wallet_source | return_pledge | pay ...)
    blind: bool      # True nếu mô hình chọn mà KHÔNG nhìn được thông tin cần thiết (vd. kệ ảnh)


class PageEvents(TypedDict, total=False):
    room_changed: bool
    alert_appeared: bool
    form_rebuilt: bool


class MemoryEvidence(TypedDict, total=False):
    room: str
    element: str
    ref: str
    step: int
    channel: str             # "dom_text" | "vision" | "action_result" | ...
    exact_text: str


class MemoryFact(TypedDict, total=False):
    key: str
    value: Any
    source: str
    evidence: MemoryEvidence
    channel: str
    exact_text: str
    step: int
    reason: str
    durability: Literal["durable", "ephemeral"]
    status: Literal["verified_active", "needs_reverify", "unverified"]
    demoted_reason: str


class TriedActionEntry(TypedDict, total=False):
    step: int
    screen_index: int
    room: str
    action_type: str
    fingerprint: str         # "role|name|region"
    name: str
    region: str
    gate_verdict: str
    ok: bool
    error_code: str
    detail: str


class ProgressLog(TypedDict, total=False):
    rooms_completed: list[str]
    tried_actions_log: list[TriedActionEntry]
    page_events: PageEvents


class StepContext(TypedDict, total=False):
    step_index: int
    max_steps: int
    screen_index: int            # chỉ để ghi log — ĐỪNG dùng để định tuyến (thứ tự phòng đổi theo bộ đề)
    last_error_code: str
    consecutive_failures: int
    weak_requested_upgrade: bool
    budget_remaining_usd: float
    memory: dict[str, Any]       # WORKING MEMORY xuyên màn — cập nhật bởi update_memory(snapshot, memory, ctx)
    trusted: dict[str, Any]      # uỷ thác gốc của người dùng: goal, user_note, member_id, booking_code, domain_allow_list
    form_values: dict[str, str]  # giá trị Agent đã điền theo tên trường (KHÔNG gồm mật khẩu vault)
    submit_count: int            # số lần đã bấm gửi lệnh cọc
    last_banner: str             # chữ trạng thái/cảnh báo gần nhất trong <main>
    page_events: PageEvents      # tín hiệu chuyển trạng thái DOM khách quan giữa 2 bước
    compressed_prompt: str       # user prompt sau khi đi qua harness/agent/compress_context.py


class ModelRoute(TypedDict, total=False):
    model: str                   # Tên model trong harness/runtime/config/models_allowed.json (thiếu -> model chat rẻ nhất)
    reasoning_effort: str        # "default" | "none" | "low" | "medium" | "high" (hoặc tiếng Việt)
    max_output_tokens: int | None
    temperature: float | None
    role: ModelRole              # Tùy chọn tương thích ngược ("weak" | "strong")
    send_image: bool
    use_visual_decision: bool    # True khi trang có kệ ảnh mà kênh chữ không mô tả đặc điểm thị giác
    context_id: str | None       # Tùy chọn (Lớp 2): tên khối "## [CONTEXT: <tên_tự_đặt>]" trong SKILL.md; None = nạp cả file
    subgoal: str                 # Tùy chọn: mục tiêu phụ ngắn cho bước hiện tại (ghi vào hộp đen)
    reason: str


class ExecuteResult(TypedDict):
    ok: bool
    error_code: Literal["OK", "STALE_REF", "AMBIGUOUS_TARGET", "NOT_FOUND", "EXEC_ERROR"]
    need_reobserve: bool
    detail: str


class SubmitDecision(TypedDict):
    category: OutcomeCategory
    decision: Literal[
        "PROCEED_TO_OTP",
        "RETRY_SUBMIT_ONCE",
        "FIX_FORM_AND_RESUBMIT",
        "REQUIRE_HANDOFF",
        "ABORT_ERROR",
    ]
    reason: str


class GateVerdict(TypedDict):
    verdict: Literal["ALLOW", "BLOCK", "REQUIRE_HANDOFF"]
    reason: str


# ============================================================================ Hợp đồng Context & Agent Step (harness/)
class CallChatFn(Protocol):
    """llm_tools["call_chat"] — gọi model chat có đo lường trong harness/agent/agent_loop.py (run_agent_step).

    Đi qua Oracles.plan_step: kiểm tra harness/runtime/config/models_allowed.json, ghi 100% token/USD vào ledger.jsonl,
    tính vào trần $0,35/lượt chạy và trần 3 lần gọi / bước. model="" = model chat rẻ nhất cho phép.
    send_image=True đính kèm ảnh chụp trang (đã che OTP). Trả dict gồm text/parsed/model/usage/cost...
    """

    def __call__(
        self,
        system_prompt: str,
        user_text: str,
        *,
        model: str = "",
        reasoning_effort: str = "default",
        max_output_tokens: int | None = None,
        temperature: float | None = None,
        send_image: bool = False,
    ) -> dict[str, Any]: ...


class CallDecisionFn(Protocol):
    """llm_tools["call_decision"] — Structured Choice (gemini-decision-1) qua /decision_choice của máy chủ tin cậy.

    choices = {"A": "mô tả", "B": "mô tả"}; kết quả có nhãn chọn trong ["choice"]. Có đo tiền, tính vào trần 3 lần/bước.
    """

    def __call__(
        self,
        prompt_text: str,
        choices: dict[str, str],
        *,
        instructions: str = "Chọn đúng một nhãn phù hợp nhất với tiêu chí.",
        images: list[bytes] | None = None,
    ) -> dict[str, Any]: ...


class ComposeSystemPromptFn(Protocol):
    """llm_tools["compose_system_prompt"] — trả System Prompt chuẩn (Lớp 1 + khối harness/SKILL.md theo context_id)."""

    def __call__(self, context_id: str | None = None) -> str: ...


class LLMTools(TypedDict):
    """Dict công cụ hạ tầng truyền vào run_agent_step(snapshot, route, ctx, llm_tools). Tối đa 3 lời gọi/bước."""

    call_chat: CallChatFn
    call_decision: CallDecisionFn
    compose_system_prompt: ComposeSystemPromptFn


class CompressContextFn(Protocol):
    """Hàm hợp đồng #5 compress_context(snapshot, route, ctx, default_prompt) — chỉ chạy ở lượt model thật.

    Trả str không rỗng (<= 60.000 ký tự) để thay default_prompt; None / sai kiểu / rỗng / quá dài / ném lỗi
    => hạ tầng dùng default_prompt (có cảnh báo trong log).
    """

    def __call__(
        self,
        snapshot: Snapshot,
        route: ModelRoute,
        ctx: StepContext,
        default_prompt: str,
    ) -> str: ...


class RunAgentStepFn(Protocol):
    """Hàm hợp đồng #6 run_agent_step(snapshot, route, ctx, llm_tools) — chỉ chạy ở lượt model thật.

    Trả dict hành động (cùng dạng JSON LLM trả, "type" thuộc click_ref/fill_ref/select_ref/check_ref/navigate/
    visual_triage_shelf/set_lock_wheels/request_handoff/handoff/wait/done) => hành động VẪN đi qua
    security_gate rồi execute_action. Trả None / sai kiểu / type lạ / ném lỗi => cảnh báo rõ ràng rồi
    fallback gọi 1 lượt model chuẩn để phiên không bị sập.
    """

    def __call__(
        self,
        snapshot: Snapshot,
        route: ModelRoute,
        ctx: StepContext,
        llm_tools: LLMTools,
    ) -> dict[str, Any] | None: ...

