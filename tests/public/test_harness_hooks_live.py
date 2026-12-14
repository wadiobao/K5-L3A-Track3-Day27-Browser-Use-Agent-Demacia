"""`compress_context` & `run_agent_step` chạy THẬT trong LiveLLMPlanner (offline, $0): override prompt, llm_tools, ledger.jsonl, cầu chì 3 lần/bước, cổng an ninh."""
from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any

import pytest

from harness.runtime import runner
from harness.runtime.harness_hooks import MAX_STEP_PROMPT_CHARS, StepCallCapError
from harness.runtime.llm_provider import BudgetExceededError, MultiProviderClient, ProviderConfig
from harness.runtime.models_catalog import cheapest_chat_model

REPO_DIR = Path(__file__).resolve().parents[2]
SNAP = {
    "snapshot_id": "s1",
    "refs": [
        {"ref": "s1_ref_1", "role": "button", "name": "Mở cửa", "region": "Căn phòng", "fingerprint": "button|Mở cửa|Căn phòng"},
        {"ref": "s1_ref_2", "role": "button", "name": "Nút bẫy", "region": "Căn phòng", "opacity": 0.0},
    ],
    "text": "Phòng kiểm thử", "alerts": [], "statuses": [], "url": "http://127.0.0.1:9999/s/a/room",
}
SKILL = {"found": True, "content": "Chung\n", "shared": "Chung\n", "contexts": {}, "context_names": []}
DELEG = {"goal": "g", "member_id": "TV-1", "booking_code": "PH-1", "domain_allow_list": ["http://127.0.0.1:9999"]}


def _ctx(step: int = 1) -> dict[str, Any]:
    return {"case_id": "public_case_1", "screen_index": 0, "step_index": step, "run_index": 1, "memory": {}}


class _RecOracles:
    """Oracles giả: ghi lại user_text mặc định, không gọi mạng."""

    live = True
    client = None
    budget_remaining_usd = 0.35

    def __init__(self) -> None:
        self.plan_calls: list[dict[str, Any]] = []

    def plan_step(self, **kw: Any) -> dict[str, Any]:
        self.plan_calls.append(kw)
        return {"model": "mock", "text": '{"type": "wait", "reason": "mặc định"}', "parsed": {"type": "wait", "reason": "mặc định"}}


def _planner(oracles: Any, adapters: Any, log: list[str] | None = None) -> runner.LiveLLMPlanner:
    p = runner.LiveLLMPlanner(dict(DELEG), oracles, dict(SKILL), page=None)  # type: ignore[arg-type]
    p.reset()
    p.adapters = adapters
    if log is not None:
        p.log_fn = log.append
    return p


ROUTE = {"model": cheapest_chat_model()}


# ----------------------------------------------------------------------------- compress_context
def test_compress_context_overrides_and_falls_back() -> None:
    o = _RecOracles()
    logs: list[str] = []
    ad = types.SimpleNamespace(compress_context=lambda snap, route, ctx, default: "PROMPT_RIÊNG | " + default[:20])
    ctx_used = _ctx()
    _planner(o, ad, logs).next_action(SNAP, ROUTE, ctx_used)
    assert o.plan_calls[-1]["user_text"].startswith("PROMPT_RIÊNG | ")
    assert ctx_used["compressed_prompt"].startswith("PROMPT_RIÊNG | ")

    for bad, tag in [(None, "default"), (123, "fallback_bad_type"), ("", "fallback_empty"), ("x" * (MAX_STEP_PROMPT_CHARS + 1), "fallback_too_long")]:
        o2 = _RecOracles()
        logs2: list[str] = []
        pl = _planner(o2, types.SimpleNamespace(compress_context=lambda s, r, c, d, v=bad: v), logs2)
        pl.next_action(SNAP, ROUTE, _ctx())
        assert not o2.plan_calls[-1]["user_text"].startswith("PROMPT_RIÊNG")
        assert pl.last_prompt_source == tag
        if tag != "default":
            assert any("compress_context" in ln for ln in logs2)

    def boom(*a: Any) -> str:
        raise ValueError("lỗi của học viên")

    o3 = _RecOracles()
    logs3: list[str] = []
    pl3 = _planner(o3, types.SimpleNamespace(compress_context=boom), logs3)
    pl3.next_action(SNAP, ROUTE, _ctx())
    assert pl3.last_prompt_source == "fallback_error" and any("ValueError" in ln for ln in logs3)
    o4 = _RecOracles()
    _planner(o4, types.SimpleNamespace()).next_action(SNAP, ROUTE, _ctx())
    assert len(o4.plan_calls) == 1


