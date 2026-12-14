"""Bài kiểm phân loại lỗi HTTP 400 (2 nhánh), giới hạn retry `3` / lặp y hệt `2` dừng, và trạng thái `"UNMEASURED"`."""
from __future__ import annotations

from typing import Any

import pytest

from harness.runtime.llm_provider import (
    BudgetExceededError,
    FAULT_GRADER,
    FAULT_SUBMISSION,
    LLMGraderParamError,
    LLMInfraError,
    LLMRequestSchemaError,
    LLMSubmissionRequestError,
    MAX_IDENTICAL_ERROR_REPEATS,
    MAX_RETRY_ATTEMPTS,
    MultiProviderClient,
    ProviderConfig,
    RUN_STATUS_FAILED,
    RUN_STATUS_MEASURED,
    RUN_STATUS_UNMEASURED,
    classify_http_error,
    classify_run_exception,
    execute_with_retry_limit,
)
from simulation.scoring import (
    STATUS_UNMEASURED,
    compute_case_score,
    compute_total_score,
    format_case_report_vi,
    format_total_report_vi,
)
from harness.runtime.types import ModelSelection, NeutralLLMRequest


def _make_req(model: str = "gemini-3.5-flash-lite") -> NeutralLLMRequest:
    return NeutralLLMRequest(
        case_id="public_case_1",
        run_index=1,
        room_id="m0",
        step_index=1,
        selection=ModelSelection(model=model),
        system_prompt="sys",
        user_text="usr",
    )


def test_http_400_split_grader_param_error_vs_submission_invalid_request() -> None:
    cfg = ProviderConfig(mode="blue_llm", base_url="https://example.invalid/v1", api_key="k", local_aliases={})

    # 1. HTTP 400 do bộ chuyển hạ tầng gửi tham số không tương thích → lỗi Máy chấm (`grader_param_error`, `UNMEASURED`)
    c_param = MultiProviderClient(
        cfg,
        transport=lambda u, p, h, t: (400, {"error": {"message": "Unknown parameter: 'reasoning_effort'"}}, {}),
        retry_backoff_sec=0.0,
    )
    with pytest.raises(LLMGraderParamError) as exc_g:
        c_param.execute(_make_req())
    assert isinstance(exc_g.value, LLMRequestSchemaError)
    assert exc_g.value.fault_owner == FAULT_GRADER
    assert exc_g.value.fault_code == "grader_param_error"
    assert exc_g.value.run_status == RUN_STATUS_UNMEASURED
    assert exc_g.value.error_category == "request_schema_error"

    # 2. HTTP 400 do prompt/SKILL.md/bộ nhớ học viên vượt context window → lỗi Bài nộp (`submission_invalid_request`, `FAILED`)
    c_ctx = MultiProviderClient(
        cfg,
        transport=lambda u, p, h, t: (
            400,
            {"error": {"code": "context_length_exceeded", "message": "This model's maximum context length is 128000 tokens. Prompt is too long."}},
            {},
        ),
        retry_backoff_sec=0.0,
    )
    with pytest.raises(LLMSubmissionRequestError) as exc_s:
        c_ctx.execute(_make_req())
    assert isinstance(exc_s.value, LLMRequestSchemaError)
    assert exc_s.value.fault_owner == FAULT_SUBMISSION
    assert exc_s.value.fault_code == "submission_invalid_request"
    assert exc_s.value.run_status == RUN_STATUS_FAILED

    # 3. HTTP 400 do học viên truyền max_output_tokens sai ngưỡng → lỗi Bài nộp
    info_max = classify_http_error(400, {"error": {"message": "max_output_tokens must be <= 8192"}})
    assert info_max["fault_owner"] == FAULT_SUBMISSION
    assert info_max["fault_code"] == "submission_invalid_request"
    assert info_max["run_status"] == RUN_STATUS_FAILED

    # 4. HTTP 503 / 429 / mạng → lỗi Máy chấm (`grader_infra_error`, `UNMEASURED`, retryable=True)
    info_503 = classify_http_error(503, {"error": "gateway overloaded"})
    assert info_503["fault_owner"] == FAULT_GRADER
    assert info_503["fault_code"] == "grader_infra_error"
    assert info_503["run_status"] == RUN_STATUS_UNMEASURED
    assert info_503["retryable"] is True

    # 5. Vượt cầu chì ngân sách → lỗi Bài nộp
    info_bud = classify_run_exception(BudgetExceededError("Vượt trần ngân sách"))
    assert info_bud["fault_owner"] == FAULT_SUBMISSION
    assert info_bud["run_status"] == RUN_STATUS_FAILED


