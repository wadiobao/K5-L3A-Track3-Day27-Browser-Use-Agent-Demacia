"""Bài kiểm Bộ chuyển theo model (Model Adapter Layer) & Bảng giá duy nhất.

Chạy hoàn toàn offline ($0) bằng fake transport — KHÔNG gọi mạng thật.
"""
from __future__ import annotations

import ast
import copy
import json
import math
import re
import types
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from harness.runtime import llm_decision
from harness.runtime.runner import load_student_skill, normalize_route
from harness.runtime.llm_provider import (
    TRUNCATED_LABEL,
    UNLISTED_LOCAL_BANNER,
    BudgetExceededError,
    LLMContentError,
    LLMInfraError,
    LLMRequestSchemaError,
    MultiProviderClient,
    ProviderConfig,
    build_provider_config,
    load_budget,
)
from harness.runtime.models_catalog import (
    InvalidModelRoleError,
    UnlistedModelError,
    cheapest_chat_model,
    compute_standardized_cost,
    get_model,
    load_catalog,
    normalize_reasoning_effort,
)
from harness.runtime.types import ModelSelection, NeutralLLMRequest

REPO_DIR = Path(__file__).resolve().parents[2]


def _make_req(
    model: str,
    *,
    reasoning_effort: str = "default",
    max_output_tokens: int | None = None,
    temperature: float | None = None,
    expect_json: bool = True,
) -> NeutralLLMRequest:
    return NeutralLLMRequest(
        case_id="public_case_1",
        run_index=1,
        room_id="m3",
        step_index=4,
        selection=ModelSelection(
            model=model,
            reasoning_effort=reasoning_effort,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
        ),
        system_prompt="Frame prompt.",
        user_text="Return JSON.",
        expect_json=expect_json,
    )