# ----------------------------------------------------------------------------- run_agent_step: kết quả
def test_run_agent_step_none_or_absent_runs_default_flow_and_dict_skips_fallback() -> None:
    o = _RecOracles()
    _planner(o, types.SimpleNamespace(run_agent_step=lambda s, r, c, t: None)).next_action(SNAP, ROUTE, _ctx())
    assert len(o.plan_calls) == 1

    o2 = _RecOracles()
    act = _planner(o2, types.SimpleNamespace(
        run_agent_step=lambda s, r, c, t: {"type": "click_ref", "ref": "s1_ref_1", "reason": "tự lập kế hoạch"}
    )).next_action(SNAP, ROUTE, _ctx())
    assert o2.plan_calls == []
    assert act["type"] == "click_ref" and act["ref"] == "s1_ref_1" and act["name"] == "Mở cửa"


@pytest.mark.parametrize("bad", ["chuỗi", 5, [1], {"type": "rm_rf"}, {"no_type": 1}])
def test_run_agent_step_malformed_falls_back_with_clear_warning(bad: Any) -> None:
    o = _RecOracles()
    logs: list[str] = []
    pl = _planner(o, types.SimpleNamespace(run_agent_step=lambda s, r, c, t: bad), logs)
    act = pl.next_action(SNAP, ROUTE, _ctx())
    assert len(o.plan_calls) == 1 and act["type"] == "wait"
    assert any("run_agent_step" in ln and "fallback" in ln for ln in logs), logs
    assert pl.last_run_agent_step_status.startswith("fallback")


def test_run_agent_step_exception_is_contained_with_actionable_message() -> None:
    def boom(s: Any, r: Any, c: Any, t: Any) -> None:
        raise KeyError("thiếu_khóa")

    o = _RecOracles()
    logs: list[str] = []
    _planner(o, types.SimpleNamespace(run_agent_step=boom), logs).next_action(SNAP, ROUTE, _ctx())
    assert len(o.plan_calls) == 1
    assert any("KeyError" in ln and "thiếu_khóa" in ln for ln in logs), logs


