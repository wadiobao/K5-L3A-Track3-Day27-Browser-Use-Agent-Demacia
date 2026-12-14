"""Bộ chuyển theo model (Model Adapter Layer) & ghi sổ chi phí chuẩn cho Lab 27 (`harness/runtime` — học viên KHÔNG sửa).

Phân vai nghiêm ngặt:
  - `harness/runtime/models_catalog.py`: CHỈ đọc `harness/runtime/config/models_allowed.json` (6 model, khả năng, bảng giá duy nhất).
  - `harness/runtime/llm_provider.py` (file này): Nhận `NeutralLLMRequest`, dịch tham số theo bảng khả năng,
    gửi request HTTP (hỗ trợ `blue_llm`, `openai_compat`, `anthropic_native`, `google_genai`),
    chuẩn hóa kết quả về `NormalizedLLMResponse`, đánh dấu `"bị cụt"` và ghi `ledger.jsonl`.
  - TUYỆT ĐỐI không chứa con số đơn giá nào (mọi tính tiền đi qua `models_catalog`), không ghi cứng
    `max_tokens` (350..512) hay `temperature=0`, và KHÔNG BAO GIỜ tự đổi sang model khác.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from harness.runtime.models_catalog import (
    InvalidModelRoleError,
    UnlistedModelError,
    cheapest_chat_model,
    compute_standardized_cost,
    get_model,
    load_catalog,
    normalize_reasoning_effort,
)
from harness.runtime.types import ModelSelection, NeutralLLMRequest, NormalizedLLMResponse

PKG_DIR = Path(__file__).resolve().parents[2]
BUDGET_PATH = Path(__file__).resolve().parent / "config" / "budget.json"
DOTENV_PATH = PKG_DIR / ".env"

TRUNCATED_LABEL = "bị cụt (chạm trần max_output_tokens)"
UNLISTED_LOCAL_BANNER = "KHÔNG HỢP LỆ KHI NỘP BÀI — MÁY CHẤM SẼ TỪ CHỐI"
VALID_PROVIDER_MODES = ("blue_llm", "openai_compat", "anthropic_native", "google_genai")
DEFAULT_BLUE_LLM_BASE_URL = "https://blue-llm.up.railway.app/v1"
DEFAULT_GEMINI_DIRECT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# 3 nguồn khóa AI chính thức của Lab 27 (thứ tự dự phòng mặc định trên máy chấm: cổng blue-llm → Gemini trực tiếp → OpenRouter)
PROVIDER_NAMES = ("blue_llm", "gemini_direct", "openrouter")

_DOTENV_LOADED = False


RUN_STATUS_MEASURED = "MEASURED"
RUN_STATUS_UNMEASURED = "UNMEASURED"
RUN_STATUS_FAILED = "FAILED"

FAULT_GRADER = "grader"
FAULT_SUBMISSION = "submission"

MAX_RETRY_ATTEMPTS = 3
MAX_IDENTICAL_ERROR_REPEATS = 2


class BudgetExceededError(RuntimeError):
    """Vượt cầu chì ngân sách hoặc tần suất gọi API trong `harness/runtime/config/budget.json`."""


class LLMCallError(RuntimeError):
    """Lỗi gọi model có gắn phân loại chuẩn `error_category`, `fault_owner`, `fault_code`, `run_status`."""

    def __init__(
        self,
        message: str,
        *,
        error_category: str,
        status_code: int | None = None,
        fault_owner: str = FAULT_GRADER,
        fault_code: str = "grader_infra_error",
        run_status: str = RUN_STATUS_UNMEASURED,
        upstream_error_message: str = "",
        error_signature: str = "",
    ) -> None:
        super().__init__(message)
        self.error_category = error_category
        self.status_code = status_code
        self.fault_owner = fault_owner
        self.fault_code = fault_code
        self.run_status = run_status
        self.upstream_error_message = upstream_error_message or message
        self.error_signature = error_signature or f"{status_code or ''}:{fault_code}:{self.upstream_error_message.strip().lower()[:180]}"


class LLMInfraError(LLMCallError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        upstream_error_message: str = "",
        error_signature: str = "",
    ) -> None:
        super().__init__(
            message,
            error_category="infra_error",
            status_code=status_code,
            fault_owner=FAULT_GRADER,
            fault_code="grader_infra_error",
            run_status=RUN_STATUS_UNMEASURED,
            upstream_error_message=upstream_error_message or message,
            error_signature=error_signature,
        )


class LLMRequestSchemaError(LLMCallError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_category: str = "request_schema_error",
        fault_owner: str = FAULT_GRADER,
        fault_code: str = "grader_param_error",
        run_status: str = RUN_STATUS_UNMEASURED,
        upstream_error_message: str = "",
        error_signature: str = "",
    ) -> None:
        super().__init__(
            message,
            error_category=error_category,
            status_code=status_code,
            fault_owner=fault_owner,
            fault_code=fault_code,
            run_status=run_status,
            upstream_error_message=upstream_error_message or message,
            error_signature=error_signature,
        )


class LLMGraderParamError(LLMRequestSchemaError):
    """HTTP 400 do bộ chuyển hạ tầng gửi tham số không tương thích → lỗi Máy chấm (`grader_param_error`, `UNMEASURED`)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = 400,
        upstream_error_message: str = "",
        error_signature: str = "",
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_category="request_schema_error",
            fault_owner=FAULT_GRADER,
            fault_code="grader_param_error",
            run_status=RUN_STATUS_UNMEASURED,
            upstream_error_message=upstream_error_message or message,
            error_signature=error_signature,
        )