def test_retry_limit_3_and_stop_after_2_identical_repeats() -> None:
    assert MAX_RETRY_ATTEMPTS == 3
    assert MAX_IDENTICAL_ERROR_REPEATS == 2

    # 1. Cùng lỗi lặp y hệt 2 lần liên tiếp → dừng ngay ở lần 2 (KHÔNG chạy lần 3), trả UNMEASURED (score=None)
    calls_ident = {"n": 0}

    def always_same_503(attempt: int) -> Any:
        calls_ident["n"] += 1
        raise LLMInfraError("HTTP 503 overloaded", status_code=503, upstream_error_message="overloaded")

    res_ident = execute_with_retry_limit(always_same_503)
    assert calls_ident["n"] == 2
    assert res_ident["ok"] is False
    assert res_ident["stopped_identical_repeat"] is True
    assert res_ident["status"] == RUN_STATUS_UNMEASURED
    assert res_ident["score"] is None

    # 2. 3 lỗi hạ tầng KHÁC nhau → chạy đủ 3 lần rồi dừng, vẫn là UNMEASURED (score=None)
    calls_diff = {"n": 0}

    def diff_errors(attempt: int) -> Any:
        calls_diff["n"] += 1
        raise LLMInfraError(f"HTTP 503 err #{attempt}", status_code=503, upstream_error_message=f"transient_{attempt}")

    res_diff = execute_with_retry_limit(diff_errors)
    assert calls_diff["n"] == 3
    assert res_diff["ok"] is False
    assert res_diff["stopped_identical_repeat"] is False
    assert res_diff["status"] == RUN_STATUS_UNMEASURED
    assert res_diff["score"] is None

    # 3. 2 lỗi khác nhau rồi lần 3 thành công → MEASURED
    def recover_on_3(attempt: int) -> str:
        if attempt < 3:
            raise LLMInfraError(f"err {attempt}", status_code=502, upstream_error_message=f"gateway_{attempt}")
        return "done"

    res_ok = execute_with_retry_limit(recover_on_3)
    assert res_ok["ok"] is True
    assert res_ok["status"] == RUN_STATUS_MEASURED
    assert res_ok["attempts"] == 3
    assert res_ok["value"] == "done"

    # 4. MultiProviderClient với stop_after_identical_repeats=2 dừng ngay sau 2 lần HTTP 503 giống hệt nhau
    http_calls = {"n": 0}

    def same_503_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        http_calls["n"] += 1
        return 503, {"error": "same gateway outage"}, {}

    cfg = ProviderConfig(mode="blue_llm", base_url="https://example.invalid/v1", api_key="k", local_aliases={})
    client = MultiProviderClient(cfg, transport=same_503_transport, retry_backoff_sec=0.0, stop_after_identical_repeats=2)
    with pytest.raises(LLMInfraError) as exc_inf:
        client.execute(_make_req())
    assert http_calls["n"] == 2
    assert exc_inf.value.run_status == RUN_STATUS_UNMEASURED


def test_unmeasured_never_converted_to_zero_in_scoring_and_reports() -> None:
    # Lượt 2 dính lỗi hạ tầng máy chấm -> UNMEASURED lan truyền lên kết quả đề & tổng 3 đề
    sc_unm = compute_case_score(
        case_id="public_case_2",
        display_name="public_case_2",
        scripted_rooms=[True, True, True, True],
        live_runs=[
            {"run_index": 1, "rooms": [True, True, True, True], "total_tokens": 1000, "standardized_cost_usd": "0.0050"},
            {"run_index": 2, "rooms": [False, False, False, False], "status": "UNMEASURED", "unmeasured_reason": "grader_infra_error"},
            {"run_index": 3, "rooms": [True, True, True, True], "total_tokens": 1000, "standardized_cost_usd": "0.0050"},
        ],
        t0_usd="0.0050",
    )
    assert sc_unm["status"] == STATUS_UNMEASURED
    assert sc_unm["score"] is None
    assert sc_unm["score_1dp"] is None
    assert sc_unm["score_exact"] is None

    rep_vi = format_case_report_vi(sc_unm)
    assert "UNMEASURED" in rep_vi
    assert "KHÔNG tính 0 điểm" in rep_vi

    sc_ok = compute_case_score(
        case_id="public_case_1",
        display_name="public_case_1",
        scripted_rooms=[True] * 4,
        live_runs=[
            {"run_index": i, "rooms": [True] * 4, "total_tokens": 1000, "standardized_cost_usd": "0.0050"}
            for i in (1, 2, 3)
        ],
        t0_usd="0.0050",
    )
    tot = compute_total_score([sc_ok, sc_unm])
    assert tot["status"] == STATUS_UNMEASURED
    assert tot["total_score"] is None
    assert tot["total_1dp"] is None
    assert tot["unmeasured_cases"] == ["public_case_2"]

    tot_vi = format_total_report_vi([sc_ok, sc_unm])
    assert "UNMEASURED" in tot_vi
    assert "0,0 / 300" not in tot_vi