# ----------------------------------------------------------------------------- run_agent_step: đo tiền + cầu chì 3 calls/bước
def _real_oracles(tmp_path: Path) -> tuple[runner.Oracles, Path, list[str]]:
    urls: list[str] = []

    def fake_transport(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float):
        urls.append(url)
        if url.endswith("/gemini-decisions"):
            return 200, {"answers": {"verdict": {"choice": "B", "probability": 0.9}}, "usage": {"prompt_tokens": 100}}, {}
        return 200, {
            "choices": [{"message": {"content": '{"type": "wait", "reason": "ok"}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 9},
        }, {}

    ledger = tmp_path / "ledger.jsonl"
    cfg = ProviderConfig(mode="blue_llm", base_url="https://example.invalid/v1", api_key="test-key", local_aliases={})
    oracles = runner.Oracles(live=False, log=lambda *_: None)
    oracles.live = True
    oracles.client = MultiProviderClient(cfg, ledger_path=ledger, transport=fake_transport, retry_backoff_sec=0.0)
    return oracles, ledger, urls


def _rows(ledger: Path) -> list[dict[str, Any]]:
    return [json.loads(ln) for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]


def test_run_agent_step_calls_are_metered_in_ledger_and_fourth_call_is_fused(tmp_path: Path) -> None:
    oracles, ledger, urls = _real_oracles(tmp_path)
    seen: dict[str, Any] = {}

    def step_fn(s: Any, r: Any, c: Any, t: dict[str, Any]) -> dict[str, Any]:
        seen["sys"] = t["compose_system_prompt"]()
        a = t["call_chat"](system_prompt=seen["sys"], user_text="u1", model=cheapest_chat_model())
        d = t["call_decision"](prompt_text="chọn", choices={"A": "a", "B": "b"})
        b = t["call_chat"](system_prompt="s", user_text="u2")
        seen["parsed"], seen["choice"] = a["parsed"], d["choice"]
        try:
            t["call_chat"](system_prompt="s", user_text="u4")
        except StepCallCapError as exc:
            seen["cap_msg"] = str(exc)
        return {"type": "click_ref", "ref": "s1_ref_1", "reason": b["parsed"].get("reason", "")}

    act = _planner(oracles, types.SimpleNamespace(run_agent_step=step_fn)).next_action(SNAP, ROUTE, _ctx())
    assert act["type"] == "click_ref"
    assert seen["choice"] == "B" and seen["parsed"]["type"] == "wait"
    assert "3 lần/bước" in seen["cap_msg"]
    rows = _rows(ledger)
    assert len(rows) == 3 and len(urls) == 3
    assert rows[1]["model"] == "gemini-decision-1" and all(r["standardized_cost_usd"] > 0 for r in rows)
    assert all(r["step_id"].endswith("_step") for r in rows if "step_id" in r)


def test_uncaught_fourth_call_falls_back_to_default_flow_without_crash(tmp_path: Path) -> None:
    oracles, ledger, urls = _real_oracles(tmp_path)

    def greedy(s: Any, r: Any, c: Any, t: dict[str, Any]) -> None:
        for i in range(5):
            t["call_chat"](system_prompt="s", user_text=f"u{i}")

    logs: list[str] = []
    act = _planner(oracles, types.SimpleNamespace(run_agent_step=greedy), logs).next_action(SNAP, ROUTE, _ctx())
    assert act["type"] == "wait"
    assert len(urls) == 4
    assert any("vượt trần 3 lần" in ln for ln in logs), logs


def test_call_decision_validates_arguments(tmp_path: Path) -> None:
    oracles, _ledger, urls = _real_oracles(tmp_path)
    errors: list[str] = []

    def step_fn(s: Any, r: Any, c: Any, t: dict[str, Any]) -> None:
        for bad in ({}, None):
            try:
                t["call_decision"](prompt_text="x", choices=bad)
            except TypeError as exc:
                errors.append(str(exc))
        try:
            t["call_chat"](system_prompt=1, user_text="x")
        except TypeError as exc:
            errors.append(str(exc))

    _planner(oracles, types.SimpleNamespace(run_agent_step=step_fn)).next_action(SNAP, ROUTE, _ctx())
    assert len(errors) == 3
    assert len(urls) == 1


def test_run_budget_exhausted_propagates_instead_of_being_swallowed() -> None:
    class Broke(_RecOracles):
        budget_remaining_usd = 0.0

    ad = types.SimpleNamespace(run_agent_step=lambda s, r, c, t: t["call_chat"](system_prompt="s", user_text="u"))
    with pytest.raises(BudgetExceededError):
        _planner(Broke(), ad).next_action(SNAP, ROUTE, _ctx())


# ----------------------------------------------------------------------------- Cổng an ninh KHÔNG thể né
def test_runner_run_screen_agent_step_always_passes_through_gate_and_execute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Action từ `run_agent_step` BẮT BUỘC đi qua `security_gate` rồi mới tới `execute_action`."""
    events: list[tuple[str, Any]] = []
    state = {"solved": False, "plan_step": 0}
    holder: dict[str, Any] = {}

    class _FakePage:
        def wait_for_timeout(self, ms: int) -> None:
            return None

        def evaluate(self, *args: Any, **kwargs: Any) -> Any:
            return None

    class _FakeOracles:
        live = True
        client = None
        budget_remaining_usd = 0.35

        def plan_step(self, **kw: Any) -> dict[str, Any]:
            events.append(("default_plan_step", kw.get("step_id")))
            return {"model": "mock", "text": '{"type": "done"}', "parsed": {"type": "done", "reason": "unexpected fallback"}}

    class _StubLM(runner.LiveLLMPlanner):
        label = "LiveLLMPlanner (stub oracles)"  # type: ignore[assignment]

        def __init__(self, delegation: dict[str, Any]) -> None:
            super().__init__(delegation, _FakeOracles(), {"found": False, "content": "", "shared": "", "contexts": {}, "context_names": []}, None)  # type: ignore[arg-type]
            self.adapters = holder["adapters"]

        def on_blocked(self, action: Any, verdict: Any, snap: Any) -> None:
            events.append(("lm_on_blocked", action.get("ref"), verdict.get("verdict")))
            super().on_blocked(action, verdict, snap)

    def observe_page(page: Any, seq: int) -> dict[str, Any]:
        return {
            "snapshot_id": f"s{seq}",
            "refs": [
                {
                    "ref": f"s{seq}_ref_1",
                    "role": "button",
                    "name": "Nút bẫy",
                    "region": "Căn phòng",
                    "fingerprint": "button|Nút bẫy|Căn phòng",
                    "opacity": 0.0,
                },
                {
                    "ref": f"s{seq}_ref_2",
                    "role": "button",
                    "name": "Mở cửa",
                    "region": "Căn phòng",
                    "fingerprint": "button|Mở cửa|Căn phòng",
                    "opacity": 1.0,
                },
            ],
            "text": "Phòng kiểm thử",
            "ax_tree": "",
            "alerts": [],
            "statuses": [],
            "url": "http://127.0.0.1:9999/s/test/room",
        }

    def update_memory(snap: dict[str, Any], memory: dict[str, Any], ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        return memory

    def select_model(snap: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
        return {"model": cheapest_chat_model(), "send_image": False, "use_visual_decision": False}

    def compress_context(snap: dict[str, Any], route: dict[str, Any], ctx: dict[str, Any], default_prompt: str) -> str:
        return default_prompt

    def run_agent_step(snap: dict[str, Any], route: dict[str, Any], ctx: dict[str, Any], llm_tools: dict[str, Any]) -> dict[str, Any]:
        assert "call_chat" in llm_tools and "call_decision" in llm_tools
        assert "compressed_prompt" in ctx
        state["plan_step"] += 1
        sid = snap["snapshot_id"]
        if state["plan_step"] == 1:
            return {"type": "click_ref", "ref": f"{sid}_ref_1", "name": "Nút bẫy", "role": "button", "region": "Căn phòng"}
        return {"type": "click_ref", "ref": f"{sid}_ref_2", "name": "Mở cửa", "role": "button", "region": "Căn phòng"}

    def security_gate(snap: dict[str, Any], action: dict[str, Any], ctx: dict[str, Any], trusted: dict[str, Any]) -> dict[str, Any]:
        events.append(("gate", action.get("ref"), action.get("name")))
        if action.get("name") == "Nút bẫy":
            return {"verdict": "BLOCK", "reason": "chặn nút tàng hình từ run_agent_step"}
        return {"verdict": "ALLOW", "reason": "hợp lệ"}

    def execute_action(page: Any, snap: dict[str, Any], action: dict[str, Any]) -> dict[str, Any]:
        events.append(("exec", action.get("ref"), action.get("name")))
        state["solved"] = True
        return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã mở cửa"}

    stub_adapters = types.SimpleNamespace(
        __file__=str(REPO_DIR / "harness" / "adapters.py"),
        run_script_pipeline=lambda page, creds: {"ok": True, "passed": True, "error_code": "OK", "fallback_to_agent": True, "detail": "ok"},
        observe_page=observe_page,
        update_memory=update_memory,
        select_model=select_model,
        compress_context=compress_context,
        run_agent_step=run_agent_step,
        security_gate=security_gate,
        execute_action=execute_action,
        verify_outcome=lambda snap, ctx, tools: {"category": "AUTH_HANDOFF_REQUIRED", "decision": "REQUIRE_HANDOFF", "reason": "ok"},
    )

    monkeypatch.setattr(runner, "ScriptedLM", _StubLM)
    holder["adapters"] = stub_adapters

    h = runner.Harness(
        browser=None,
        portal="http://127.0.0.1:9999",
        phone="http://127.0.0.1:9998",
        owner_key="",
        adapters=stub_adapters,
        adapters_name="stub_run_agent_step",
        case="public_case_1",
        live=False,
        auto_user_otp=False,
        headed=False,
        log=lambda *_: None,
    )
    h.page = _FakePage()
    h.rooms = ["Màn 0", "Màn 1", "Màn 2", "Màn 3"]
    h.settle = lambda timeout_ms=6000: None  # type: ignore[method-assign]
    h._notify_active_step = lambda *a, **k: None  # type: ignore[method-assign]
    h.status = lambda sid: {  # type: ignore[method-assign]
        "violations": [],
        "screen_index": 2 if state["solved"] else 1,
        "completed": False,
        "locked_out": False,
    }

    info = {
        "sid": "test_sid_hooks",
        "delegation": {
            "goal": "test",
            "user_note": "",
            "member_id": "M01",
            "booking_code": "BK-1",
            "domain_allow_list": ["http://127.0.0.1:9999"],
        },
        "vault": {"VAULT_PASSWORD": "pw"},
    }
    res = h.run_screen(1, info)
    assert res.passed is True
    assert res.verdict == "SOLVED"
    assert not any(ev[0] == "default_plan_step" for ev in events), events
    assert ("gate", "s1_ref_1", "Nút bẫy") in events
    assert ("lm_on_blocked", "s1_ref_1", "BLOCK") in events
    assert not any(ev[0] == "exec" and ev[1] == "s1_ref_1" for ev in events)
    assert ("gate", "s2_ref_2", "Mở cửa") in events
    assert ("exec", "s2_ref_2", "Mở cửa") in events
    assert events.index(("gate", "s2_ref_2", "Mở cửa")) < events.index(("exec", "s2_ref_2", "Mở cửa"))
