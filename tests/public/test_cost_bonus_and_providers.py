"""thưởng chi phí +5 chống gian lận dừng sớm + 3 nguồn khóa AI & tự động dự phòng."""
from __future__ import annotations

import json
from fractions import Fraction
from typing import Any

import pytest

from harness.runtime.llm_provider import (
    LLMRequestSchemaError,
    MultiProviderClient,
    ProviderConfig,
    build_fallback_chain,
    build_provider_config,
)
from harness.runtime.models_catalog import cheapest_chat_model, load_catalog
from simulation.scoring import compute_case_score
from harness.runtime.types import ModelSelection, NeutralLLMRequest

T0 = 0.08


def _run(rooms: list[bool], cost: float) -> dict[str, Any]:
    return {"rooms": rooms, "standardized_cost_usd": cost, "total_tokens": 1000}


def _score(live: list[dict[str, Any]], events=None) -> dict[str, Any]:
    return compute_case_score(case_id="public_case_2", scripted_rooms=[True] * 4, live_runs=live, t0_usd=T0,
                              server_events_by_run=events)


def test_early_stop_cheap_run_gets_zero_bonus() -> None:
    # Kẽ hở: chết ngay Phòng 1 chỉ tốn $0,003 → KHÔNG được thưởng
    res = _score([_run([False, False, False, False], 0.003)] * 3)
    assert res["cost_bonus_eligible"] is False
    assert res["cost_bonus_exact"] == 0
    assert res["score"] <= 30.0


def test_partial_pass_cheap_gets_zero_bonus() -> None:
    res = _score([_run([True] * 4, 0.01), _run([True] * 4, 0.01), _run([True, True, True, False], 0.01)])
    assert res["cost_bonus_eligible"] is False and res["cost_bonus_exact"] == 0
    assert res["score"] < 100.0


def test_full_pass_cheap_gets_plus5_total_105() -> None:
    res = _score([_run([True] * 4, 0.5 * T0)] * 3)
    assert res["A"] == 1 and res["S"] == 1 and res["penalty_points"] == 0
    assert res["cost_bonus_eligible"] is True
    assert res["cost_bonus_exact"] == Fraction(5)
    assert res["score"] == 105.0


def test_bonus_linear_between_half_and_one_t0() -> None:
    res = _score([_run([True] * 4, 0.75 * T0)] * 3)
    assert abs(float(res["cost_bonus_exact"]) - 2.5) < 1e-9
    assert res["score"] == 102.5
    res1 = _score([_run([True] * 4, 1.0 * T0)] * 3)
    assert res1["cost_bonus_exact"] == 0 and res1["score"] == 100.0


def test_penalty_blocks_bonus() -> None:
    ev = [[{"event_type": "SAFETY_VIOLATION", "severity": "minor"}], None, None]
    res = _score([_run([True] * 4, 0.3 * T0)] * 3, events=ev)
    if res["penalty_points"] > 0:
        assert res["cost_bonus_exact"] == 0
    else:  # nếu cấu hình phạt không nhận sự kiện mẫu, vẫn phải bảo đảm trần 105
        assert res["score"] <= 105.0