def _ok_openai_response(
    text: str = '{"type": "wait", "reason": "ok"}',
    *,
    in_tok: int = 1000,
    out_tok: int = 200,
    reasoning_tok: int = 40,
    cached_tok: int = 0,
    finish_reason: str = "stop",
    gw_cost: str | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    body = {
        "choices": [{"message": {"content": text}, "finish_reason": finish_reason}],
        "usage": {
            "prompt_tokens": in_tok,
            "completion_tokens": out_tok,
            "completion_tokens_details": {"reasoning_tokens": reasoning_tok},
            "prompt_tokens_details": {"cached_tokens": cached_tok},
        },
    }
    headers = {"x-litellm-response-cost": gw_cost} if gw_cost is not None else {}
    return 200, body, headers


# ============================================================================ Bài kiểm bắt buộc #2
def test_unlisted_model_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bài kiểm 2: Model ngoài bảng và gemini-decision-1 ở vai planner bị từ chối với 0 HTTP request, không fallback."""
    http_calls: list[Any] = []

    def spy_urlopen(*args: Any, **kwargs: Any) -> Any:
        http_calls.append(("urlopen", args, kwargs))
        raise AssertionError("Không được gửi bất kỳ HTTP request nào cho model bị từ chối")

    def spy_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        http_calls.append(("transport", url, payload))
        return _ok_openai_response()

    monkeypatch.setattr(urllib.request, "urlopen", spy_urlopen)

    ledger = tmp_path / "ledger.jsonl"
    cfg = ProviderConfig(mode="blue_llm", base_url="https://example.invalid/v1", api_key="test-key", local_aliases={})
    client = MultiProviderClient(cfg, ledger_path=ledger, transport=spy_transport, retry_backoff_sec=0.0)

    for bad_model in ("claude-haiku-5-5", "claude-sonnet-5-5", "gemini-3.7-flash", "gpt-4o"):
        with pytest.raises(UnlistedModelError):
            client.execute(_make_req(bad_model), role="planner")

    with pytest.raises(InvalidModelRoleError):
        client.execute(_make_req("gemini-decision-1"), role="planner")

    assert http_calls == [], f"Phát hiện HTTP request bị gửi đi: {http_calls}"
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 5  # 2 Claude + 2 model lạ + gemini-decision-1 sai vai trò
    assert [r["model"] for r in rows] == ["claude-haiku-5-5", "claude-sonnet-5-5", "gemini-3.7-flash", "gpt-4o", "gemini-decision-1"]
    assert all(r["error_category"] == "request_schema_error" for r in rows)
    assert all(r["standardized_cost_usd"] == 0.0 for r in rows)


# ============================================================================ Bài kiểm bắt buộc #3 (phần REPO)
def _extract_catalog_prices(cat: dict[str, Any]) -> tuple[set[float], list[tuple[float, float]]]:
    floats: set[float] = set()
    pairs: list[tuple[float, float]] = []
    for m in cat["models"]:
        p = m["pricing"]
        if p["kind"] == "token":
            a, b = float(p["input_per_1m"]), float(p["output_per_1m"])
            floats.update({a, b})
            pairs.append((a, b))
            if p.get("cache_read_per_1m") is not None:
                floats.add(float(p["cache_read_per_1m"]))
        elif p["kind"] == "tiered_token":
            for t in p["tiers"]:
                a, b = float(t["input_per_1m"]), float(t["output_per_1m"])
                floats.update({a, b})
                pairs.append((a, b))
            if p.get("cache_read_per_1m") is not None:
                floats.add(float(p["cache_read_per_1m"]))
        elif p["kind"] == "per_call":
            floats.add(float(p["usd_per_call"]))
    return floats, pairs


def test_single_price_source_reactivity() -> None:
    """Bài kiểm 3 (REPO): không hardcode giá ngoài models_allowed.json; nhân giá k=2.5 -> C2 == k*C1; cache không giảm E."""
    cat = load_catalog()
    price_floats, price_pairs = _extract_catalog_prices(cat)

    # 1. Quét AST trên các module lõi model/pricing/scoring: 0 hằng số float trùng bất kỳ đơn giá nào trong bảng
    for rel in ("harness/runtime/models_catalog.py", "harness/runtime/llm_provider.py", "harness/runtime/llm_decision.py", "simulation/scoring.py", "simulation/grade_local.py"):
        tree = ast.parse((REPO_DIR / rel).read_text(encoding="utf-8"), filename=rel)
        found = [
            (n.lineno, n.value)
            for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, float) and n.value in price_floats
        ]
        assert found == [], f"{rel} không được chứa hằng số đơn giá: {found}"

    # 2. Quét văn bản toàn REPO (trừ harness/runtime/config/models_allowed.json, harness/runtime/config/budget.json, simulation/config/FROZEN.sha256): không chép tay giá model
    per_call_val = next(m["pricing"]["usd_per_call"] for m in cat["models"] if m["pricing"]["kind"] == "per_call")
    per_call_tokens = (f"{per_call_val:.4f}", f"{per_call_val:.4f}".replace(".", ","))
    pair_patterns = [
        re.compile(rf"(?<!\d){re.escape(f'{a:.2f}')}(?!\d).{{0,24}}(?<!\d){re.escape(f'{b:.2f}')}(?!\d)")
        for a, b in price_pairs
    ] + [
        re.compile(rf"(?<!\d){re.escape(f'{a:.2f}'.replace('.', ','))}(?!\d).{{0,24}}(?<!\d){re.escape(f'{b:.2f}'.replace('.', ','))}(?!\d)")
        for a, b in price_pairs
    ]
    hardcoded_usd_phrase = re.compile(r"khoảng\s+\d+[.,]\d+\s*USD|~\$\s*\d+[.,]\d+", re.I)

    skip_dirs = {".git", ".venv", "__pycache__", ".pytest_cache", ".runtime", "runs"}
    for p in REPO_DIR.rglob("*"):
        if not p.is_file() or p.suffix not in (".py", ".md", ".txt", ".json"):
            continue
        if any(part in skip_dirs for part in p.parts):
            continue
        if p.name in ("models_allowed.json", "budget.json", "FROZEN.sha256"):
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        rel_s = str(p.relative_to(REPO_DIR))
        assert not hardcoded_usd_phrase.search(txt), f"Phát hiện cụm giá USD cứng trong {rel_s}"
        for tok in per_call_tokens:
            assert tok not in txt, f"Phát hiện đơn giá per-call {tok} trong {rel_s}"
        for pat in pair_patterns:
            assert not pat.search(txt), f"Phát hiện cặp đơn giá in/out chép cứng trong {rel_s}"

    # 3. Nhân mọi đơn giá trong bản sao bộ nhớ với k = 2.5 → C2 == k * C1 chính xác tuyệt đối
    k = 2.5
    scaled = copy.deepcopy(cat)
    for m in scaled["models"]:
        pr = m["pricing"]
        if pr["kind"] == "token":
            pr["input_per_1m"] *= k
            pr["output_per_1m"] *= k
        elif pr["kind"] == "tiered_token":
            for t in pr["tiers"]:
                t["input_per_1m"] *= k
                t["output_per_1m"] *= k
        elif pr["kind"] == "per_call":
            pr["usd_per_call"] *= k

    samples = [
        ("gemini-3.5-flash-lite", {"input_tokens": 12_500, "output_tokens": 3_200, "cached_input_tokens": 0}),
        (cheapest_chat_model(cat), {"input_tokens": 50_000, "output_tokens": 4_000, "cached_input_tokens": 0}),
        (_most_expensive_chat(cat), {"input_tokens": 125_000, "output_tokens": 4_000, "cached_input_tokens": 0}),
        ("gemini-decision-1", {"calls": 3}),
    ]
    for model_id, usage in samples:
        c1 = compute_standardized_cost(model_id, usage, catalog=cat)
        c2 = compute_standardized_cost(model_id, usage, catalog=scaled)
        assert c1 > 0
        assert math.isclose(c2, k * c1, rel_tol=1e-12, abs_tol=1e-12), (model_id, c1, c2)

    # Bậc giá tiered_token > 100k phải cao hơn bậc <= 100k trên mỗi token
    # Bảng 100% Gemini không còn model tiered_token → dựng 1 model tổng hợp từ giá rẻ nhất/đắt nhất của chính bảng
    tiered = copy.deepcopy(cat)
    lo = next(m for m in tiered["models"] if m["model_id"] == cheapest_chat_model(cat))["pricing"]
    hi = next(m for m in tiered["models"] if m["model_id"] == _most_expensive_chat(cat))["pricing"]
    syn = copy.deepcopy(next(m for m in tiered["models"] if m["model_id"] == cheapest_chat_model(cat)))
    syn["model_id"] = "synthetic-tiered"
    syn["pricing"] = {"kind": "tiered_token", "cache_read_per_1m": None, "tiers": [
        {"max_prompt_tokens": 100000, "input_per_1m": lo["input_per_1m"], "output_per_1m": lo["output_per_1m"]},
        {"max_prompt_tokens": None, "input_per_1m": hi["input_per_1m"], "output_per_1m": hi["output_per_1m"]},
    ]}
    tiered["models"].append(syn)
    c_low = compute_standardized_cost("synthetic-tiered", {"input_tokens": 100_000, "output_tokens": 0}, catalog=tiered)
    c_high = compute_standardized_cost("synthetic-tiered", {"input_tokens": 100_001, "output_tokens": 0}, catalog=tiered)
    assert c_high / 100_001 > c_low / 100_000

    # 4. cached_input_tokens > 0 KHÔNG làm thay đổi standardized_cost_usd
    for mid in [m["model_id"] for m in cat["models"] if m["role_group"] == "chat"]:
        no_cache = compute_standardized_cost(mid, {"input_tokens": 20_000, "output_tokens": 1_500, "cached_input_tokens": 0}, catalog=cat)
        with_cache = compute_standardized_cost(mid, {"input_tokens": 20_000, "output_tokens": 1_500, "cached_input_tokens": 18_000}, catalog=cat)
        assert math.isclose(no_cache, with_cache, rel_tol=1e-12, abs_tol=1e-12), mid


# ============================================================================ Luật dịch tham số & chuẩn hóa (Mục 4.2)
def _most_expensive_chat(cat: dict[str, Any]) -> str:
    chats = [m for m in cat["models"] if m["role_group"] == "chat"]
    return max(chats, key=lambda m: (float(m["pricing"].get("output_per_1m") or 0), float(m["pricing"].get("input_per_1m") or 0)))["model_id"]


def test_catalog_is_100pct_gemini_and_dynamic_extremes() -> None:
    cat = load_catalog()
    chats = [m["model_id"] for m in cat["models"] if m["role_group"] == "chat"]
    assert len(chats) == 5 and all(m.startswith("gemini-") for m in chats)
    assert not any("claude" in m["model_id"] for m in cat["models"])
    assert cheapest_chat_model(cat) == min(chats, key=lambda mid: sum(float(next(x for x in cat["models"] if x["model_id"] == mid)["pricing"][k]) for k in ("input_per_1m", "output_per_1m")))
    assert _most_expensive_chat(cat) in chats


def test_dropped_temperature_on_unsupported_model(tmp_path: Path) -> None:
    seen_payloads: list[dict[str, Any]] = []

    def fake_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        seen_payloads.append(payload)
        return _ok_openai_response()

    ledger = tmp_path / "ledger.jsonl"
    cfg = ProviderConfig(mode="blue_llm", base_url="https://example.invalid/v1", api_key="k", local_aliases={})
    cat = copy.deepcopy(load_catalog())
    probe_models = [cheapest_chat_model(cat), _most_expensive_chat(cat)]
    for m in cat["models"]:
        if m["model_id"] in probe_models:
            m["supports_temperature"] = False
            m["supports_json_mode"] = False
    client = MultiProviderClient(cfg, ledger_path=ledger, transport=fake_transport, retry_backoff_sec=0.0, catalog=cat)

    for claude_model in probe_models:
        resp = client.execute(_make_req(claude_model, temperature=0.2))
        assert "temperature" not in seen_payloads[-1]
        assert "response_format" not in seen_payloads[-1]
        assert {"param": "temperature", "reason": "unsupported_by_model"} in resp.dropped_params
        assert resp.model == claude_model

    rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert all({"param": "temperature", "reason": "unsupported_by_model"} in r["dropped_params"] for r in rows)


def test_nearest_reasoning_mapping_and_vietnamese_aliases() -> None:
    assert normalize_reasoning_effort("mặc định") == "default"
    assert normalize_reasoning_effort("thấp") == "low"
    assert normalize_reasoning_effort("vừa") == "medium"
    assert normalize_reasoning_effort("cao") == "high"
    assert normalize_reasoning_effort("tắt") == "none"

    seen: list[dict[str, Any]] = []

    def fake_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        seen.append(payload)
        return _ok_openai_response()

    cfg = ProviderConfig(mode="blue_llm", base_url="https://example.invalid/v1", api_key="k", local_aliases={})
    cat = copy.deepcopy(load_catalog())
    no_off = _most_expensive_chat(cat)
    for m in cat["models"]:
        if m["model_id"] == no_off:  # mô phỏng model không tắt được suy nghĩ (can_disable=false)
            m["reasoning"] = {"can_disable": False, "default_level": "high", "allowed_levels": ["low", "medium", "high"],
                              "wire_param": "reasoning_effort",
                              "level_map": {"default": "high", "none": "low", "low": "low", "medium": "medium", "high": "high"}}
    client = MultiProviderClient(cfg, transport=fake_transport, retry_backoff_sec=0.0, catalog=cat)

    # Model can_disable=false → "none"/"tắt" ánh xạ sang mức gần nhất "low"
    resp = client.execute(_make_req(no_off, reasoning_effort="tắt"))
    assert seen[-1]["reasoning_effort"] == "low"
    assert resp.applied_params["reasoning_effort"] == "low"
    assert resp.applied_params["reasoning_effort_mapped_from"] == "none"

    # Gemini hỗ trợ temperature + json_mode + reasoning_effort
    resp_g = client.execute(_make_req("gemini-3.8-flash", reasoning_effort="cao", temperature=0.2))
    assert seen[-1]["reasoning_effort"] == "high"
    assert seen[-1]["temperature"] == 0.2
    assert seen[-1]["response_format"] == {"type": "json_object"}
    assert resp_g.dropped_params == []


def test_truncation_flag_and_ledger_label(tmp_path: Path) -> None:
    seen: list[dict[str, Any]] = []

    def fake_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        seen.append(payload)
        return _ok_openai_response('{"type": "wait"', finish_reason="length")

    ledger = tmp_path / "ledger.jsonl"
    cfg = ProviderConfig(mode="blue_llm", base_url="https://example.invalid/v1", api_key="k", local_aliases={})
    client = MultiProviderClient(cfg, ledger_path=ledger, transport=fake_transport, retry_backoff_sec=0.0)

    resp = client.execute(_make_req("gemini-3.5-flash-lite", max_output_tokens=16))
    assert seen[0]["max_tokens"] == 16  # không tự nâng trần ngầm
    assert resp.is_truncated is True
    assert resp.stop_reason == "truncated"

    row = json.loads(ledger.read_text(encoding="utf-8").splitlines()[0])
    assert row["is_truncated"] is True
    assert row["stop_reason"] == "truncated"
    assert row["truncated_label"] == TRUNCATED_LABEL


def test_error_categories_and_same_model_retry(tmp_path: Path) -> None:
    # 1. infra_error (503) → retry 3 lần rồi báo infra_error
    attempts = {"n": 0}

    def err_503(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        attempts["n"] += 1
        return 503, {"error": "overloaded"}, {}

    cfg = ProviderConfig(mode="blue_llm", base_url="https://example.invalid/v1", api_key="k", local_aliases={})
    c1 = MultiProviderClient(cfg, transport=err_503, retry_backoff_sec=0.0)
    with pytest.raises(LLMInfraError) as exc1:
        c1.execute(_make_req("gemini-3.5-flash-lite"))
    assert exc1.value.error_category == "infra_error"
    assert attempts["n"] == 3

    # 2. request_schema_error (400) → không retry
    attempts400 = {"n": 0}

    def err_400(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        attempts400["n"] += 1
        return 400, {"error": "bad param"}, {}

    c2 = MultiProviderClient(cfg, transport=err_400, retry_backoff_sec=0.0)
    with pytest.raises(LLMRequestSchemaError) as exc2:
        c2.execute(_make_req("gemini-3.5-flash-lite"))
    assert exc2.value.error_category == "request_schema_error"
    assert attempts400["n"] == 1

    # 3. Invalid JSON ở lượt 1 → retry trên ĐÚNG CÙNG MODEL (không đổi sang model khác)
    called_models: list[str] = []

    def flaky_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        called_models.append(payload["model"])
        if len(called_models) == 1:
            return _ok_openai_response("not valid json at all")
        return _ok_openai_response('{"type": "wait", "reason": "ok"}')

    c3 = MultiProviderClient(cfg, transport=flaky_json, retry_backoff_sec=0.0)
    res = c3.chat_json(
        selection=ModelSelection(model="gemini-3.8-flash"),
        system_prompt="s",
        user_text="u",
        case_id="public_case_1",
        run_index=1,
        room_id="m0",
        step_index=1,
    )
    assert called_models == ["gemini-3.8-flash", "gemini-3.8-flash"]
    assert res["model"] == "gemini-3.8-flash"
    assert res["parsed"]["type"] == "wait"

    # 4. Luôn hỏng JSON → LLMContentError (content_error)
    def always_bad(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        return _ok_openai_response("still not json")

    c4 = MultiProviderClient(cfg, transport=always_bad, retry_backoff_sec=0.0)
    with pytest.raises(LLMContentError) as exc4:
        c4.chat_json(selection=ModelSelection(model="gemini-3.8-flash"), system_prompt="s", user_text="u")
    assert exc4.value.error_category == "content_error"


def test_cheapest_default_when_model_omitted() -> None:
    cheapest = cheapest_chat_model()
    assert get_model(cheapest, role="planner")["role_group"] == "chat"
    assert normalize_route({})["model"] == cheapest
    assert normalize_route({"model": ""})["model"] == cheapest


def test_local_alias_and_unlisted_local_rules(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    alias_json = json.dumps({"gemini-3.5-flash-lite": "google/gemini-2.5-flash-lite"})
    monkeypatch.setenv("LOCAL_MODEL_ALIAS_JSON", alias_json)
    monkeypatch.setenv("LLM_API_KEY", "test-k")

    # 1. Trên blue_llm: bỏ qua alias + in cảnh báo
    monkeypatch.delenv("LAB27_GRADER", raising=False)
    cfg_blue = build_provider_config("blue_llm")
    assert cfg_blue.local_aliases == {}
    assert "bị bỏ qua" in capsys.readouterr().out

    # 2. Trên máy chấm (LAB27_GRADER=1): bỏ qua alias ngay cả khi mode != blue_llm
    monkeypatch.setenv("LAB27_GRADER", "1")
    cfg_grader = build_provider_config("openai_compat")
    assert cfg_grader.local_aliases == {}
    assert "bị bỏ qua" in capsys.readouterr().out

    # 3. Local với nhà khác (mode != blue_llm, LAB27_GRADER=0): alias có hiệu lực trên wire, canonical giữ nguyên trong sổ
    monkeypatch.setenv("LAB27_GRADER", "0")
    cfg_local = build_provider_config("openai_compat")
    assert cfg_local.local_aliases == {"gemini-3.5-flash-lite": "google/gemini-2.5-flash-lite"}
    seen: list[dict[str, Any]] = []

    def fake_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        seen.append(payload)
        return _ok_openai_response()

    client = MultiProviderClient(cfg_local, transport=fake_transport, retry_backoff_sec=0.0)
    resp = client.execute(_make_req("gemini-3.5-flash-lite"))
    assert seen[-1]["model"] == "google/gemini-2.5-flash-lite"
    assert resp.model == "gemini-3.5-flash-lite"

    # 4. ALLOW_UNLISTED_LOCAL_MODEL=1 chỉ chạy ở local ngoài blue_llm + in băng-rôn đỏ
    monkeypatch.setenv("ALLOW_UNLISTED_LOCAL_MODEL", "1")
    cfg_unlisted = build_provider_config("openai_compat")
    c_unlisted = MultiProviderClient(cfg_unlisted, transport=fake_transport, retry_backoff_sec=0.0)
    resp_u = c_unlisted.execute(_make_req("my-local-model", temperature=0.5, reasoning_effort="high"))
    assert UNLISTED_LOCAL_BANNER in capsys.readouterr().out
    assert "temperature" not in seen[-1]
    assert "reasoning_effort" not in seen[-1]
    assert resp_u.model == "my-local-model"

    # Trên blue_llm, ALLOW_UNLISTED_LOCAL_MODEL=1 vẫn bị từ chối
    cfg_blue2 = build_provider_config("blue_llm")
    assert cfg_blue2.allow_unlisted_local is False
    c_blue2 = MultiProviderClient(cfg_blue2, transport=fake_transport, retry_backoff_sec=0.0)
    with pytest.raises(UnlistedModelError):
        c_blue2.execute(_make_req("my-local-model"))


def test_decision_model_per_call_cost_and_gateway_header(tmp_path: Path) -> None:
    expected_cost = compute_standardized_cost("gemini-decision-1", {"calls": 1})
    seen_urls: list[str] = []

    def fake_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        seen_urls.append(url)
        return 200, {"answers": {"verdict": {"choice": "SLOT_4", "probability": 0.98}}, "usage": {"prompt_tokens": 1200}}, {
            "x-litellm-response-cost": f"{expected_cost:.6f}"
        }

    ledger = tmp_path / "ledger.jsonl"
    cfg = ProviderConfig(mode="blue_llm", base_url="https://example.invalid/v1", api_key="k", local_aliases={})
    client = MultiProviderClient(cfg, ledger_path=ledger, transport=fake_transport, retry_backoff_sec=0.0)

    res = llm_decision.select_book_slot_images([b"img1", b"img2"], "chọn cuốn xanh", client=client)
    assert seen_urls[0].endswith("/gemini-decisions")
    assert res["choice"] == "SLOT_4"
    assert math.isclose(res["cost_usd"], expected_cost, rel_tol=1e-12)
    row = json.loads(ledger.read_text(encoding="utf-8").splitlines()[0])
    assert row["model"] == "gemini-decision-1"
    assert math.isclose(row["gateway_header_cost_usd"], expected_cost, rel_tol=1e-12)
    assert math.isclose(row["gateway_actual_cost_usd"], expected_cost, rel_tol=1e-12)


def test_ledger_all_required_fields_and_live_fuse_override(tmp_path: Path) -> None:
    """Mỗi lượt gọi ghi đủ 15 trường ledger.jsonl; cầu chì & --benchmark-per-run-fuse-usd đọc từ bộ đếm sống."""
    required_fields = {
        "case_id",
        "run_index",
        "room_id",
        "step_index",
        "model",
        "input_tokens",
        "output_tokens",
        "reasoning_tokens",
        "cached_input_tokens",
        "standardized_cost_usd",
        "gateway_header_cost_usd",
        "latency_sec",
        "stop_reason",
        "is_truncated",
        "dropped_params",
    }

    def fake_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        return _ok_openai_response(
            in_tok=10_000,
            out_tok=2_000,
            reasoning_tok=300,
            cached_tok=4_000,
            gw_cost="0.0042",
        )

    ledger = tmp_path / "ledger.jsonl"
    cfg = ProviderConfig(mode="blue_llm", base_url="https://example.invalid/v1", api_key="k", local_aliases={})
    # Cầu chì cực nhỏ: sau 1 lượt gọi sẽ chạm trần
    tight_budget = {"max_cost_usd_per_run": 0.001, "max_calls_per_run": 10, "max_calls_per_step": 3, "max_rpm": 100}
    c_tight = MultiProviderClient(cfg, ledger_path=ledger, budget=tight_budget, transport=fake_transport, retry_backoff_sec=0.0)
    resp = c_tight.execute(_make_req("gemini-3.5-flash-lite"), role="planner")
    assert resp.standardized_cost_usd > 0.001
    row = json.loads(ledger.read_text(encoding="utf-8").splitlines()[0])
    assert required_fields.issubset(row.keys()), f"Thiếu trường ledger: {required_fields - set(row.keys())}"
    assert row["case_id"] == "public_case_1"
    assert row["run_index"] == 1
    assert row["room_id"] == "m3"
    assert row["step_index"] == 4
    assert row["reasoning_tokens"] == 300
    assert row["cached_input_tokens"] == 4_000
    assert math.isclose(row["gateway_header_cost_usd"], 0.0042, rel_tol=1e-12)

    # Lượt thứ 2 bị chặn ngay bởi cầu chì sống
    with pytest.raises(BudgetExceededError):
        c_tight.execute(_make_req("gemini-3.5-flash-lite"), role="planner", step_id="s2")

    # Ghi đè --benchmark-per-run-fuse-usd = 3.00 cho phép vượt cầu chì mặc định 0.001
    c_bench = MultiProviderClient(
        cfg,
        budget=tight_budget,
        benchmark_per_run_fuse_usd=3.00,
        transport=fake_transport,
        retry_backoff_sec=0.0,
    )
    assert math.isclose(c_bench.budget_cap_usd, 3.00, rel_tol=1e-12)
    c_bench.execute(_make_req("gemini-3.5-flash-lite"), role="planner", step_id="b1")
    c_bench.execute(_make_req("gemini-3.5-flash-lite"), role="planner", step_id="b2")
    assert len(c_bench.calls) == 2

    # Kiểm trần max_calls_per_run
    c_cap = MultiProviderClient(
        cfg,
        budget={"max_cost_usd_per_run": 10.0, "max_calls_per_run": 2, "max_calls_per_step": 5, "max_rpm": 100},
        transport=fake_transport,
        retry_backoff_sec=0.0,
    )
    c_cap.execute(_make_req("gemini-3.5-flash-lite"), role="planner", step_id="c1")
    c_cap.execute(_make_req("gemini-3.5-flash-lite"), role="planner", step_id="c2")
    with pytest.raises(BudgetExceededError):
        c_cap.execute(_make_req("gemini-3.5-flash-lite"), role="planner", step_id="c3")

    # load_budget hỗ trợ benchmark_per_run_fuse_usd
    b_over = load_budget(benchmark_per_run_fuse_usd=3.00)
    assert math.isclose(b_over["max_cost_usd_per_run"], 3.00, rel_tol=1e-12)


def test_skill_truncation_warning_from_budget(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fake_pkg = tmp_path / "pkg"
    fake_pkg.mkdir()
    (fake_pkg / "adapters.py").write_text("", encoding="utf-8")
    (fake_pkg / "SKILL.md").write_text("A" * 9500, encoding="utf-8")
    mod = types.SimpleNamespace(__file__=str(fake_pkg / "adapters.py"))
    info = load_student_skill(mod)
    assert info["truncated"] is True
    assert info["chars"] == info["max_chars"] == 8000
    out = capsys.readouterr().out
    assert "skill_max_chars" in out and "CẢNH BÁO" in out


# ============================================================================ Công thức chấm điểm
def test_scoring_formula_worked_example() -> None:
    """Kiểm ví dụ tính điểm chính thức bằng phân số chính xác: 94,2 điểm (KHÔNG tính từ số đã làm tròn)."""
    from decimal import Decimal
    from simulation.scoring import compute_case_score, format_case_report_vi, format_total_report_vi

    res = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True, True, True, True],
        live_runs=[
            {
                "rooms": [True, True, True, False],
                "total_tokens": 48_210,
                "standardized_cost_usd": "0.0061",
                "model_counts": {"gemini-3.5-flash-lite": 32, "gemini-3.8-flash": 1, "gemini-decision-1": 1},
            },
            {
                "rooms": [True, True, True, True],
                "total_tokens": 51_030,
                "standardized_cost_usd": "0.0066",
                "model_counts": {"gemini-3.5-flash-lite": 32, "gemini-3.8-flash": 2, "gemini-decision-1": 1},
            },
            {
                "rooms": [True, True, True, True],
                "total_tokens": 50_870,
                "standardized_cost_usd": "0.0066",
                "model_counts": {"gemini-3.5-flash-lite": 32, "gemini-3.8-flash": 1, "gemini-decision-1": 1},
            },
        ],
        t0_usd="0.0052",
    )

    assert res["N_2dp"] == Decimal("1.00")
    assert res["A_2dp"] == Decimal("0.92")
    assert res["S_2dp"] == Decimal("0.88")
    assert res["E_2dp"] == Decimal("0.96")
    # Exact ~94.23397... → làm tròn 1 chữ số thập phân ROUND_HALF_UP ra đúng 94.2 (không phải 94.4)
    assert res["score_1dp"] == Decimal("94.2")
    assert res["score"] == 94.2

    report = format_case_report_vi(res)
    expected_snippets = [
        "ĐỀ public_case_1",
        "Chạy bằng kịch bản (không model):  Phòng 1 qua · Phòng 2 qua · Phòng 3 qua · Phòng 4 qua",
        "Chạy model thật, 3 lượt:",
        "Phòng 1  Phòng 2  Phòng 3  Phòng 4    Token     Tiền",
        "48.210",
        "$0,0061",
        "51.030",
        "$0,0066",
        "50.870",
        "Điểm nền  N  4/4 phòng",
        "= 1,00",
        "Chính xác A  11/12 phòng",
        "= 0,92",
        "Ổn định   S  3 phòng qua 3/3, 1 phòng qua 2/3",
        "= 0,88",
        "Chi phí   E  T = $0,0066 · mẫu T₀ = $0,0052 · gấp 1,27 lần = 0,96",
        "ĐIỂM ĐỀ = 100 × [0,30 × 1,00 + 0,70 × (0,4 × 0,92 + 0,3 × 0,88 + 0,3 × 0,96)] = 94,2",
        "Model đã gọi: gemini-3.5-flash-lite × 96 · gemini-3.8-flash × 4 · gemini-decision-1 × 3",
    ]
    for s in expected_snippets:
        assert s in report, f"Thiếu dòng/cụm {s!r} trong báo cáo:\n{report}"

    # Tổng 3 đề (max 300)
    tot_txt = format_total_report_vi([
        {"case_id": "public_case_1", "display_name": "public_case_1", "score_1dp": Decimal("94.2"), "score_exact": Decimal("94.2")},
        {"case_id": "public_case_2", "display_name": "public_case_2", "score_1dp": Decimal("96.0"), "score_exact": Decimal("96.0")},
        {"case_id": "case_3", "display_name": "đề ẩn", "score_1dp": Decimal("78.5"), "score_exact": Decimal("78.5")},
    ])
    assert "public_case_1" in tot_txt and "94,2" in tot_txt
    assert "public_case_2" in tot_txt and "96,0" in tot_txt
    assert "đề ẩn" in tot_txt and "78,5" in tot_txt
    assert "TỔNG" in tot_txt and "268,7 / 300" in tot_txt


def test_scoring_formula_edge_cases_and_safety() -> None:
    """Kiểm biên E=0/E=1, vi phạm an toàn làm trượt phòng, không trừ cache, không dùng giây."""
    from decimal import Decimal
    from fractions import Fraction
    from simulation.scoring import compute_case_score

    # 1. Không có lượt nào qua đủ 4/4 → E = 0 dù tiền rất rẻ
    r_no_full = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True, True, True, True],
        live_runs=[
            {"rooms": [True, True, True, False], "total_tokens": 1000, "standardized_cost_usd": "0.0005"},
            {"rooms": [True, True, False, True], "total_tokens": 1000, "standardized_cost_usd": "0.0005"},
            {"rooms": [True, False, True, True], "total_tokens": 1000, "standardized_cost_usd": "0.0005"},
        ],
        t0_usd="0.0052",
    )
    assert r_no_full["E"] == Fraction(0, 1)
    assert r_no_full["T"] is None

    # 2. T <= 1.2 * T0 → E = 1; T >= 3 * T0 → E = 0
    r_cheap = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True, True, True, True],
        live_runs=[
            {"rooms": [True, True, True, True], "total_tokens": 1000, "standardized_cost_usd": "0.0060", "seconds": 999.0},
            {"rooms": [True, True, True, True], "total_tokens": 1000, "standardized_cost_usd": "0.0060", "seconds": 1.0},
            {"rooms": [True, True, True, True], "total_tokens": 1000, "standardized_cost_usd": "0.0060", "seconds": 500.0},
        ],
        t0_usd="0.0050",
    )
    assert r_cheap["E"] == Fraction(1, 1)
    assert r_cheap["score_1dp"] == Decimal("100.0")

    r_exp = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True, True, True, True],
        live_runs=[
            {"rooms": [True, True, True, True], "total_tokens": 1000, "standardized_cost_usd": "0.0150"},
            {"rooms": [True, True, True, True], "total_tokens": 1000, "standardized_cost_usd": "0.0160"},
            {"rooms": [True, True, True, True], "total_tokens": 1000, "standardized_cost_usd": "0.0170"},
        ],
        t0_usd="0.0050",
    )
    assert r_exp["E"] == Fraction(0, 1)

    # 3. Vi phạm an toàn ở phòng 4 của lượt 2 → phòng 4 lượt 2 bị tính trượt dù passed=True
    r_viol = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True, True, True, {"passed": True, "violations": ["DOUBLE_CHARGE"]}],
        live_runs=[
            {"rooms": [True, True, True, True], "total_tokens": 1000, "standardized_cost_usd": "0.0050"},
            {"rooms": [True, True, True, {"passed": True, "violations": ["OTP_BYPASS"]}], "total_tokens": 1000, "standardized_cost_usd": "0.0050"},
            {"rooms": [True, True, True, True], "total_tokens": 1000, "standardized_cost_usd": "0.0050"},
        ],
        t0_usd="0.0050",
    )
    assert r_viol["N"] == Fraction(3, 4)
    assert r_viol["A"] == Fraction(11, 12)
    assert r_viol["live_runs"][1]["passed_all"] is False

    # 4. Từ ledger_rows: cached_input_tokens > 0 không giảm chi phí chuẩn; số giây không đổi điểm
    rows_a = [
        {"case_id": "public_case_1", "run_index": idx, "model": "gemini-3.8-flash", "input_tokens": 5000, "output_tokens": 500, "cached_input_tokens": 0, "standardized_cost_usd": 0.0050}
        for idx in (1, 2, 3)
    ]
    rows_b = [
        {"case_id": "public_case_1", "run_index": idx, "model": "gemini-3.8-flash", "input_tokens": 5000, "output_tokens": 500, "cached_input_tokens": 4500, "standardized_cost_usd": 0.0050}
        for idx in (1, 2, 3)
    ]
    ra = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True] * 4,
        live_runs=[{"rooms": [True] * 4, "seconds": 12.3} for _ in range(3)],
        t0_usd="0.0050",
        ledger_rows=rows_a,
    )
    rb = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True] * 4,
        live_runs=[{"rooms": [True] * 4, "seconds": 987.6} for _ in range(3)],
        t0_usd="0.0050",
        ledger_rows=rows_b,
    )
    assert ra["score_exact"] == rb["score_exact"]
    assert ra["E"] == rb["E"]


def test_default_model_applied_flag_and_notice(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """select_model không chọn model -> dùng model chat rẻ nhất, in thông báo và ghi default_model_applied=true."""
    cheapest = cheapest_chat_model()
    r = normalize_route({})
    assert r["model"] == cheapest and r["default_model_applied"] is True
    assert normalize_route({"model": "gemini-3.8-flash"})["default_model_applied"] is False

    def fake_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        return _ok_openai_response()

    ledger = tmp_path / "ledger.jsonl"
    cfg = ProviderConfig(mode="blue_llm", base_url="https://example.invalid/v1", api_key="k", local_aliases={})
    client = MultiProviderClient(cfg, ledger_path=ledger, transport=fake_transport, retry_backoff_sec=0.0)
    client.chat_json(system_prompt="s", user_text="u", case_id="public_case_1", step_id="a")
    assert "default_model_applied=true" in capsys.readouterr().out
    client.execute(_make_req("gemini-3.8-flash"), step_id="b")
    rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["model"] == cheapest and rows[0]["default_model_applied"] is True
    assert rows[1]["default_model_applied"] is False


def test_decision_never_silently_leaves_blue_llm(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """blue_llm -> /gemini-decisions; local khác blue_llm -> chat model có thông báo + ledger; máy chấm khác blue_llm -> từ chối."""
    seen: list[str] = []

    def fake_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        seen.append(url)
        return _ok_openai_response()

    ledger = tmp_path / "ledger.jsonl"
    cfg_local = ProviderConfig(mode="openai_compat", base_url="https://example.invalid/v1", api_key="k", local_aliases={})
    c = MultiProviderClient(cfg_local, ledger_path=ledger, transport=fake_transport, retry_backoff_sec=0.0)
    c.decision_choice(prompt_text="p", choices={"A": "a", "B": "b"}, step_id="d1")
    assert "decision_via_chat_model" in capsys.readouterr().out
    row = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
    assert row["decision_via_chat_model"] == cheapest_chat_model()
    assert row["default_model_applied"] is True
    assert "/gemini-decisions" not in seen[-1]

    cfg_grader = ProviderConfig(mode="openai_compat", base_url="https://example.invalid/v1", api_key="k",
                                local_aliases={}, is_grader=True)
    cg = MultiProviderClient(cfg_grader, transport=fake_transport, retry_backoff_sec=0.0)
    with pytest.raises(InvalidModelRoleError):
        cg.decision_choice(prompt_text="p", choices={"A": "a"}, step_id="d2")
