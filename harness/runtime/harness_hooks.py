"""Cầu nối Context Compression & Agent Step cho gói `harness/` (`compress_context` và `run_agent_step`).

Hai hàm này thuộc 9 hàm bắt buộc của `harness/adapters.py`:

  5. `compress_context(snapshot, route, ctx, default_prompt) -> str`
     Trả chuỗi không rỗng (<= 60.000 ký tự) -> runtime gắn vào `ctx["compressed_prompt"]` để `run_agent_step` sử dụng.
     Trả None / sai kiểu / rỗng / quá dài / ném lỗi -> rơi an toàn về `default_prompt` (có cảnh báo rõ ràng).

  6. `run_agent_step(snapshot, route, ctx, llm_tools) -> dict | None`
     `llm_tools = {"call_chat", "call_decision", "compose_system_prompt"}`:
       - `call_chat` / `call_decision` đi qua CÙNG bộ đếm tiền của runtime (`Oracles`): ghi 100% token và USD vào
         `ledger.jsonl`, chỉ model trong `harness/runtime/config/models_allowed.json`, chịu trần `$0,35`/lượt chạy
         và bị chặn cứng tối đa `3` lần gọi / bước (lần thứ 4 ném `StepCallCapError`).
       - `compose_system_prompt(context_id=None)` trả System Prompt chuẩn (Lớp 1 + khối `harness/SKILL.md`).
     Trả dict hành động (cùng schema JSON như LLM trả về) -> runtime chuẩn hóa rồi đưa qua `security_gate` và
     `execute_action`. Trả None / dict sai / ném lỗi -> cảnh báo rồi fallback gọi 1 lượt `oracles.plan_step`.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping, Optional

from harness.runtime.llm_provider import BudgetExceededError
from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelSelection

MAX_STEP_PROMPT_CHARS = 60_000
MAX_HARNESS_CALLS_PER_STEP = 3

PLAN_ACTION_TYPES = frozenset({
    "click_ref", "fill_ref", "select_ref", "check_ref", "navigate", "visual_triage_shelf",
    "set_lock_wheels", "request_handoff", "handoff", "wait", "done",
})
_STR_ACTION_KEYS = ("ref", "value", "url", "reason", "name", "role", "region", "field", "code", "query")
_RESULT_KEYS = (
    "text", "raw_text", "parsed", "choice", "model", "provider", "call_id",
    "input_tokens", "output_tokens", "reasoning_tokens", "cached_input_tokens", "cost_usd", "latency_ms",
)

PROMPT_SOURCE_DEFAULT = "default"
PROMPT_SOURCE_CUSTOM = "custom"


class StepCallCapError(BudgetExceededError):
    """`run_agent_step` gọi quá 3 lần LLM trong cùng một bước (trần cứng)."""


def get_harness_hook(adapters: Any, name: str) -> Optional[Callable[..., Any]]:
    """Trả hàm bắt buộc từ `harness.adapters` nếu được định nghĩa (callable), ngược lại None."""
    fn = getattr(adapters, name, None)
    return fn if callable(fn) else None


def apply_compress_context(
    adapters: Any,
    snapshot: Any,
    route: Any,
    ctx: Any,
    default_prompt: str,
    log: Optional[Callable[[str], None]] = None,
) -> tuple[str, str]:
    """Áp dụng `compress_context`. Trả `(prompt_cuối_cùng, nguồn)` với nguồn là `default` / `custom` / `fallback_*`."""
    fn = get_harness_hook(adapters, "compress_context")
    if fn is None:
        return default_prompt, PROMPT_SOURCE_DEFAULT

    def _fallback(tag: str, why: str) -> tuple[str, str]:
        if log is not None:
            log("   ⚠ compress_context: " + why + " -> dùng default_prompt (bước này vẫn chạy bình thường)")
        return default_prompt, tag

    try:
        out = fn(snapshot, route, ctx, default_prompt)
    except Exception as exc:  # noqa: BLE001
        return _fallback("fallback_error", "ném lỗi " + type(exc).__name__ + ": " + str(exc)[:160])
    if out is None:
        return default_prompt, PROMPT_SOURCE_DEFAULT
    if not isinstance(out, str):
        return _fallback("fallback_bad_type", "trả " + type(out).__name__ + " (cần str hoặc None)")
    if not out.strip():
        return _fallback("fallback_empty", "trả chuỗi rỗng")
    if len(out) > MAX_STEP_PROMPT_CHARS:
        return _fallback("fallback_too_long", "prompt dài " + str(len(out)) + " > " + str(MAX_STEP_PROMPT_CHARS) + " ký tự")
    if out == default_prompt:
        return out, PROMPT_SOURCE_DEFAULT
    return out, PROMPT_SOURCE_CUSTOM


class StepLLMTools:
    """Bộ công cụ LLM đo lường dành cho `run_agent_step` (1 đối tượng cho mỗi bước)."""

    def __init__(
        self,
        oracles: Any,
        *,
        case_id: str,
        run_index: int,
        room_id: str,
        step_index: int,
        step_id: str,
        compose_fn: Optional[Callable[..., str]] = None,
        screenshot_fn: Optional[Callable[[], Optional[list[tuple[bytes, str]]]]] = None,
        max_calls: int = MAX_HARNESS_CALLS_PER_STEP,
    ) -> None:
        self._oracles = oracles
        self._case_id = case_id
        self._run_index = int(run_index)
        self._room_id = room_id
        self._step_index = int(step_index)
        self.step_id = step_id
        self._compose_fn = compose_fn
        self._screenshot_fn = screenshot_fn
        self.max_calls = int(max_calls)
        self.calls_made = 0
        self.call_ids: list[str] = []
        self.last_model = ""
        self.last_raw_text = ""
        self.infra_exc: Optional[BaseException] = None

    def _guard(self) -> None:
        if not getattr(self._oracles, "live", False):
            raise RuntimeError("llm_tools chỉ dùng được khi chạy model thật (lượt kịch bản $0 không gọi LLM)")
        if float(getattr(self._oracles, "budget_remaining_usd", 1.0)) <= 0.0:
            raise BudgetExceededError("Đã hết trần chi phí của lượt chạy ($0,35) — run_agent_step không gọi thêm được")
        if self.calls_made >= self.max_calls:
            raise StepCallCapError(
                "run_agent_step gọi LLM quá " + str(self.max_calls) + " lần trong bước " + self.step_id
                + " (trần cứng 3 lần/bước). Gộp bớt lời gọi hoặc bắt StepCallCapError rồi trả hành động."
            )
        self.calls_made += 1

    def _clean(self, res: Mapping[str, Any]) -> dict[str, Any]:
        out = {k: res[k] for k in _RESULT_KEYS if k in res}
        cid = str(res.get("call_id") or "")
        if cid:
            self.call_ids.append(cid)
        mdl = str(res.get("model") or "").strip()
        if mdl:
            self.last_model = mdl
        txt = res.get("raw_text") or res.get("text")
        if txt:
            self.last_raw_text = str(txt)
        return out

    def call_chat(
        self,
        system_prompt: str,
        user_text: str,
        *,
        model: str = "",
        reasoning_effort: str = "default",
        max_output_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        send_image: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(system_prompt, str) or not isinstance(user_text, str):
            raise TypeError("call_chat cần system_prompt và user_text là str")
        self._guard()
        model_str = str(model or "").strip()
        default_applied = not bool(model_str)
        if model_str:
            sel: Optional[ModelSelection] = ModelSelection(
                model=model_str,
                reasoning_effort=str(reasoning_effort or "default"),
                max_output_tokens=max_output_tokens,
                temperature=temperature,
                default_model_applied=False,
            )
        elif reasoning_effort not in ("", "default") or max_output_tokens is not None or temperature is not None:
            client = getattr(self._oracles, "client", None)
            cat = getattr(client, "catalog", None) if client is not None else None
            sel = ModelSelection(
                model=cheapest_chat_model(cat),
                reasoning_effort=str(reasoning_effort or "default"),
                max_output_tokens=max_output_tokens,
                temperature=temperature,
                default_model_applied=default_applied,
            )
        else:
            sel = None
        images = self._screenshot_fn() if (send_image and self._screenshot_fn is not None) else None
        try:
            res = self._oracles.plan_step(
                selection=sel, system_prompt=system_prompt, user_text=user_text, images=images,
                case_id=self._case_id, run_index=self._run_index, room_id=self._room_id,
                step_index=self._step_index, step_id=self.step_id,
            )
        except Exception as exc:  # noqa: BLE001
            self.infra_exc = exc
            raise
        return self._clean(res)

    def call_decision(
        self,
        prompt_text: str,
        choices: dict[str, str],
        *,
        instructions: str = "Chọn đúng một nhãn phù hợp nhất với tiêu chí.",
        images: Optional[list[bytes]] = None,
    ) -> dict[str, Any]:
        if not isinstance(prompt_text, str) or not isinstance(choices, Mapping) or not choices:
            raise TypeError("call_decision cần prompt_text (str) và choices (dict nhãn -> mô tả, không rỗng)")
        self._guard()
        try:
            res = self._oracles.decision_choice(
                prompt_text=prompt_text, choices=dict(choices), instructions=instructions, images=images,
                case_id=self._case_id, run_index=self._run_index, room_id=self._room_id,
                step_index=self._step_index, step_id=self.step_id,
            )
        except Exception as exc:  # noqa: BLE001
            self.infra_exc = exc
            raise
        return self._clean(res)

    def compose_system_prompt(self, context_id: Optional[str] = None) -> str:
        if self._compose_fn is None:
            raise RuntimeError("compose_system_prompt chưa được cấu hình")
        return str(self._compose_fn(context_id=context_id))

    def as_dict(self) -> dict[str, Callable[..., Any]]:
        return {
            "call_chat": self.call_chat,
            "call_decision": self.call_decision,
            "compose_system_prompt": self.compose_system_prompt,
        }


def run_agent_step_hook(
    adapters: Any,
    snapshot: Any,
    route: Any,
    ctx: Any,
    tools: StepLLMTools,
    log: Optional[Callable[[str], None]] = None,
) -> tuple[Optional[dict[str, Any]], str]:
    """Áp dụng `run_agent_step`. Trả `(hành_động | None, ghi_chú)`. None = fallback gọi 1 lượt `oracles.plan_step`.

    Lỗi do code học viên (ném lỗi, trả sai kiểu, type lạ) KHÔNG làm sập lượt chạy: có cảnh báo rõ ràng rồi fallback.
    Lỗi hạ tầng (nhà cung cấp LLM, hết trần chi phí lượt) vẫn được ném lên như bình thường.
    """
    fn = get_harness_hook(adapters, "run_agent_step")
    if fn is None:
        return None, "absent"

    def _warn(tag: str, why: str) -> tuple[None, str]:
        if log is not None:
            log("   ⚠ run_agent_step: " + why + " -> fallback gọi 1 lượt model chuẩn")
        return None, tag

    try:
        res = fn(snapshot, route, ctx, tools.as_dict())
    except StepCallCapError as exc:
        return _warn("fallback_step_cap", "vượt trần 3 lần gọi/bước (" + str(exc)[:120] + ")")
    except BudgetExceededError:
        raise
    except Exception as exc:  # noqa: BLE001
        if tools.infra_exc is not None and exc is tools.infra_exc:
            raise
        return _warn("fallback_error", "ném lỗi " + type(exc).__name__ + ": " + str(exc)[:160])
    if res is None:
        return None, "none"
    if not isinstance(res, Mapping):
        return _warn("fallback_bad_type", "trả " + type(res).__name__ + " (cần dict hành động hoặc None)")
    act = {k: v for k, v in dict(res).items() if isinstance(k, str) and not k.startswith("_")}
    if act.get("type") not in PLAN_ACTION_TYPES:
        return _warn("fallback_bad_action", "type không hợp lệ " + repr(act.get("type")) + " (cho phép: " + ", ".join(sorted(PLAN_ACTION_TYPES)) + ")")
    for k in _STR_ACTION_KEYS:
        if k in act and not isinstance(act[k], str):
            act[k] = "" if act[k] is None else str(act[k])
    act.setdefault("reason", "run_agent_step của harness")
    return act, "custom"