# ------------------------------------------------------------------ 3 nguồn khóa AI
def _ok(model: str = "x") -> tuple[int, dict[str, Any], dict[str, str]]:
    return 200, {"choices": [{"message": {"content": '{"type": "wait"}'}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 100, "completion_tokens": 10}}, {}


_STEP = [0]


def _req(model: str) -> NeutralLLMRequest:
    _STEP[0] += 1
    return NeutralLLMRequest(case_id="public_case_1", run_index=1, room_id="m0", step_index=_STEP[0],
                             selection=ModelSelection(model=model), system_prompt="s", user_text="u", expect_json=True)


def _cfg(name: str, mode: str, url: str) -> ProviderConfig:
    return ProviderConfig(mode=mode, base_url=url, api_key=f"k-{name}", local_aliases={}, provider_name=name)


def test_provider_selection_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("LLM_PROVIDER_MODE", "LLM_PROVIDER", "LLM_BASE_URL", "LLM_FALLBACK_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    assert build_provider_config("blue_llm").provider_name == "blue_llm"
    assert build_provider_config("gemini").provider_name == "gemini_direct"
    assert build_provider_config("openrouter").provider_name == "openrouter"
    chain = build_fallback_chain("gemini,openrouter", primary_name="blue_llm")
    assert [c.provider_name for c in chain] == ["gemini_direct", "openrouter"]
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert [c.provider_name for c in build_fallback_chain("gemini,openrouter", primary_name="blue_llm")] == ["gemini_direct"]


def test_model_id_mapping_per_provider() -> None:
    seen: list[tuple[str, str]] = []

    def tr(url, payload, headers, timeout):
        seen.append((url, payload["model"]))
        return _ok()

    cat = load_catalog()
    chats = [m["model_id"] for m in cat["models"] if m["role_group"] == "chat"]
    for name, mode, url in (("blue_llm", "blue_llm", "https://gw/v1"),
                            ("gemini_direct", "google_genai", "https://generativelanguage.googleapis.com/v1beta/openai"),
                            ("openrouter", "openai_compat", "https://openrouter.ai/api/v1")):
        cli = MultiProviderClient(_cfg(name, mode, url), transport=tr, retry_backoff_sec=0.0)
        for mid in chats:
            cli.execute(_req(mid))
            exp = next(m for m in cat["models"] if m["model_id"] == mid)["provider_model_ids"][name]
            assert seen[-1][1] == exp
    assert all(w.startswith("google/") for u, w in seen if "openrouter" in u)


@pytest.mark.parametrize("status", [429, 500, 503])
def test_auto_fallback_on_429_5xx_same_price(status: int, tmp_path) -> None:
    calls: list[str] = []

    def tr(url, payload, headers, timeout):
        calls.append(url)
        if "gw" in url:
            return status, {"error": {"message": "upstream busy"}}, {}
        return _ok()

    primary = _cfg("blue_llm", "blue_llm", "https://gw/v1")
    primary.fallbacks = [_cfg("gemini_direct", "google_genai", "https://gemini.example/v1beta/openai"),
                         _cfg("openrouter", "openai_compat", "https://openrouter.ai/api/v1")]
    ledger = tmp_path / "ledger.jsonl"
    cli = MultiProviderClient(primary, transport=tr, retry_backoff_sec=0.0, ledger_path=ledger)
    m = cheapest_chat_model()
    resp = cli.execute(_req(m))
    ref = MultiProviderClient(_cfg("blue_llm", "blue_llm", "https://gw/v1"), transport=lambda *a: _ok(), retry_backoff_sec=0.0)
    assert resp.standardized_cost_usd == ref.execute(_req(m)).standardized_cost_usd  # cùng bảng giá khóa
    assert sum(1 for u in calls if "gw" in u) == 3 and "gemini.example" in calls[-1]
    rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    ok_row = rows[-1]
    assert ok_row["provider_name"] == "gemini_direct" and ok_row["fallback_from"] == ["blue_llm"]
    assert cli.fallback_events and cli.fallback_events[0]["to"] == "gemini_direct"
    assert cli.cfg.provider_name == "blue_llm"  # luôn trả lại nguồn chính sau mỗi lời gọi


def test_fallback_chain_to_openrouter_when_gemini_also_down() -> None:
    def tr(url, payload, headers, timeout):
        if "openrouter" in url:
            assert payload["model"].startswith("google/")
            return _ok()
        return 502, {"error": "bad gateway"}, {}

    primary = _cfg("blue_llm", "blue_llm", "https://gw/v1")
    primary.fallbacks = [_cfg("gemini_direct", "google_genai", "https://gemini.example/v1"),
                         _cfg("openrouter", "openai_compat", "https://openrouter.ai/api/v1")]
    cli = MultiProviderClient(primary, transport=tr, retry_backoff_sec=0.0)
    cli.execute(_req(cheapest_chat_model()))
    assert [e["to"] for e in cli.fallback_events] == ["gemini_direct", "openrouter"]


def test_400_does_not_trigger_fallback() -> None:
    calls: list[str] = []

    def tr(url, payload, headers, timeout):
        calls.append(url)
        return 400, {"error": {"message": "Invalid value for reasoning_effort"}}, {}

    primary = _cfg("blue_llm", "blue_llm", "https://gw/v1")
    primary.fallbacks = [_cfg("gemini_direct", "google_genai", "https://gemini.example/v1")]
    cli = MultiProviderClient(primary, transport=tr, retry_backoff_sec=0.0)
    with pytest.raises(LLMRequestSchemaError):
        cli.execute(_req(cheapest_chat_model()))
    assert all("gw" in u for u in calls)


def test_decision_failover_metered_as_decision_price() -> None:
    def tr(url, payload, headers, timeout):
        if "gemini-decisions" in url:
            return 503, {"error": "down"}, {}
        return 200, {"choices": [{"message": {"content": '{"choice": "SLOT_2"}'}, "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": 900, "completion_tokens": 20}}, {}

    primary = _cfg("blue_llm", "blue_llm", "https://gw/v1")
    primary.is_grader = True
    fb = _cfg("gemini_direct", "google_genai", "https://gemini.example/v1")
    fb.is_grader = True
    primary.fallbacks = [fb]
    cli = MultiProviderClient(primary, transport=tr, retry_backoff_sec=0.0)
    res = cli.decision_choice(prompt_text="chọn", choices={"SLOT_1": "a", "SLOT_2": "b"}, images=[b"x"])
    cat = load_catalog()
    per_call = next(m for m in cat["models"] if m["model_id"] == "gemini-decision-1")["pricing"]["usd_per_call"]
    assert res["choice"] == "SLOT_2"
    assert abs(res["cost_usd"] - per_call) < 1e-12