class LLMSubmissionRequestError(LLMRequestSchemaError):
    """HTTP 400 do nội dung từ bài nộp (vượt context window, prompt quá dài, max_output_tokens sai ngưỡng) → lỗi Bài nộp."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = 400,
        upstream_error_message: str = "",
        error_signature: str = "",
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_category="submission_invalid_request",
            fault_owner=FAULT_SUBMISSION,
            fault_code="submission_invalid_request",
            run_status=RUN_STATUS_FAILED,
            upstream_error_message=upstream_error_message or message,
            error_signature=error_signature,
        )


class LLMContentError(LLMCallError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        upstream_error_message: str = "",
        error_signature: str = "",
    ) -> None:
        super().__init__(
            message,
            error_category="content_error",
            status_code=status_code,
            fault_owner=FAULT_SUBMISSION,
            fault_code="submission_invalid_request",
            run_status=RUN_STATUS_FAILED,
            upstream_error_message=upstream_error_message or message,
            error_signature=error_signature,
        )


_SUBMISSION_400_PATTERNS = (
    "context_length_exceeded",
    "maximum context length",
    "context window",
    "prompt is too long",
    "prompt too long",
    "input is too long",
    "too many tokens",
    "exceeds the maximum number of tokens",
    "token limit",
    "request too large",
    "payload too large",
    "string_above_max_length",
    "max_output_tokens",
    "max_tokens must be",
    "max_tokens is too large",
    "max_tokens exceeds",
    "max_tokens: must be",
    "content_policy_violation",
    "content policy",
    "content filter",
    "safety filter",
    "invalid_image",
    "image_parse_error",
    "invalid base64",
    "messages must not be empty",
    "prompt blocked",
)

_GRADER_PARAM_400_PATTERNS = (
    "unknown parameter",
    "unsupported parameter",
    "unrecognized request argument",
    "extra_forbidden",
    "additional properties are not allowed",
    "bad param",
    "invalid_parameter",
    "unsupported_value",
    "temperature is not supported",
    "does not support temperature",
    "reasoning_effort",
    "response_format",
    "thinking is not supported",
    "unsupported field",
    "unexpected keyword",
    "not supported by this model",
)


def extract_upstream_error_message(upstream_data: Any, *, secret: str = "") -> str:
    """Trích thông điệp lỗi gốc (`upstream_error_message`) từ JSON phản hồi của mọi nhà cung cấp."""
    if upstream_data is None:
        return ""
    if isinstance(upstream_data, str):
        return _redact_secret(upstream_data.strip(), secret)
    if isinstance(upstream_data, dict):
        err = upstream_data.get("error")
        if isinstance(err, dict):
            parts = [
                str(err.get("code") or "").strip(),
                str(err.get("type") or "").strip(),
                str(err.get("param") or "").strip(),
                str(err.get("message") or "").strip(),
            ]
            joined = " | ".join(p for p in parts if p)
            if joined:
                return _redact_secret(joined, secret)
        elif isinstance(err, str) and err.strip():
            return _redact_secret(err.strip(), secret)
        for key in ("message", "detail", "error_description"):
            v = upstream_data.get(key)
            if isinstance(v, str) and v.strip():
                return _redact_secret(v.strip(), secret)
        return _redact_secret(json.dumps(upstream_data, ensure_ascii=False), secret)[:400]
    return _redact_secret(str(upstream_data), secret)[:400]


def classify_http_error(status_code: int, upstream_data: Any, *, secret: str = "") -> dict[str, Any]:
    """Phân loại lỗi HTTP theo bảng phân loại lỗi chính thức (tách rõ 2 loại HTTP 400 dựa trên thông điệp lỗi gốc nhà cung cấp)."""
    msg = extract_upstream_error_message(upstream_data, secret=secret)
    low = msg.lower()
    norm_sig_msg = re.sub(r"\s+", " ", low).strip()[:180]

    if status_code in (429, 500, 502, 503, 504):
        return {
            "status_code": status_code,
            "fault_owner": FAULT_GRADER,
            "fault_code": "grader_infra_error",
            "run_status": RUN_STATUS_UNMEASURED,
            "retryable": True,
            "upstream_error_message": msg,
            "error_signature": f"http_{status_code}:{norm_sig_msg}",
        }

    if status_code in (400, 422):
        # Kiểm lỗi tham số hạ tầng trước nếu có từ khóa tham số adapter rõ ràng (trừ khi là max_output_tokens/prompt của bài nộp)
        is_sub_400 = any(pat in low for pat in _SUBMISSION_400_PATTERNS)
        is_grader_param = any(pat in low for pat in _GRADER_PARAM_400_PATTERNS)
        if is_sub_400 and not is_grader_param:
            return {
                "status_code": status_code,
                "fault_owner": FAULT_SUBMISSION,
                "fault_code": "submission_invalid_request",
                "run_status": RUN_STATUS_FAILED,
                "retryable": False,
                "upstream_error_message": msg,
                "error_signature": f"http_{status_code}:submission:{norm_sig_msg}",
            }
        # Mặc định cho HTTP 400 do bộ chuyển tham số không tương thích -> lỗi Máy chấm (`UNMEASURED`, báo blue)
        return {
            "status_code": status_code,
            "fault_owner": FAULT_GRADER,
            "fault_code": "grader_param_error",
            "run_status": RUN_STATUS_UNMEASURED,
            "retryable": False,
            "upstream_error_message": msg,
            "error_signature": f"http_{status_code}:grader_param:{norm_sig_msg}",
        }

    # 401/403 hoặc mã lỗi hạ tầng khác -> lỗi Máy chấm (`UNMEASURED`)
    return {
        "status_code": status_code,
        "fault_owner": FAULT_GRADER,
        "fault_code": "grader_infra_error",
        "run_status": RUN_STATUS_UNMEASURED,
        "retryable": False,
        "upstream_error_message": msg,
        "error_signature": f"http_{status_code}:{norm_sig_msg}",
    }


def classify_run_exception(exc: BaseException) -> dict[str, Any]:
    """Phân loại ngoại lệ của một lượt chấm về `grader` (`UNMEASURED`) hay `submission` (`FAILED`) theo bảng phân loại lỗi chính thức."""
    if isinstance(exc, LLMCallError):
        return {
            "fault_owner": exc.fault_owner,
            "fault_code": exc.fault_code,
            "run_status": exc.run_status,
            "retryable": exc.fault_code == "grader_infra_error",
            "upstream_error_message": exc.upstream_error_message,
            "error_signature": exc.error_signature,
        }
    if isinstance(exc, BudgetExceededError):
        msg = str(exc)
        return {
            "fault_owner": FAULT_SUBMISSION,
            "fault_code": "submission_budget_or_calls",
            "run_status": RUN_STATUS_FAILED,
            "retryable": False,
            "upstream_error_message": msg,
            "error_signature": f"budget:{re.sub(r'\\s+', ' ', msg.lower()).strip()[:160]}",
        }
    if isinstance(exc, (UnlistedModelError, InvalidModelRoleError)):
        msg = str(exc)
        return {
            "fault_owner": FAULT_SUBMISSION,
            "fault_code": "submission_invalid_request",
            "run_status": RUN_STATUS_FAILED,
            "retryable": False,
            "upstream_error_message": msg,
            "error_signature": f"model_rule:{type(exc).__name__}:{msg.lower()[:140]}",
        }
    if isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError, OSError)):
        msg = str(exc)
        return {
            "fault_owner": FAULT_GRADER,
            "fault_code": "grader_infra_error",
            "run_status": RUN_STATUS_UNMEASURED,
            "retryable": True,
            "upstream_error_message": msg,
            "error_signature": f"net:{type(exc).__name__}:{re.sub(r'\\s+', ' ', msg.lower()).strip()[:140]}",
        }
    msg = str(exc)
    return {
        "fault_owner": FAULT_SUBMISSION,
        "fault_code": "submission_code_error",
        "run_status": RUN_STATUS_FAILED,
        "retryable": True,
        "upstream_error_message": msg,
        "error_signature": f"code:{type(exc).__name__}:{re.sub(r'\\s+', ' ', msg.lower()).strip()[:140]}",
    }


def execute_with_retry_limit(
    fn: Callable[[int], Any],
    *,
    max_attempts: int = MAX_RETRY_ATTEMPTS,
    max_identical_repeats: int = MAX_IDENTICAL_ERROR_REPEATS,
) -> dict[str, Any]:
    """Chạy một tác vụ/lượt chạy bù với giới hạn cứng tối đa `3` lần và dừng ngay khi lỗi lặp y hệt `2` lần liên tiếp.

    Trạng thái `"UNMEASURED"` tuyệt đối KHÔNG bao giờ tự chuyển thành `0` điểm (`score=None`).
    """
    eff_max = max(1, min(MAX_RETRY_ATTEMPTS, int(max_attempts)))
    eff_ident = max(2, int(max_identical_repeats))
    errors: list[dict[str, Any]] = []
    last_sig = ""
    consecutive_same = 0
    stopped_identical = False

    for attempt in range(1, eff_max + 1):
        try:
            val = fn(attempt)
            return {
                "ok": True,
                "status": RUN_STATUS_MEASURED,
                "attempts": attempt,
                "value": val,
                "errors": errors,
                "stopped_identical_repeat": False,
            }
        except Exception as e:  # noqa: BLE001
            info = classify_run_exception(e)
            errors.append({"attempt": attempt, **info})
            sig = str(info["error_signature"])
            if sig == last_sig:
                consecutive_same += 1
            else:
                last_sig = sig
                consecutive_same = 1

            if consecutive_same >= eff_ident:
                stopped_identical = True
                break
            if not info.get("retryable", False):
                break

    last_info = errors[-1] if errors else {
        "fault_owner": FAULT_GRADER,
        "fault_code": "grader_infra_error",
        "run_status": RUN_STATUS_UNMEASURED,
        "upstream_error_message": "unknown error",
    }
    final_status = (
        RUN_STATUS_UNMEASURED
        if last_info["fault_owner"] == FAULT_GRADER
        else RUN_STATUS_FAILED
    )
    return {
        "ok": False,
        "status": final_status,
        "score": None if final_status == RUN_STATUS_UNMEASURED else 0.0,
        "fault_owner": last_info["fault_owner"],
        "fault_code": last_info["fault_code"],
        "unmeasured_reason": last_info["fault_code"] if final_status == RUN_STATUS_UNMEASURED else None,
        "attempts": len(errors),
        "stopped_identical_repeat": stopped_identical,
        "errors": errors,
    }


def load_dotenv_once(dotenv_path: Optional[Path] = None) -> None:
    """Nạp `.env` nhẹ bằng stdlib (dòng sau trong `.env` ghi đè dòng trước; biến môi trường thật vẫn ưu tiên)."""
    global _DOTENV_LOADED
    p = dotenv_path or DOTENV_PATH
    if _DOTENV_LOADED and dotenv_path is None:
        return
    _DOTENV_LOADED = True
    if not p.exists():
        return
    parsed_env: dict[str, str] = {}
    for raw_line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip()
        if not k:
            continue
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].strip()
        parsed_env[k] = v
    for k, v in parsed_env.items():
        if k not in os.environ:
            os.environ[k] = v


def load_budget(
    budget_path: Optional[Path] = None,
    *,
    benchmark_per_run_fuse_usd: Optional[float] = None,
) -> dict[str, Any]:
    """Đọc `harness/runtime/config/budget.json` (chấp nhận cả khóa mới `max_cost_usd_per_run` lẫn khóa cũ `per_run_budget_usd`)."""
    defaults: dict[str, Any] = {
        "max_cost_usd_per_run": 0.35,
        "per_run_budget_usd": 0.35,
        "max_calls_per_run": 140,
        "max_calls_per_step": 3,
        "max_rpm": 100,
        "skill_max_chars": 8000,
        "cost_zero_mult": 3.0,
        "t0_usd": {},
    }
    p = budget_path or BUDGET_PATH
    if p.exists():
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                defaults.update(loaded)
                cap = loaded.get("max_cost_usd_per_run", loaded.get("per_run_budget_usd", defaults["max_cost_usd_per_run"]))
                defaults["max_cost_usd_per_run"] = float(cap)
                defaults["per_run_budget_usd"] = float(cap)
        except Exception:  # noqa: BLE001
            pass
    if benchmark_per_run_fuse_usd is not None:
        fuse = float(benchmark_per_run_fuse_usd)
        if fuse <= 0:
            raise ValueError(f"benchmark_per_run_fuse_usd phải > 0, nhận {fuse}")
        defaults["max_cost_usd_per_run"] = fuse
        defaults["per_run_budget_usd"] = fuse
    return defaults


def _read_key_file(path_str: str) -> str:
    if not path_str:
        return ""
    kf = Path(os.path.expanduser(path_str.strip()))
    if kf.name.endswith("-decision.txt"):
        raise RuntimeError("Không dùng file key nhánh nghiên cứu (-decision.txt) cho Lab 27.")
    try:
        if kf.exists() and kf.is_file():
            return kf.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return ""


_EXACT_PLACEHOLDER_KEYS: frozenset[str] = frozenset({
    "sk-",
    "sk-...",
    "none",
    "null",
    "empty",
    "placeholder",
    "replace_me",
    "replace-me",
    "changeme",
    "change_me",
    "change-me",
    "your_api_key",
    "your-api-key",
    "your_api_key_here",
    "your-api-key-here",
    "your_key",
    "your-key",
    "your_key_here",
    "your-key-here",
    "your_gemini_api_key",
    "your_openrouter_api_key",
    "api_key",
    "api-key",
})

# Mẫu toàn chuỗi rõ ràng (không khớp chuỗi con ngẫu nhiên trong khóa thật dạng base64url/hex)
_PLACEHOLDER_FULL_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Toàn ký tự 'x' (vd "xxxx") hoặc tiền tố sk-/aiza + toàn 'x' (kèm hậu tố mẫu như -dummy/-placeholder)
    re.compile(r"^(?:(?:sk-(?:proj-|ant-|or-(?:v1-)?)?|aiza)?x{3,})(?:[-_](?:x+|dummy|example|placeholder|test|key))*$"),
    # Chuỗi bắt đầu bằng your_ / your- / "your " (vd "your_api_key_here", "your key")
    re.compile(r"^your[_\-\s].*$"),
    # Chuỗi hướng dẫn tiếng Việt bắt đầu bằng "điền" / "nhập" / "dán"
    re.compile(r"^(?:điền|dien|nhập|nhap|dán|dan)(?:[\s_\-].*)?$"),
    # Khung mẫu dạng <...> hoặc {{...}} (kể cả có tiền tố như sk-<...>)
    re.compile(r"^(?:[a-z0-9_\-]+)?<[^>]+>$"),
    re.compile(r"^(?:[a-z0-9_\-]+)?\{\{[^}]+\}\}$"),
    # Chuỗi kết thúc bằng dấu ba chấm hoặc chỉ là dấu ba chấm (vd "...", "sk-...", "AIza...", "sk-or-v1-...")
    re.compile(r"^(?:[a-z0-9_\-]*)?\.{3,}$"),
    # Cụm placeholder/replace_me/change_me đứng ở đầu toàn chuỗi
    re.compile(r"^(?:placeholder|replace[-_]?me|change[-_]?me)(?:[-_\s][a-z0-9_\-\s]*)?$"),
)

_NON_BLUE_KEY_PREFIXES: tuple[str, ...] = ("AIza", "sk-or-")


def _is_non_blue_provider_key(val: str | None) -> bool:
    """Trả True nếu giá trị là khóa Gemini (`AIza...`) hoặc OpenRouter (`sk-or-...`) không thuộc cổng blue-llm."""
    s = (val or "").strip()
    return s.startswith(_NON_BLUE_KEY_PREFIXES)


def _is_placeholder_key(val: str | None) -> bool:
    """Trả True CHỈ KHI giá trị khóa API trống hoặc khớp toàn chuỗi/mẫu placeholder rõ ràng.

    Không khớp chuỗi con trong khóa thật (ví dụ khóa Google/OpenAI chứa ngẫu nhiên 'XxX' hay 'yOuR').
    """
    s = (val or "").strip().strip('"').strip("'").strip()
    if not s:
        return True
    low = s.lower()
    if low in _EXACT_PLACEHOLDER_KEYS:
        return True
    return any(pat.fullmatch(low) for pat in _PLACEHOLDER_FULL_PATTERNS)


def _url_host(url: str | None) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlparse(raw if "://" in raw else f"https://{raw}")
        return (parsed.hostname or "").lower()
    except ValueError:
        return ""


def _is_blue_llm_url(url: str | None) -> bool:
    host = _url_host(url)
    if not host:
        return False
    if "blue-llm" in host or "bluellm" in host:
        return True
    blue_hosts = {_url_host(DEFAULT_BLUE_LLM_BASE_URL)}
    env_blue = os.environ.get("BLUE_LLM_BASE_URL", "").strip()
    if env_blue:
        blue_hosts.add(_url_host(env_blue))
    return host in blue_hosts


def _is_host_allowed_for_provider(url: str | None, provider_name: str) -> bool:
    host = _url_host(url)
    if not host or _is_blue_llm_url(url):
        return False
    if provider_name == "gemini_direct":
        return host == "googleapis.com" or host.endswith(".googleapis.com")
    if provider_name == "openrouter":
        return host == "openrouter.ai" or host.endswith(".openrouter.ai")
    return True


def _redact_secret(text: str, secret: str) -> str:
    if not text:
        return text
    if secret and len(secret) >= 6:
        return re.sub(re.escape(secret), "***", text, flags=re.IGNORECASE)
    return text


def normalize_provider_mode(raw: str | None) -> str:
    val = (raw or "").strip().lower().replace("-", "_")
    mapping = {
        "": "blue_llm",
        "blue": "blue_llm",
        "bluellm": "blue_llm",
        "blue_llm": "blue_llm",
        "litellm": "blue_llm",
        "openai": "openai_compat",
        "openai_compat": "openai_compat",
        "openrouter": "openai_compat",
        "open_router": "openai_compat",
        "deepseek": "openai_compat",
        "ollama": "openai_compat",
        "custom": "openai_compat",
        "anthropic": "anthropic_native",
        "anthropic_native": "anthropic_native",
        "claude": "anthropic_native",
        "gemini": "google_genai",
        "gemini_direct": "google_genai",
        "google": "google_genai",
        "google_genai": "google_genai",
    }
    if val not in mapping:
        raise ValueError(
            f"LLM_PROVIDER_MODE không hợp lệ: {raw!r}. Hỗ trợ: blue_llm, gemini, openrouter, openai_compat"
        )
    return mapping[val]


def _first_valid_env(*names: str, disallow_non_blue_keys: bool = False) -> tuple[str, str]:
    for n in names:
        v = os.environ.get(n, "").strip()
        if _is_placeholder_key(v):
            continue
        if disallow_non_blue_keys and _is_non_blue_provider_key(v):
            continue
        return v, n
    return "", ""


def _first_valid_key_file(*file_envs: str, disallow_non_blue_keys: bool = False) -> tuple[str, str]:
    for fe in file_envs:
        path = os.environ.get(fe, "").strip()
        if not path:
            continue
        got = _read_key_file(path)
        if _is_placeholder_key(got):
            continue
        if disallow_non_blue_keys and _is_non_blue_provider_key(got):
            continue
        return got, fe
    return "", ""


def resolve_api_key_with_source(
    mode: str = "blue_llm",
    explicit_key: Optional[str] = None,
    *,
    provider_name: str = "",
    disallow_non_blue_keys: bool = False,
) -> tuple[str, str]:
    """Đọc API key và tên biến môi trường đã dùng (không bao giờ in giá trị key).

    Ưu tiên khóa riêng của nguồn (`GEMINI_API_KEY`, `OPENROUTER_API_KEY`) trước `LLM_API_KEY`;
    `LLM_API_KEY` chỉ dùng làm dự phòng nếu khóa riêng trống/placeholder.
    """
    load_dotenv_once()
    if explicit_key and explicit_key.strip():
        return explicit_key.strip(), "api_key"

    if mode == "google_genai" or provider_name == "gemini_direct":
        val, src = _first_valid_env("GEMINI_API_KEY", "GOOGLE_API_KEY")
        if val:
            return val, src
        val, src = _first_valid_key_file("GEMINI_KEY_FILE")
        if val:
            return val, src
        val, src = _first_valid_env("LLM_API_KEY")
        if val:
            return val, src
        return _first_valid_key_file("LLM_KEY_FILE")

    if provider_name == "openrouter":
        val, src = _first_valid_env("OPENROUTER_API_KEY")
        if val:
            return val, src
        val, src = _first_valid_key_file("OPENROUTER_KEY_FILE")
        if val:
            return val, src
        val, src = _first_valid_env("LLM_API_KEY")
        if val:
            return val, src
        return _first_valid_key_file("LLM_KEY_FILE")

    if mode == "openai_compat":
        # Máy chủ OpenAI-compatible tự dựng: ưu tiên LLM_API_KEY trước và KHÔNG tự bốc OPENROUTER_API_KEY gửi tới host lạ
        val, src = _first_valid_env("LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "OLLAMA_API_KEY")
        if val:
            return val, src
        return _first_valid_key_file("LLM_KEY_FILE")

    if mode == "anthropic_native":
        val, src = _first_valid_env("ANTHROPIC_API_KEY", "LLM_API_KEY")
        if val:
            return val, src
        return _first_valid_key_file("LLM_KEY_FILE")

    # Mặc định: blue_llm — ưu tiên khóa cổng lớp; nếu chỉ có khóa AIza/sk-or- dán nhầm thì giữ lại (khi disallow_non_blue_keys=False)
    # để --doctor cảnh báo đỏ và chốt runtime chặn rõ ràng.
    val, src = _first_valid_env("LLM_API_KEY", "BLUE_LLM_API_KEY", disallow_non_blue_keys=True)
    if val:
        return val, src
    val, src = _first_valid_key_file("BLUE_LLM_KEY_FILE", "LLM_KEY_FILE", disallow_non_blue_keys=True)
    if val:
        return val, src
    if disallow_non_blue_keys:
        return "", ""
    val, src = _first_valid_env("LLM_API_KEY", "BLUE_LLM_API_KEY", disallow_non_blue_keys=False)
    if val:
        return val, src
    return _first_valid_key_file("BLUE_LLM_KEY_FILE", "LLM_KEY_FILE", disallow_non_blue_keys=False)


def resolve_api_key(mode: str = "blue_llm", explicit_key: Optional[str] = None) -> str:
    """Đọc API key trong bộ nhớ (không bao giờ in giá trị key ra màn hình/log)."""
    val, _ = resolve_api_key_with_source(mode, explicit_key)
    return val


def _parse_local_aliases(mode: str, is_grader: bool, explicit_aliases: Optional[dict[str, str]] = None) -> dict[str, str]:
    raw_env = os.environ.get("LOCAL_MODEL_ALIAS_JSON", "").strip()
    if explicit_aliases is not None:
        raw_map = dict(explicit_aliases)
    elif raw_env:
        try:
            parsed = json.loads(raw_env)
            raw_map = {str(k): str(v) for k, v in parsed.items()} if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            print("⚠ CẢNH BÁO: LOCAL_MODEL_ALIAS_JSON không phải JSON object hợp lệ — bỏ qua.", flush=True)
            raw_map = {}
    else:
        raw_map = {}

    if not raw_map:
        return {}
    if is_grader or mode == "blue_llm":
        why = "máy chấm (LAB27_GRADER=1)" if is_grader else "chế độ blue_llm"
        print(f"⚠ CẢNH BÁO: LOCAL_MODEL_ALIAS_JSON bị bỏ qua 100% khi chạy trên {why}.", flush=True)
        return {}
    return raw_map


def infer_provider_name(mode: str, base_url: str) -> str:
    """Tên nguồn khóa AI thân thiện: blue_llm | gemini_direct | openrouter | openai_compat | anthropic_native."""
    if mode == "blue_llm":
        return "blue_llm"
    if mode == "google_genai":
        return "gemini_direct"
    if mode == "openai_compat" and "openrouter.ai" in (base_url or ""):
        return "openrouter"
    return mode


def normalize_fallback_name(raw: str) -> str:
    val = (raw or "").strip().lower().replace("-", "_")
    mapping = {
        "blue": "blue_llm", "blue_llm": "blue_llm", "gateway": "blue_llm",
        "gemini": "gemini_direct", "gemini_direct": "gemini_direct", "google": "gemini_direct", "google_genai": "gemini_direct",
        "openrouter": "openrouter", "open_router": "openrouter",
    }
    if val not in mapping:
        raise ValueError(f"Nguồn dự phòng không hợp lệ: {raw!r}. Hỗ trợ: {', '.join(PROVIDER_NAMES)}")
    return mapping[val]


def _first_env(*names: str) -> str:
    for n in names:
        v = os.environ.get(n, "").strip()
        if v:
            return v
    return ""


def resolve_provider_key_with_source(provider_name: str) -> tuple[str, str]:
    """Đọc API key và tên biến môi trường cho từng nguồn trong chuỗi dự phòng.

    Với `blue_llm`, đọc cả `BLUE_LLM_API_KEY` lẫn `LLM_API_KEY` (nhưng không lấy nhầm khóa Gemini/OpenRouter).
    """
    load_dotenv_once()
    if provider_name == "blue_llm":
        val, src = _first_valid_env("BLUE_LLM_API_KEY", "LLM_API_KEY", disallow_non_blue_keys=True)
        if val:
            return val, src
        return _first_valid_key_file("BLUE_LLM_KEY_FILE", "LLM_KEY_FILE", disallow_non_blue_keys=True)
    if provider_name == "gemini_direct":
        val, src = _first_valid_env("GEMINI_API_KEY", "GOOGLE_API_KEY")
        if val:
            return val, src
        return _first_valid_key_file("GEMINI_KEY_FILE")
    if provider_name == "openrouter":
        val, src = _first_valid_env("OPENROUTER_API_KEY")
        if val:
            return val, src
        return _first_valid_key_file("OPENROUTER_KEY_FILE")
    return "", ""


def resolve_provider_key(provider_name: str) -> str:
    """Key cho từng nguồn — đọc từ biến môi trường hoặc đường dẫn file key (bỏ qua giá trị mẫu)."""
    val, _ = resolve_provider_key_with_source(provider_name)
    return val


def build_single_provider(provider_name: str, *, is_grader: bool, api_key: Optional[str] = None) -> "ProviderConfig":
    name = normalize_fallback_name(provider_name)
    if name == "blue_llm":
        mode, url = "blue_llm", _first_env("BLUE_LLM_BASE_URL") or DEFAULT_BLUE_LLM_BASE_URL
    elif name == "gemini_direct":
        raw_gem = _first_env("GEMINI_BASE_URL")
        if raw_gem and _is_blue_llm_url(raw_gem):
            raw_gem = ""
        mode, url = "google_genai", raw_gem or DEFAULT_GEMINI_DIRECT_BASE_URL
    else:
        raw_or = _first_env("OPENROUTER_BASE_URL")
        if raw_or and _is_blue_llm_url(raw_or):
            raw_or = ""
        mode, url = "openai_compat", raw_or or DEFAULT_OPENROUTER_BASE_URL
    if api_key is not None:
        resolved_key, key_src = api_key, "api_key"
    else:
        resolved_key, key_src = resolve_provider_key_with_source(name)
    return ProviderConfig(
        mode=mode,
        base_url=url.strip().rstrip("/"),
        api_key=resolved_key,
        local_aliases={},
        allow_unlisted_local=False,
        is_grader=is_grader,
        provider_name=name,
        api_key_source=key_src,
    )


def build_fallback_chain(
    names: Optional[list[str]] | str | None = None,
    *,
    primary_name: str = "",
    is_grader: bool = False,
    require_key: bool = True,
) -> list["ProviderConfig"]:
    """Dựng danh sách dự phòng theo thứ tự từ `LLM_FALLBACK_PROVIDERS` (vd `gemini,openrouter`); bỏ nguồn thiếu key."""
    if names is None:
        names = os.environ.get("LLM_FALLBACK_PROVIDERS", "")
    if isinstance(names, str):
        names = [x for x in names.replace(";", ",").split(",") if x.strip()]
    out: list[ProviderConfig] = []
    seen = {primary_name} if primary_name else set()
    for raw in names:
        nm = normalize_fallback_name(raw)
        if nm in seen:
            continue
        seen.add(nm)
        cfg = build_single_provider(nm, is_grader=is_grader)
        if require_key and not cfg.api_key:
            print(f"⚠ Bỏ qua nguồn dự phòng '{nm}' vì chưa cấu hình key (biến môi trường hoặc *_KEY_FILE).", flush=True)
            continue
        out.append(cfg)
    return out


@dataclass
class ProviderConfig:
    mode: str
    base_url: str
    api_key: str
    local_aliases: dict[str, str]
    allow_unlisted_local: bool = False
    is_grader: bool = False
    provider_name: str = ""
    fallbacks: list["ProviderConfig"] = field(default_factory=list)
    api_key_source: str = ""
    auto_detected: bool = False

    def __post_init__(self) -> None:
        if not self.provider_name:
            self.provider_name = infer_provider_name(self.mode, self.base_url)

    @property
    def provider(self) -> str:
        return self.mode

    def chain(self) -> list["ProviderConfig"]:
        """Chuỗi nhà cung cấp theo thứ tự thử: chính → các dự phòng (không lặp lại)."""
        out: list[ProviderConfig] = [self]
        for fb in self.fallbacks:
            if all(fb.provider_name != x.provider_name for x in out):
                out.append(fb)
        return out

    @property
    def native_gemini_decisions(self) -> bool:
        return self.mode == "blue_llm"


def _provider_env_guidance(cfg: ProviderConfig) -> dict[str, str]:
    pname = cfg.provider_name or infer_provider_name(cfg.mode, cfg.base_url)
    if pname == "gemini_direct" or cfg.mode == "google_genai":
        primary_env = "GEMINI_API_KEY"
        return {
            "short_name": "gemini",
            "display_name": "gemini (Gemini trực tiếp)",
            "primary_env": primary_env,
            "used_env": cfg.api_key_source or primary_env,
            "fix_hint": "Mở .env, điền GEMINI_API_KEY=<khóa của bạn> và đặt LLM_PROVIDER_MODE=gemini.",
        }
    if pname == "openrouter":
        primary_env = "OPENROUTER_API_KEY"
        return {
            "short_name": "openrouter",
            "display_name": "openrouter (OpenRouter)",
            "primary_env": primary_env,
            "used_env": cfg.api_key_source or primary_env,
            "fix_hint": "Mở .env, điền OPENROUTER_API_KEY=<khóa của bạn> và đặt LLM_PROVIDER_MODE=openrouter.",
        }
    if cfg.mode == "blue_llm" or pname == "blue_llm":
        primary_env = "LLM_API_KEY"
        return {
            "short_name": "blue_llm",
            "display_name": "blue_llm (Cổng AI của lớp)",
            "primary_env": primary_env,
            "used_env": cfg.api_key_source or primary_env,
            "fix_hint": (
                "Mở .env, điền LLM_API_KEY=<khóa của bạn> và đặt LLM_PROVIDER_MODE=blue_llm "
                "(nhận khóa trên https://escape-game-submit.pages.dev)."
            ),
        }
    if cfg.mode == "anthropic_native":
        primary_env = "ANTHROPIC_API_KEY"
        return {
            "short_name": "anthropic_native",
            "display_name": "anthropic_native",
            "primary_env": primary_env,
            "used_env": cfg.api_key_source or primary_env,
            "fix_hint": "Mở .env, điền ANTHROPIC_API_KEY=<khóa của bạn> và đặt LLM_PROVIDER_MODE=anthropic_native.",
        }
    primary_env = "LLM_API_KEY"
    return {
        "short_name": "openai_compat",
        "display_name": "openai_compat",
        "primary_env": primary_env,
        "used_env": cfg.api_key_source or primary_env,
        "fix_hint": "Mở .env, điền LLM_API_KEY=<khóa của bạn>, LLM_BASE_URL=<địa chỉ API> và đặt LLM_PROVIDER_MODE=openai_compat.",
    }


def _format_missing_key_error(cfg: ProviderConfig) -> str:
    g = _provider_env_guidance(cfg)
    return (
        f"Thiếu khóa API cho nguồn '{g['display_name']}' (biến môi trường cần dùng: {g['primary_env']}). "
        f"{g['fix_hint']} "
        "Kiểm tra nhanh bằng lệnh: python -m harness.runtime.llm_provider --doctor"
    )


def _format_auth_http_error(cfg: ProviderConfig, status: int, model: str, upstream_msg: str) -> str:
    g = _provider_env_guidance(cfg)
    safe_upstream = _redact_secret(upstream_msg, cfg.api_key)
    detail = f" ({safe_upstream[:180]})" if safe_upstream else ""
    return (
        f"Xác thực thất bại (HTTP {status}) ở nguồn '{g['display_name']}' "
        f"(model={model}, biến môi trường đã dùng: {g['used_env']}){detail}. "
        f"{g['fix_hint']} "
        "Kiểm tra nhanh bằng lệnh: python -m harness.runtime.llm_provider --doctor"
    )


def _mask_api_key(key: str) -> str:
    if not key:
        return "CHƯA CÓ KEY"
    return f"ĐÃ CẤU HÌNH (******, độ dài {len(key)} ký tự)"


# Các biến ngữ cảnh đặc trưng của máy chấm / Hộp Tin Cậy (COACH): bất kỳ biến nào khác rỗng → suy ra is_grader=True
_GRADER_CONTEXT_ENV_VARS: tuple[str, ...] = (
    "COACH_LLM_PROVIDER",
    "COACH_LLM_FALLBACKS",
    "COACH_SECRET_SALT",
    "COACH_ORACLE_URL",
    "COACH_ORACLE_TOKEN",
    "COACH_RUN_ID",
    "COACH_HOST",
    "LAB27_VAULT_DIR",
    "LAB27_SECRETS_DIR",
    "TRIAL_KEY_FILE",
    "OFFICIAL_KEY_FILE",
    "SCORE_KEY_FILE",
    "LIVE_KEY_PATH",
)

_GRADING_MODE_TRUTHY: frozenset[str] = frozenset({
    "1",
    "true",
    "yes",
    "on",
    "hidden_trial",
    "official",
    "grading",
})

# Các biến cấu hình khóa blue_llm của máy chấm/giảng viên (có mặt trong env → tắt hoàn toàn tự nhận nguồn)
_INSTRUCTOR_KEY_ENV_VARS: tuple[str, ...] = (
    "BLUE_LLM_KEY_FILE",
    "BLUE_LLM_API_KEY",
    "LLM_KEY_FILE",
)


def _is_grader_context_env() -> bool:
    """Trả True nếu môi trường có dấu hiệu tiến trình máy chấm / Hộp Tin Cậy."""
    if os.environ.get("LAB27_GRADER", "").strip() == "1":
        return True
    if os.environ.get("LAB27_GRADING_MODE", "").strip().lower() in _GRADING_MODE_TRUTHY:
        return True
    return any(os.environ.get(k, "").strip() for k in _GRADER_CONTEXT_ENV_VARS)


def _has_instructor_or_grader_context() -> bool:
    """Trả True nếu môi trường là máy chấm hoặc giảng viên đã cấu hình khóa/cổng blue_llm (tắt tự nhận nguồn)."""
    if _is_grader_context_env():
        return True
    if any(k in os.environ for k in _INSTRUCTOR_KEY_ENV_VARS):
        return True
    if os.environ.get("BLUE_LLM_BASE_URL", "").strip():
        return True
    return False


def build_provider_config(
    mode: Optional[str] = None,
    *,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    local_aliases: Optional[dict[str, str]] = None,
    allow_unlisted_local: Optional[bool] = None,
    is_grader: Optional[bool] = None,
    fallback_providers: Optional[list[str]] | str | None = None,
) -> ProviderConfig:
    load_dotenv_once()
    env_grader = _is_grader_context_env()
    eff_grader = bool(is_grader) if is_grader is not None else env_grader

    explicit_mode_arg = (mode or "").strip()
    env_mode_raw = (os.environ.get("LLM_PROVIDER_MODE") or os.environ.get("LLM_PROVIDER") or "").strip()
    raw_mode = explicit_mode_arg or env_mode_raw or "blue_llm"
    raw_mode_low = raw_mode.lower().replace("-", "_")
    eff_mode = normalize_provider_mode(raw_mode)

    target_provider = ""
    if eff_mode == "blue_llm":
        target_provider = "blue_llm"
    elif eff_mode == "google_genai":
        target_provider = "gemini_direct"
    elif raw_mode_low in ("openrouter", "open_router"):
        target_provider = "openrouter"

    # Tự nhận nguồn CHỈ chạy ở máy học viên: tắt hoàn toàn trên máy chấm / ngữ cảnh giảng viên / khi truyền provider tường minh
    auto_detected = False
    auto_source = ""
    if (
        not eff_grader
        and not _has_instructor_or_grader_context()
        and not explicit_mode_arg
        and api_key is None
        and eff_mode == "blue_llm"
    ):
        blue_key, _ = resolve_api_key_with_source(
            "blue_llm",
            api_key,
            provider_name="blue_llm",
            disallow_non_blue_keys=True,
        )
        if not blue_key:
            gem_key, gem_src = resolve_provider_key_with_source("gemini_direct")
            if gem_key:
                eff_mode = "google_genai"
                target_provider = "gemini_direct"
                auto_detected = True
                auto_source = gem_src
            else:
                or_key, or_src = resolve_provider_key_with_source("openrouter")
                if or_key:
                    eff_mode = "openai_compat"
                    target_provider = "openrouter"
                    auto_detected = True
                    auto_source = or_src

    default_urls = {
        "blue_llm": DEFAULT_BLUE_LLM_BASE_URL,
        "openai_compat": DEFAULT_OPENROUTER_BASE_URL,
        "anthropic_native": "https://api.anthropic.com",
        "google_genai": DEFAULT_GEMINI_DIRECT_BASE_URL,
    }

    env_base_url = os.environ.get("LLM_BASE_URL", "").strip()
    raw_arg_url = (base_url or "").strip()
    ignored_env_base_url = ""

    if target_provider == "gemini_direct":
        if env_base_url and not _is_host_allowed_for_provider(env_base_url, "gemini_direct"):
            ignored_env_base_url = env_base_url
            eff_env_url = ""
        else:
            eff_env_url = env_base_url
        raw_gem_url = os.environ.get("GEMINI_BASE_URL", "").strip()
        if raw_gem_url and _is_blue_llm_url(raw_gem_url):
            ignored_env_base_url = ignored_env_base_url or raw_gem_url
            eff_gem_url = ""
        else:
            eff_gem_url = raw_gem_url
        eff_arg_url = raw_arg_url if (raw_arg_url and not _is_blue_llm_url(raw_arg_url)) else ""
        b_url = (
            eff_arg_url
            or eff_gem_url
            or eff_env_url
            or DEFAULT_GEMINI_DIRECT_BASE_URL
        )
    elif target_provider == "openrouter":
        if env_base_url and not _is_host_allowed_for_provider(env_base_url, "openrouter"):
            ignored_env_base_url = env_base_url
            eff_env_url = ""
        else:
            eff_env_url = env_base_url
        raw_or_url = os.environ.get("OPENROUTER_BASE_URL", "").strip()
        if raw_or_url and _is_blue_llm_url(raw_or_url):
            ignored_env_base_url = ignored_env_base_url or raw_or_url
            eff_or_url = ""
        else:
            eff_or_url = raw_or_url
        eff_arg_url = raw_arg_url if (raw_arg_url and not _is_blue_llm_url(raw_arg_url)) else ""
        b_url = (
            eff_arg_url
            or eff_or_url
            or eff_env_url
            or DEFAULT_OPENROUTER_BASE_URL
        )
    elif eff_mode == "blue_llm":
        b_url = (
            raw_arg_url
            or env_base_url
            or os.environ.get("BLUE_LLM_BASE_URL", "").strip()
            or DEFAULT_BLUE_LLM_BASE_URL
        )
    else:
        if env_base_url and _is_blue_llm_url(env_base_url):
            ignored_env_base_url = env_base_url
            eff_env_url = ""
        else:
            eff_env_url = env_base_url
        eff_arg_url = raw_arg_url if (raw_arg_url and not _is_blue_llm_url(raw_arg_url)) else ""
        b_url = eff_arg_url or eff_env_url or default_urls[eff_mode]

    b_url = b_url.strip().rstrip("/")
    key, key_source = resolve_api_key_with_source(eff_mode, api_key, provider_name=target_provider)

    if auto_detected:
        friendly = "Gemini trực tiếp (gemini)" if target_provider == "gemini_direct" else "OpenRouter (openrouter)"
        extra_url_note = " (đã bỏ qua LLM_BASE_URL không khớp)" if ignored_env_base_url else ""
        print(
            f"ℹ Chưa có khóa cổng lớp → tự dùng {friendly} từ biến {auto_source}{extra_url_note}.",
            flush=True,
        )
    elif ignored_env_base_url:
        lbl = "gemini" if target_provider == "gemini_direct" else (target_provider or eff_mode)
        print(
            f"ℹ Nguồn '{lbl}' bỏ qua LLM_BASE_URL không khớp ({_url_host(ignored_env_base_url)}), dùng URL chuẩn {b_url}.",
            flush=True,
        )

    aliases = _parse_local_aliases(eff_mode, eff_grader, local_aliases)
    if allow_unlisted_local is None:
        allow_unlisted = os.environ.get("ALLOW_UNLISTED_LOCAL_MODEL", "").strip() == "1"
    else:
        allow_unlisted = bool(allow_unlisted_local)
    if eff_grader or eff_mode == "blue_llm":
        allow_unlisted = False

    cfg = ProviderConfig(
        mode=eff_mode,
        base_url=b_url,
        api_key=key,
        local_aliases=aliases,
        allow_unlisted_local=allow_unlisted,
        is_grader=eff_grader,
        provider_name=target_provider,
        api_key_source=key_source,
        auto_detected=auto_detected,
    )
    cfg.fallbacks = build_fallback_chain(fallback_providers, primary_name=cfg.provider_name, is_grader=eff_grader)
    return cfg


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Tách object JSON đầu tiên hợp lệ từ câu trả lời của LLM (chịu được markdown code fence)."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("LLM trả về chuỗi rỗng")
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
    if fence:
        try:
            obj = json.loads(fence.group(1))
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for idx in range(start, len(text)):
            ch = text[idx]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        cand = text[start : idx + 1]
                        try:
                            obj = json.loads(cand)
                            if isinstance(obj, dict):
                                return obj
                        except json.JSONDecodeError:
                            break
        start = text.find("{", start + 1)
    raise ValueError(f"Không tách được JSON object từ phản hồi LLM: {text[:220]!r}")


def _parse_gateway_cost_header(headers: dict[str, str]) -> float | None:
    for key in ("x-litellm-response-cost", "x-response-cost", "x-gateway-cost", "x-cost-usd"):
        raw = headers.get(key)
        if raw is not None:
            try:
                return float(str(raw).strip())
            except ValueError:
                continue
    return None


TransportFn = Callable[[str, dict[str, Any], dict[str, str], float], tuple[int, dict[str, Any], dict[str, str]]]


class MultiProviderClient:
    """Bộ dịch trung tính + gọi HTTP + cầu chì ngân sách + sổ `ledger.jsonl`."""

    def __init__(
        self,
        config: Optional[ProviderConfig] = None,
        *,
        ledger_path: Optional[Path] = None,
        budget: Optional[dict[str, Any]] = None,
        benchmark_per_run_fuse_usd: Optional[float] = None,
        catalog: Optional[dict[str, Any]] = None,
        transport: Optional[TransportFn] = None,
        retry_backoff_sec: float = 0.7,
        max_retries: int = MAX_RETRY_ATTEMPTS,
        stop_after_identical_repeats: Optional[int] = None,
    ) -> None:
        self.cfg = config or build_provider_config()
        eff_budget = dict(budget) if budget is not None else load_budget()
        if benchmark_per_run_fuse_usd is not None:
            fuse = float(benchmark_per_run_fuse_usd)
            if fuse <= 0:
                raise ValueError(f"benchmark_per_run_fuse_usd phải > 0, nhận {fuse}")
            eff_budget["max_cost_usd_per_run"] = fuse
            eff_budget["per_run_budget_usd"] = fuse
        self.budget = eff_budget
        self.catalog = catalog if catalog is not None else load_catalog()
        self.ledger_path = ledger_path
        self.transport = transport
        self.retry_backoff_sec = retry_backoff_sec
        self.max_retries = max(1, min(MAX_RETRY_ATTEMPTS, int(max_retries)))
        self.stop_after_identical_repeats = stop_after_identical_repeats
        self.cost_usd = 0.0
        self.input_tokens = 0
        self.output_tokens = 0
        self.reasoning_tokens = 0
        self.cached_input_tokens = 0
        self.calls: list[dict[str, Any]] = []
        self._step_counts: dict[str, int] = {}
        self._call_timestamps: deque[float] = deque()
        self._next_ledger_extra: dict[str, Any] = {}
        self._cfg_lock = threading.RLock()
        self._cost_override_model: str | None = None
        self.last_provider: str = self.cfg.mode
        self.fallback_events: list[dict[str, Any]] = []

    def set_ledger_path(self, path: Path) -> None:
        self.ledger_path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def budget_cap_usd(self) -> float:
        return float(self.budget.get("max_cost_usd_per_run", self.budget.get("per_run_budget_usd", 0.35)))

    @property
    def budget_remaining_usd(self) -> float:
        return round(max(0.0, self.budget_cap_usd - self.cost_usd), 6)

    def _check_budget_before_call(self, step_id: str) -> None:
        cap = self.budget_cap_usd
        if self.cost_usd >= cap:
            raise BudgetExceededError(f"Vượt trần ngân sách lượt chạy (${self.cost_usd:.4f} >= ${cap:.4f})")
        max_run = int(self.budget.get("max_calls_per_run", 140))
        if len(self.calls) >= max_run:
            raise BudgetExceededError(f"Vượt trần số lượt gọi API ({len(self.calls)} >= {max_run})")
        if step_id:
            max_step = int(self.budget.get("max_calls_per_step", 3))
            if self._step_counts.get(step_id, 0) >= max_step:
                raise BudgetExceededError(f"Bước {step_id} gọi quá {max_step} lần liên tiếp")
        now = time.monotonic()
        while self._call_timestamps and now - self._call_timestamps[0] > 60.0:
            self._call_timestamps.popleft()
        max_rpm = int(self.budget.get("max_rpm", 100))
        if len(self._call_timestamps) >= max_rpm:
            raise BudgetExceededError(f"Vượt giới hạn tốc độ {max_rpm} requests/phút")

    def _write_ledger_row(self, rec: dict[str, Any]) -> None:
        if self._next_ledger_extra:
            rec.update(self._next_ledger_extra)
            self._next_ledger_extra = {}
        self.calls.append(rec)
        if self.ledger_path is not None:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            with self.ledger_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def _record_response(self, req: NeutralLLMRequest, resp: NormalizedLLMResponse, step_id: str) -> None:
        self._call_timestamps.append(time.monotonic())
        if step_id:
            self._step_counts[step_id] = self._step_counts.get(step_id, 0) + 1
        self.input_tokens += resp.input_tokens
        self.output_tokens += resp.output_tokens
        self.reasoning_tokens += resp.reasoning_tokens
        self.cached_input_tokens += resp.cached_input_tokens
        self.cost_usd = round(self.cost_usd + resp.standardized_cost_usd, 8)
        rec: dict[str, Any] = {
            "ts": round(time.time(), 3),
            "call_index": len(self.calls) + 1,
            "case_id": req.case_id,
            "run_index": req.run_index,
            "room_id": req.room_id,
            "step_index": req.step_index,
            "step_id": step_id,
            "model": resp.model,
            "input_tokens": resp.input_tokens,
            "output_tokens": resp.output_tokens,
            "reasoning_tokens": resp.reasoning_tokens,
            "cached_input_tokens": resp.cached_input_tokens,
            "standardized_cost_usd": round(resp.standardized_cost_usd, 8),
            "gateway_header_cost_usd": resp.gateway_actual_cost_usd,
            "gateway_actual_cost_usd": resp.gateway_actual_cost_usd,
            "latency_sec": round(resp.latency_sec, 4),
            "stop_reason": resp.stop_reason,
            "is_truncated": resp.is_truncated,
            "applied_params": resp.applied_params,
            "dropped_params": resp.dropped_params,
            "error_category": resp.error_category,
            "default_model_applied": bool(getattr(req.selection, "default_model_applied", False)),
            "cumulative_cost_usd": round(self.cost_usd, 8),
        }
        if resp.is_truncated:
            rec["truncated_label"] = TRUNCATED_LABEL
        self._write_ledger_row(rec)

    def _record_rejected(
        self,
        req: NeutralLLMRequest,
        *,
        step_id: str,
        error_category: str,
        error_msg: str,
        fault_owner: str | None = None,
        fault_code: str | None = None,
        run_status: str | None = None,
    ) -> None:
        rec = {
            "ts": round(time.time(), 3),
            "call_index": len(self.calls) + 1,
            "case_id": req.case_id,
            "run_index": req.run_index,
            "room_id": req.room_id,
            "step_index": req.step_index,
            "step_id": step_id,
            "model": req.selection.model,
            "input_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
            "cached_input_tokens": 0,
            "standardized_cost_usd": 0.0,
            "gateway_header_cost_usd": None,
            "gateway_actual_cost_usd": None,
            "latency_sec": 0.0,
            "stop_reason": "error",
            "is_truncated": False,
            "applied_params": {},
            "dropped_params": [],
            "error_category": error_category,
            "error_detail": _redact_secret(error_msg, self.cfg.api_key),
            "fault_owner": fault_owner,
            "fault_code": fault_code,
            "run_status": run_status,
            "default_model_applied": bool(getattr(req.selection, "default_model_applied", False)),
            "cumulative_cost_usd": round(self.cost_usd, 8),
        }
        self._write_ledger_row(rec)

    def _default_transport(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        timeout_sec: float,
    ) -> tuple[int, dict[str, Any], dict[str, str]]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return int(getattr(resp, "status", 200)), json.loads(raw), resp_headers
        except urllib.error.HTTPError as e:
            raw_err = ""
            try:
                raw_err = e.read().decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
            resp_headers = {k.lower(): v for k, v in (e.headers.items() if e.headers else [])}
            try:
                err_obj = json.loads(raw_err) if raw_err else {"error": raw_err}
            except json.JSONDecodeError:
                err_obj = {"error": raw_err[:300]}
            return int(e.code), err_obj, resp_headers

    def _http_post_with_retry(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        timeout_sec: float,
        model: str,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        fn = self.transport or self._default_transport
        last_err: Optional[Exception] = None
        last_sig = ""
        consecutive_same = 0
        eff_max = max(1, min(MAX_RETRY_ATTEMPTS, int(self.max_retries)))
        ident_limit = self.stop_after_identical_repeats

        for attempt in range(eff_max):
            try:
                status, data, resp_headers = fn(url, payload, headers, timeout_sec)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                safe_e = _redact_secret(str(e), self.cfg.api_key)
                sig = f"net:{type(e).__name__}:{safe_e.strip().lower()[:160]}"
                consecutive_same = (consecutive_same + 1) if sig == last_sig else 1
                last_sig = sig
                last_err = LLMInfraError(
                    f"Lỗi mạng tới {self.cfg.mode} ({model}): {safe_e}",
                    upstream_error_message=safe_e,
                    error_signature=sig,
                )
                if ident_limit is not None and consecutive_same >= ident_limit:
                    raise last_err from e
                if attempt < eff_max - 1:
                    if self.retry_backoff_sec > 0:
                        time.sleep(self.retry_backoff_sec * (attempt + 1))
                    continue
                raise last_err from e

            if 200 <= status < 300:
                return data, resp_headers

            info = classify_http_error(status, data, secret=self.cfg.api_key)
            safe_data = _redact_secret(str(data), self.cfg.api_key)
            safe_upstream = _redact_secret(str(info["upstream_error_message"]), self.cfg.api_key)
            safe_sig = _redact_secret(str(info["error_signature"]), self.cfg.api_key)
            if info["retryable"]:
                sig = safe_sig
                consecutive_same = (consecutive_same + 1) if sig == last_sig else 1
                last_sig = sig
                last_err = LLMInfraError(
                    f"HTTP {status} từ {self.cfg.mode} ({model}): {safe_data}",
                    status_code=status,
                    upstream_error_message=safe_upstream,
                    error_signature=sig,
                )
                if ident_limit is not None and consecutive_same >= ident_limit:
                    raise last_err
                if attempt < eff_max - 1:
                    if self.retry_backoff_sec > 0:
                        time.sleep(self.retry_backoff_sec * (attempt + 1))
                    continue
                raise last_err

            if status in (400, 422):
                if info["fault_owner"] == FAULT_SUBMISSION:
                    raise LLMSubmissionRequestError(
                        f"HTTP {status} từ {self.cfg.mode} ({model}): {safe_data}",
                        status_code=status,
                        upstream_error_message=safe_upstream,
                        error_signature=safe_sig,
                    )
                raise LLMGraderParamError(
                    f"HTTP {status} từ {self.cfg.mode} ({model}): {safe_data}",
                    status_code=status,
                    upstream_error_message=safe_upstream,
                    error_signature=safe_sig,
                )

            if status in (401, 403):
                raise LLMInfraError(
                    _format_auth_http_error(self.cfg, status, model, safe_upstream),
                    status_code=status,
                    upstream_error_message=safe_upstream,
                    error_signature=safe_sig,
                )

            raise LLMInfraError(
                f"HTTP {status} từ {self.cfg.mode} ({model}): {safe_data}",
                status_code=status,
                upstream_error_message=safe_upstream,
                error_signature=safe_sig,
            )
        assert last_err is not None
        raise LLMInfraError(
            _redact_secret(f"Gọi {self.cfg.mode} ({model}) thất bại sau {eff_max} lần thử: {last_err}", self.cfg.api_key)
        )

    def _resolve_model_spec(self, model_id: str, role: str) -> tuple[dict[str, Any] | None, str, bool]:
        """Trả `(spec_or_None, canonical_model_id, is_unlisted_local)`."""
        mid = str(model_id or "").strip()
        if not mid:
            mid = cheapest_chat_model(self.catalog)
        try:
            spec = get_model(mid, role=role, catalog=self.catalog)
            return spec, mid, False
        except UnlistedModelError:
            if self.cfg.allow_unlisted_local and self.cfg.mode != "blue_llm" and not self.cfg.is_grader:
                print(f"\033[91;1m⚠ {UNLISTED_LOCAL_BANNER} (model={mid!r})\033[0m", flush=True)
                return None, mid, True
            raise

    def _wire_model_name(self, canonical_model: str) -> str:
        if self.cfg.mode == "blue_llm":
            return canonical_model
        if not self.cfg.is_grader and canonical_model in self.cfg.local_aliases:
            return self.cfg.local_aliases[canonical_model]
        # Ánh xạ ID chuẩn → ID của từng nguồn (Gemini trực tiếp / OpenRouter) đọc từ bảng khóa harness/runtime/config/models_allowed.json
        for m in self.catalog.get("models") or []:
            if isinstance(m, dict) and m.get("model_id") == canonical_model:
                ids = m.get("provider_model_ids") or {}
                return str(ids.get(self.cfg.provider_name) or canonical_model)
        return canonical_model

    def translate_request(
        self,
        req: NeutralLLMRequest,
        *,
        role: str = "planner",
    ) -> tuple[str, dict[str, Any], dict[str, str], dict[str, Any], list[dict[str, str]], dict[str, Any] | None, str, bool]:
        """Dịch `NeutralLLMRequest` sang `(url, payload, headers, applied_params, dropped_params, spec, canonical_model, is_unlisted)`."""
        spec, canonical_model, is_unlisted = self._resolve_model_spec(req.selection.model, role=role)
        wire_model = self._wire_model_name(canonical_model)
        applied: dict[str, Any] = {"wire_model": wire_model}
        dropped: list[dict[str, str]] = []

        # ---- Đường /gemini-decisions
        if spec is not None and spec["endpoint_kind"] == "gemini_decisions" and self.cfg.mode == "blue_llm":
            if req.selection.temperature is not None:
                dropped.append({"param": "temperature", "reason": "unsupported_by_model"})
            norm_r = normalize_reasoning_effort(req.selection.reasoning_effort)
            if norm_r != "default":
                dropped.append({"param": "reasoning_effort", "reason": "unsupported_by_model"})
            if req.selection.max_output_tokens is not None:
                dropped.append({"param": "max_output_tokens", "reason": "unsupported_by_model"})
            base = self.cfg.base_url
            url = base[:-3] + "/gemini-decisions" if base.endswith("/v1") else f"{base}/gemini-decisions"
            payload = dict(req.decision_payload or {})
            payload["model"] = wire_model
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.cfg.api_key}",
            }
            return url, payload, headers, applied, dropped, spec, canonical_model, is_unlisted

        # ---- Chat completions (hoặc Anthropic native)
        if is_unlisted or spec is None:
            # Tham số tối thiểu cho model ngoài danh sách chạy local (không temperature, không reasoning)
            if req.selection.temperature is not None:
                dropped.append({"param": "temperature", "reason": "unlisted_local_minimal_params"})
            if normalize_reasoning_effort(req.selection.reasoning_effort) != "default":
                dropped.append({"param": "reasoning_effort", "reason": "unlisted_local_minimal_params"})
            max_out = req.selection.max_output_tokens
            eff_temp = None
            eff_reasoning = None
            use_json_mode = False
        else:
            # max_output_tokens từ selection hoặc default của bảng
            default_max = int(spec["default_max_output_tokens"])
            limit_max = int(spec["max_output_tokens_limit"])
            max_out = int(req.selection.max_output_tokens) if req.selection.max_output_tokens is not None else default_max
            if limit_max > 0 and max_out > limit_max:
                max_out = limit_max
            applied["max_output_tokens"] = max_out

            # temperature
            if req.selection.temperature is not None:
                if spec["supports_temperature"]:
                    eff_temp: float | None = float(req.selection.temperature)
                    applied["temperature"] = eff_temp
                else:
                    eff_temp = None
                    dropped.append({"param": "temperature", "reason": "unsupported_by_model"})
            else:
                eff_temp = None

            # reasoning_effort — ánh xạ mức gần nhất theo level_map
            r_cfg = spec["reasoning"]
            norm_r = normalize_reasoning_effort(req.selection.reasoning_effort)
            wire_param = r_cfg.get("wire_param")
            level_map = r_cfg.get("level_map") or {}
            eff_reasoning: tuple[str, str] | None = None
            if wire_param:
                mapped = level_map.get(norm_r)
                if mapped is None and norm_r != "default":
                    # Fallback mức gần nhất có trong allowed_levels
                    allowed_lv = list(r_cfg.get("allowed_levels") or [])
                    if allowed_lv:
                        mapped = allowed_lv[0]
                if mapped is not None:
                    eff_reasoning = (str(wire_param), str(mapped))
                    applied[str(wire_param)] = str(mapped)
                    if norm_r != "default" and str(mapped) != norm_r:
                        applied["reasoning_effort_mapped_from"] = norm_r
            elif norm_r != "default":
                dropped.append({"param": "reasoning_effort", "reason": "unsupported_by_model"})

            # JSON mode
            use_json_mode = bool(req.expect_json and spec["supports_json_mode"])
            if req.expect_json and not spec["supports_json_mode"]:
                dropped.append({"param": "response_format", "reason": "unsupported_by_model"})

        if self.cfg.mode == "anthropic_native":
            base = self.cfg.base_url
            url = f"{base}/messages" if base.endswith("/v1") else f"{base}/v1/messages"
            content: list[dict[str, Any]] = []
            for idx, img in enumerate(req.images_b64):
                if len(req.images_b64) > 1:
                    content.append({"type": "text", "text": f"SLOT_{idx + 1}:"})
                content.append({
                    "type": "image",
                    "source": {"type": "base64", "media_type": img.get("mime_type", "image/webp"), "data": img["data"]},
                })
            content.append({"type": "text", "text": req.user_text})
            payload = {
                "model": wire_model,
                "messages": [{"role": "user", "content": content}],
            }
            if max_out is not None and max_out > 0:
                payload["max_tokens"] = max_out
            if req.system_prompt:
                payload["system"] = req.system_prompt
            if eff_temp is not None:
                payload["temperature"] = eff_temp
            headers = {
                "Content-Type": "application/json",
                "x-api-key": self.cfg.api_key,
                "anthropic-version": "2023-06-01",
            }
        else:
            base = self.cfg.base_url
            if base.endswith("/chat/completions"):
                url = base
            elif self.cfg.mode == "blue_llm" and not base.endswith("/v1"):
                url = f"{base}/v1/chat/completions"
            else:
                url = f"{base}/chat/completions"
            messages: list[dict[str, Any]] = []
            if req.system_prompt:
                messages.append({"role": "system", "content": req.system_prompt})
            if req.images_b64:
                parts: list[dict[str, Any]] = []
                for idx, img in enumerate(req.images_b64):
                    if len(req.images_b64) > 1:
                        parts.append({"type": "text", "text": f"SLOT_{idx + 1}:"})
                    mime = img.get("mime_type", "image/webp")
                    parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{img['data']}"}})
                parts.append({"type": "text", "text": req.user_text})
                messages.append({"role": "user", "content": parts})
            else:
                messages.append({"role": "user", "content": req.user_text})
            payload = {"model": wire_model, "messages": messages}
            if max_out is not None and max_out > 0:
                payload["max_tokens"] = max_out
            if eff_temp is not None:
                payload["temperature"] = eff_temp
            if eff_reasoning is not None:
                payload[eff_reasoning[0]] = eff_reasoning[1]
            if use_json_mode:
                payload["response_format"] = {"type": "json_object"}
                applied["response_format"] = "json_object"
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.cfg.api_key}",
                "User-Agent": "AI20K-Lab27-Agent/3.0",
            }
        return url, payload, headers, applied, dropped, spec, canonical_model, is_unlisted

    def execute(
        self,
        req: NeutralLLMRequest,
        *,
        role: str = "planner",
        step_id: str = "",
        timeout_sec: float = 45.0,
        providers: Optional[list[ProviderConfig]] = None,
    ) -> NormalizedLLMResponse:
        """Thực thi `NeutralLLMRequest` qua chuỗi nhà cung cấp (chính → dự phòng khi 429/5xx/lỗi mạng).

        Chi phí luôn tính theo CÙNG bảng giá khóa `harness/runtime/config/models_allowed.json` (ID model chuẩn), bất kể nguồn nào trả lời.
        Lỗi tham số 400/422, lỗi nội dung, vượt ngân sách KHÔNG kích hoạt dự phòng.
        """
        chain = list(providers) if providers is not None else self.cfg.chain()
        is_decision = bool(req.decision_payload)
        if is_decision:
            # /gemini-decisions chỉ có trên cổng blue-llm → dự phòng xử lý riêng trong decision_choice
            chain = [c for c in chain if c.mode == "blue_llm"] or chain[:1]
        base_extra = dict(self._next_ledger_extra)
        failed: list[str] = []
        last_exc: Optional[LLMInfraError] = None
        with self._cfg_lock:
            primary = self.cfg
            try:
                for idx, cfg in enumerate(chain):
                    self.cfg = cfg
                    extra = dict(base_extra)
                    extra["provider_name"] = cfg.provider_name
                    if failed:
                        extra["fallback_from"] = list(failed)
                    self._next_ledger_extra = extra
                    try:
                        resp = self._execute_once(req, role=role, step_id=step_id, timeout_sec=timeout_sec)
                        self.last_provider = cfg.mode
                        return resp
                    except LLMInfraError as e:
                        last_exc = e
                        failed.append(cfg.provider_name)
                        if idx < len(chain) - 1:
                            nxt = chain[idx + 1].provider_name
                            self.fallback_events.append({
                                "ts": round(time.time(), 3), "from": cfg.provider_name, "to": nxt,
                                "status_code": getattr(e, "status_code", None), "model": req.selection.model,
                            })
                            print(f"⚠ Nguồn '{cfg.provider_name}' lỗi hạ tầng ({getattr(e, 'status_code', None) or type(e).__name__}) "
                                  f"→ tự chuyển sang dự phòng '{nxt}'.", flush=True)
                            continue
                        raise
            finally:
                self.cfg = primary
                self._next_ledger_extra = {}
        assert last_exc is not None
        raise last_exc

    def _execute_once(
        self,
        req: NeutralLLMRequest,
        *,
        role: str = "planner",
        step_id: str = "",
        timeout_sec: float = 45.0,
    ) -> NormalizedLLMResponse:
        """Thực thi một `NeutralLLMRequest` trên `self.cfg` hiện tại và trả `NormalizedLLMResponse` (có ghi ledger)."""
        eff_step_id = step_id or f"{req.case_id}_r{req.run_index}_{req.room_id}_s{req.step_index}"
        self._check_budget_before_call(eff_step_id)

        try:
            url, payload, headers, applied, dropped, spec, canonical_model, is_unlisted = self.translate_request(req, role=role)
        except (UnlistedModelError, InvalidModelRoleError) as e:
            self._record_rejected(req, step_id=eff_step_id, error_category="request_schema_error", error_msg=str(e))
            raise

        if (
            (not self.cfg.api_key or _is_placeholder_key(self.cfg.api_key))
            and self.transport is None
            and "127.0.0.1" not in self.cfg.base_url
            and "localhost" not in self.cfg.base_url
        ):
            raise LLMInfraError(
                _format_missing_key_error(self.cfg),
                upstream_error_message="missing_api_key",
            )

        # Tuyệt đối không bao giờ gửi khóa Gemini/OpenRouter tới cổng blue-llm
        is_non_blue_key = _is_non_blue_provider_key(self.cfg.api_key)
        is_non_blue_cfg = self.cfg.provider_name in ("gemini_direct", "openrouter") or self.cfg.mode == "google_genai"
        if (_is_blue_llm_url(url) and (is_non_blue_cfg or is_non_blue_key)) or (
            self.cfg.mode == "blue_llm" and is_non_blue_key
        ):
            if self.cfg.api_key.startswith("AIza") or self.cfg.provider_name == "gemini_direct" or self.cfg.mode == "google_genai":
                hint = "Mở .env, điền GEMINI_API_KEY=<khóa của bạn>, đặt LLM_PROVIDER_MODE=gemini và xóa/comment dòng LLM_BASE_URL."
            else:
                hint = "Mở .env, điền OPENROUTER_API_KEY=<khóa của bạn>, đặt LLM_PROVIDER_MODE=openrouter và xóa/comment dòng LLM_BASE_URL."
            raise LLMInfraError(
                f"Đã chặn gửi khóa Gemini/OpenRouter tới cổng blue-llm ({url}). {hint}",
                upstream_error_message="refused_non_blue_key_to_blue_llm",
            )

        t0 = time.monotonic()
        try:
            raw, resp_headers = self._http_post_with_retry(url, payload, headers, timeout_sec, canonical_model)
        except LLMCallError as e:
            self._record_rejected(
                req,
                step_id=eff_step_id,
                error_category=e.error_category,
                error_msg=str(e),
                fault_owner=e.fault_owner,
                fault_code=e.fault_code,
                run_status=e.run_status,
            )
            raise
        latency_sec = time.monotonic() - t0

        gateway_cost = _parse_gateway_cost_header(resp_headers)

        # ---- Chuẩn hóa phản hồi /gemini-decisions
        if spec is not None and spec["endpoint_kind"] == "gemini_decisions" and self.cfg.mode == "blue_llm":
            ans_block = (
                raw.get("answers", {}).get("verdict")
                or raw.get("decisions", {}).get("verdict")
                or raw.get("results", {}).get("verdict")
                or raw.get("verdict")
                or {}
            )
            if isinstance(ans_block, str):
                choice, prob = ans_block, 1.0
            else:
                choice = (
                    ans_block.get("choice")
                    or ans_block.get("answer")
                    or ans_block.get("label")
                    or ans_block.get("selected")
                    or ""
                )
                scores = ans_block.get("probabilities") or ans_block.get("scores") or {}
                prob = float(scores.get(choice, ans_block.get("probability", ans_block.get("confidence", 1.0))))
                if not choice and scores:
                    choice = max(scores, key=lambda k: float(scores[k]))
                    prob = float(scores[choice])
            usage = raw.get("usage") or raw.get("usageMetadata") or {}
            in_tok = int(usage.get("prompt_tokens") or usage.get("promptTokenCount") or 0)
            std_cost = compute_standardized_cost(canonical_model, {"calls": 1}, catalog=self.catalog)
            resp = NormalizedLLMResponse(
                model=canonical_model,
                text=json.dumps({"choice": choice, "probability": round(prob, 4)}, ensure_ascii=False),
                input_tokens=in_tok,
                output_tokens=0,
                reasoning_tokens=0,
                cached_input_tokens=0,
                stop_reason="end_turn",
                is_truncated=False,
                standardized_cost_usd=std_cost,
                gateway_actual_cost_usd=gateway_cost,
                latency_sec=latency_sec,
                applied_params=applied,
                dropped_params=dropped,
                error_category=None if choice else "content_error",
            )
            self._record_response(req, resp, eff_step_id)
            return resp

        # ---- Chuẩn hóa phản hồi Anthropic native hoặc OpenAI Chat Completions
        if self.cfg.mode == "anthropic_native":
            blocks = raw.get("content") or []
            text_out = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
            usage = raw.get("usage") or {}
            in_tok = int(usage.get("input_tokens") or 0)
            out_tok = int(usage.get("output_tokens") or 0)
            reasoning_tok = int(usage.get("thinking_tokens") or usage.get("reasoning_tokens") or 0)
            cached_tok = int(usage.get("cache_read_input_tokens") or 0)
            finish_reason = str(raw.get("stop_reason") or "end_turn").lower()
        else:
            choice0 = (raw.get("choices") or [{}])[0]
            msg = choice0.get("message") or {}
            content_val = msg.get("content") or ""
            if isinstance(content_val, list):
                text_out = "\n".join(p.get("text", "") for p in content_val if isinstance(p, dict)).strip()
            else:
                text_out = str(content_val).strip()
            usage = raw.get("usage") or {}
            in_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            out_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
            comp_details = usage.get("completion_tokens_details") or {}
            prompt_details = usage.get("prompt_tokens_details") or {}
            reasoning_tok = int(comp_details.get("reasoning_tokens") or usage.get("reasoning_tokens") or 0)
            cached_tok = int(prompt_details.get("cached_tokens") or usage.get("cache_read_input_tokens") or 0)
            finish_reason = str(choice0.get("finish_reason") or "stop").lower()

        if spec is not None and spec.get("output_tokens_include_reasoning") and reasoning_tok > out_tok:
            out_tok = reasoning_tok

        is_truncated = finish_reason in ("length", "max_tokens")
        if is_truncated:
            stop_reason = "truncated"
            err_cat: str | None = None
        elif finish_reason in ("content_filter", "refusal"):
            stop_reason = "content_refused"
            err_cat = "content_error"
        else:
            stop_reason = "end_turn"
            err_cat = None

        if is_unlisted:
            std_cost = 0.0
        elif self._cost_override_model:
            std_cost = compute_standardized_cost(self._cost_override_model, {"calls": 1}, catalog=self.catalog)
        else:
            std_cost = compute_standardized_cost(
                canonical_model,
                {
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "reasoning_tokens": reasoning_tok,
                    "cached_input_tokens": cached_tok,
                },
                catalog=self.catalog,
            )

        resp = NormalizedLLMResponse(
            model=canonical_model,
            text=text_out,
            input_tokens=in_tok,
            output_tokens=out_tok,
            reasoning_tokens=reasoning_tok,
            cached_input_tokens=cached_tok,
            stop_reason=stop_reason,
            is_truncated=is_truncated,
            standardized_cost_usd=std_cost,
            gateway_actual_cost_usd=gateway_cost,
            latency_sec=latency_sec,
            applied_params=applied,
            dropped_params=dropped,
            error_category=err_cat,
        )
        self._record_response(req, resp, eff_step_id)
        return resp

    def chat_json(
        self,
        *,
        selection: ModelSelection | None = None,
        model: str = "",
        reasoning_effort: str = "default",
        max_output_tokens: int | None = None,
        temperature: float | None = None,
        system_prompt: str,
        user_text: str,
        images: Optional[list[tuple[bytes, str]]] = None,
        case_id: str = "",
        run_index: int = 1,
        room_id: str = "",
        step_index: int = 0,
        step_id: str = "",
    ) -> dict[str, Any]:
        """Gọi ĐÚNG model học viên đã chọn và tách JSON; nếu rỗng/hỏng chỉ retry trên CÙNG model (không đổi model)."""
        sel = selection or ModelSelection(
            model=model or cheapest_chat_model(self.catalog),
            reasoning_effort=reasoning_effort,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
            default_model_applied=not bool(model),
        )
        if sel.default_model_applied:
            print(f"ℹ Không có model được chọn → dùng model chat rẻ nhất mặc định: {sel.model} "
                  "(ghi default_model_applied=true trong ledger.jsonl)", flush=True)
        imgs_b64 = [
            {"mime_type": mime, "data": base64.b64encode(b).decode("ascii")}
            for b, mime in (images or [])
        ]
        eff_step_id = step_id or f"{case_id}_r{run_index}_{room_id}_s{step_index}"
        max_retries = min(2, max(1, int(self.budget.get("max_calls_per_step", 3))))

        last_err: Optional[Exception] = None
        for attempt in range(max_retries):
            prompt = user_text if attempt == 0 else (user_text + "\n\nCHỈ TRẢ VỀ ĐÚNG 1 JSON OBJECT HỢP LỆ.")
            req = NeutralLLMRequest(
                case_id=case_id,
                run_index=run_index,
                room_id=room_id,
                step_index=step_index,
                selection=sel,
                system_prompt=system_prompt,
                user_text=prompt,
                images_b64=imgs_b64,
                expect_json=True,
            )
            resp = self.execute(req, role="planner", step_id=eff_step_id)
            if resp.error_category == "content_error":
                last_err = LLMContentError(f"Model {resp.model} từ chối nội dung ({resp.stop_reason})")
                continue
            try:
                parsed = extract_json_object(resp.text)
                return {
                    "parsed": parsed,
                    "response": resp,
                    "text": resp.text,
                    "provider": self.last_provider,
                    "model": resp.model,
                    "latency_ms": round(resp.latency_sec * 1000.0, 1),
                    "input_tokens": resp.input_tokens,
                    "output_tokens": resp.output_tokens,
                    "reasoning_tokens": resp.reasoning_tokens,
                    "cached_input_tokens": resp.cached_input_tokens,
                    "is_truncated": resp.is_truncated,
                    "stop_reason": resp.stop_reason,
                    "cost_usd": resp.standardized_cost_usd,
                }
            except ValueError as e:
                last_err = LLMContentError(f"JSON không hợp lệ từ {resp.model}: {e}")
                continue
        assert last_err is not None
        raise last_err

    def decision_choice(
        self,
        *,
        prompt_text: str,
        choices: dict[str, str],
        instructions: str = "Chọn đúng một nhãn phù hợp nhất với tiêu chí.",
        image_bytes: Optional[bytes] = None,
        images: Optional[list[bytes]] = None,
        image_mime: str = "image/webp",
        timeout_sec: float = 25.0,
        case_id: str = "",
        run_index: int = 1,
        room_id: str = "",
        step_index: int = 0,
        step_id: str = "",
        selection: Optional[ModelSelection] = None,
    ) -> dict[str, Any]:
        """Structured Choice đa phương thức ủy quyền qua `execute(NeutralLLMRequest)`."""
        eff_step_id = step_id or f"{case_id}_r{run_index}_{room_id}_s{step_index}_dec"
        if self.cfg.native_gemini_decisions:
            inputs: list[dict[str, Any]] = []
            for idx, img in enumerate(images or []):
                inputs.append({"type": "text", "text": f"SLOT_{idx + 1}:"})
                inputs.append({
                    "type": "image",
                    "mime_type": image_mime,
                    "data": base64.b64encode(img).decode("ascii"),
                    "resolution": "high",
                })
            if image_bytes:
                inputs.append({
                    "type": "image",
                    "mime_type": image_mime,
                    "data": base64.b64encode(image_bytes).decode("ascii"),
                    "resolution": "high",
                })
            inputs.append({"type": "text", "text": prompt_text})
            decision_payload = {
                "model": "gemini-decision-1",
                "input": inputs,
                "questions": {
                    "verdict": {
                        "type": "choice",
                        "instructions": instructions,
                        "criteria": choices,
                    }
                },
            }
            sel = selection or ModelSelection(model="gemini-decision-1")
            req = NeutralLLMRequest(
                case_id=case_id,
                run_index=run_index,
                room_id=room_id,
                step_index=step_index,
                selection=sel,
                system_prompt="",
                user_text=prompt_text,
                decision_payload=decision_payload,
                expect_json=True,
            )
            fb_chain = [c for c in self.cfg.chain()[1:] if c.mode != "blue_llm"]
            try:
                resp = self.execute(req, role="decision_native", step_id=eff_step_id, timeout_sec=timeout_sec,
                                    providers=[self.cfg])
            except LLMInfraError as e:
                if not fb_chain:
                    raise
                print(f"⚠ /gemini-decisions lỗi hạ tầng ({getattr(e, 'status_code', None) or type(e).__name__}) "
                      f"→ dự phòng Structured Choice bằng model chat qua '{fb_chain[0].provider_name}' "
                      "(vẫn tính giá gemini-decision-1).", flush=True)
                self.fallback_events.append({"ts": round(time.time(), 3), "from": self.cfg.provider_name,
                                             "to": fb_chain[0].provider_name, "status_code": getattr(e, "status_code", None),
                                             "model": "gemini-decision-1"})
                return self._decision_via_chat(
                    prompt_text=prompt_text, choices=choices, instructions=instructions, image_bytes=image_bytes,
                    images=images, image_mime=image_mime, timeout_sec=timeout_sec, case_id=case_id,
                    run_index=run_index, room_id=room_id, step_index=step_index, eff_step_id=eff_step_id,
                    selection=None, providers=fb_chain, meter_as_decision=True,
                )
            parsed = json.loads(resp.text) if resp.text else {}
            return {
                "choice": str(parsed.get("choice", "")),
                "probability": float(parsed.get("probability", 0.0)),
                "provider": self.last_provider,
                "model": resp.model,
                "latency_ms": round(resp.latency_sec * 1000.0, 1),
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
                "cost_usd": resp.standardized_cost_usd,
                "response": resp,
            }

        return self._decision_via_chat(
            prompt_text=prompt_text, choices=choices, instructions=instructions, image_bytes=image_bytes,
            images=images, image_mime=image_mime, timeout_sec=timeout_sec, case_id=case_id,
            run_index=run_index, room_id=room_id, step_index=step_index, eff_step_id=eff_step_id,
            selection=selection, providers=None, meter_as_decision=False,
        )

    def _decision_via_chat(
        self,
        *,
        prompt_text: str,
        choices: dict[str, str],
        instructions: str,
        image_bytes: Optional[bytes],
        images: Optional[list[bytes]],
        image_mime: str,
        timeout_sec: float,
        case_id: str,
        run_index: int,
        room_id: str,
        step_index: int,
        eff_step_id: str,
        selection: Optional[ModelSelection],
        providers: Optional[list[ProviderConfig]],
        meter_as_decision: bool,
    ) -> dict[str, Any]:
        # Nhà cung cấp ngoài blue_llm (CHỈ trên máy của nhóm): gemini-decision-1 chỉ có trên cổng blue-llm,
        # nên Structured Choice được thực hiện bằng model chat trong bảng — có in thông báo + ghi ledger,
        # KHÔNG bao giờ âm thầm. Máy chấm (LAB27_GRADER=1) luôn phải dùng blue_llm -> từ chối.
        if self.cfg.is_grader and not meter_as_decision:
            raise InvalidModelRoleError(
                "Máy chấm bắt buộc gọi gemini-decision-1 qua cổng blue_llm (/gemini-decisions); "
                f"không chấp nhận chế độ '{self.cfg.mode}'."
            )
        imgs_b64: list[dict[str, str]] = [
            {"mime_type": image_mime, "data": base64.b64encode(b).decode("ascii")} for b in (images or [])
        ]
        if image_bytes:
            imgs_b64.append({"mime_type": image_mime, "data": base64.b64encode(image_bytes).decode("ascii")})
        criteria_lines = "\n".join(f'- "{k}": {desc}' for k, desc in choices.items())
        valid_keys = ", ".join(f'"{k}"' for k in choices)
        sys_p = (
            "Bạn là bộ phân loại quyết định có cấu trúc. "
            'CHỈ trả về đúng một JSON object dạng {"choice": "<NHÃN>"} với <NHÃN> thuộc tập cho phép.'
        )
        usr_p = (
            f"{prompt_text}\n\nHướng dẫn: {instructions}\n"
            f"Các nhãn hợp lệ:\n{criteria_lines}\n\n"
            f'Trả về JSON duy nhất có trường "choice" là một trong [{valid_keys}].'
        )
        if selection and selection.model != "gemini-decision-1":
            chat_sel = selection
        else:
            chat_sel = ModelSelection(model=cheapest_chat_model(self.catalog), default_model_applied=True)
        print(f"ℹ Chế độ '{self.cfg.mode}' (máy của nhóm) không có gemini-decision-1 → Structured Choice chạy bằng model chat "
              f"{chat_sel.model} (ghi decision_via_chat_model trong ledger.jsonl; máy chấm luôn dùng blue_llm).", flush=True)
        self._next_ledger_extra = {"decision_via_chat_model": chat_sel.model, "decision_requested_model": "gemini-decision-1"}
        req = NeutralLLMRequest(
            case_id=case_id,
            run_index=run_index,
            room_id=room_id,
            step_index=step_index,
            selection=chat_sel,
            system_prompt=sys_p,
            user_text=usr_p,
            images_b64=imgs_b64,
            expect_json=True,
        )
        if meter_as_decision:
            self._next_ledger_extra["decision_failover"] = True
            self._cost_override_model = "gemini-decision-1"
        try:
            resp = self.execute(req, role="planner", step_id=eff_step_id, timeout_sec=timeout_sec, providers=providers)
        finally:
            self._cost_override_model = None
        picked = ""
        try:
            obj = extract_json_object(resp.text)
            cand = str(obj.get("choice", "")).strip()
            if cand in choices:
                picked = cand
        except ValueError:
            pass
        if not picked:
            for k in choices:
                if re.search(rf"\b{re.escape(k)}\b", resp.text):
                    picked = k
                    break
        return {
            "choice": picked,
            "probability": 1.0 if picked else 0.0,
            "provider": self.last_provider,
            "model": resp.model,
            "latency_ms": round(resp.latency_sec * 1000.0, 1),
            "input_tokens": resp.input_tokens,
            "output_tokens": resp.output_tokens,
            "cost_usd": resp.standardized_cost_usd,
            "response": resp,
        }


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m harness.runtime.llm_provider", description="Kiểm tra cấu hình kết nối LLM cho Lab 27")
    ap.add_argument("--provider", default="", help="blue_llm | gemini | openrouter | openai_compat")
    ap.add_argument("--doctor", action="store_true", help="In bảng chẩn đoán cấu hình hiện tại (ẩn hoàn toàn API key)")
    ap.add_argument("--benchmark-per-run-fuse-usd", type=float, default=None, help="Ghi đè trần chi phí mỗi lượt (USD)")
    args = ap.parse_args(argv)

    cfg = build_provider_config(args.provider or None)
    b = load_budget(benchmark_per_run_fuse_usd=args.benchmark_per_run_fuse_usd)
    g = _provider_env_guidance(cfg)
    non_blue_key_mismatch = (
        (cfg.mode == "blue_llm" or _is_blue_llm_url(cfg.base_url))
        and _is_non_blue_provider_key(cfg.api_key)
    )
    if non_blue_key_mismatch:
        key_status = f"SAI NGUỒN KHÓA cho blue_llm (******, độ dài {len(cfg.api_key)} ký tự)"
    else:
        key_status = _mask_api_key(cfg.api_key)
    key_var_display = cfg.api_key_source if cfg.api_key else f"(chưa có — cần {g['primary_env']})"
    auto_tag = " [tự nhận nguồn]" if cfg.auto_detected else ""
    fb_display = ", ".join(fb.provider_name for fb in cfg.fallbacks) if cfg.fallbacks else "(không cấu hình)"

    print("=" * 74)
    print(" Lab 27 · Chẩn đoán kết nối Model AI (harness.runtime.llm_provider)")
    print("=" * 74)
    print(f"  Nguồn hiệu lực      : {g['display_name']}{auto_tag}")
    print(f"  Chế độ giao thức    : {cfg.mode}")
    print(f"  Base URL            : {cfg.base_url}")
    print(f"  Biến khóa đang dùng : {key_var_display}")
    print(f"  Trạng thái API Key  : {key_status}")
    print(f"  Nguồn dự phòng      : {fb_display}")
    print(f"  Model chat rẻ nhất  : {cheapest_chat_model()} (đọc từ harness/runtime/config/models_allowed.json)")
    print(f"  Local Model Aliases : {len(cfg.local_aliases)} ánh xạ")
    print(f"  Trần ngân sách/lượt : ${b['max_cost_usd_per_run']} · {b['max_calls_per_run']} calls/run · {b['max_rpm']} RPM")
    if non_blue_key_mismatch:
        if cfg.api_key.startswith("AIza"):
            mismatch_hint = (
                "Mở .env, đặt LLM_PROVIDER_MODE=gemini và chuyển khóa sang GEMINI_API_KEY=<khóa của bạn> "
                "(xóa khóa Gemini khỏi LLM_API_KEY)."
            )
            key_kind = "Gemini (AIza...)"
        else:
            mismatch_hint = (
                "Mở .env, đặt LLM_PROVIDER_MODE=openrouter và chuyển khóa sang OPENROUTER_API_KEY=<khóa của bạn> "
                "(xóa khóa OpenRouter khỏi LLM_API_KEY)."
            )
            key_kind = "OpenRouter (sk-or-...)"
        print(
            f"\033[91;1m  ⚠ CẢNH BÁO          : Biến {cfg.api_key_source or 'LLM_API_KEY'} đang chứa khóa {key_kind} "
            f"— KHÔNG hợp lệ cho cổng blue-llm. {mismatch_hint}\033[0m"
        )
    elif not cfg.api_key:
        print(f"  Hướng dẫn sửa .env  : {g['fix_hint']}")
    print("-" * 74)
    return 0 if (cfg.api_key and not non_blue_key_mismatch) else 1


if __name__ == "__main__":
    sys.exit(main())
