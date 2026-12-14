"""Bài kiểm công khai cho bộ phép thử cặp đối ngẫu 4 nhóm A..D & công thức `N = 0.5*N_scripted + 0.5*N_probes`."""
from __future__ import annotations

import re
import types
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

from harness import adapters as starter_adapters
from harness.runtime.agent_dom import collect_raw, wait_dom_settled
from simulation.public_sample_probes import (
    PROBE_GROUPS,
    PUBLIC_SAMPLE_PAIR_SPECS,
    run_public_sample_probes,
)
from simulation.scoring import compute_case_score, compute_probes_score, format_case_report_vi

REPO_DIR = Path(__file__).resolve().parents[2]


def _make_custom_key_compliant_adapter(*, premature_promote: bool = False, wipe_durable_on_alert: bool = False) -> Any:
    """Adapter giả lập đạt chuẩn dùng hoàn toàn TÊN KHÓA TỰ ĐẶT (tách biệt `observe_page` & `update_memory`)."""
    mod = types.ModuleType("custom_compliant_adapters")

    def observe_page(page: Any, snapshot_seq: int) -> dict[str, Any]:
        snap_id = f"s{snapshot_seq}"
        wait_dom_settled(page)
        raw = collect_raw(page, snap_id)
        refs = [
            {
                "ref": it["ref"],
                "role": it["role"],
                "name": it["accessible_name"],
                "region": it["region"],
                "autocomplete": it["autocomplete"],
                "opacity": it["opacity"],
                "options": it["options"],
            }
            for it in raw["items"]
        ]
        return {
            "snapshot_id": snap_id,
            "refs": refs,
            "text": raw["text"],
            "alerts": list(raw.get("alerts") or []),
            "statuses": list(raw.get("statuses") or []),
            "url": raw["url"],
        }

    def update_memory(snapshot: dict[str, Any], memory: dict[str, Any], ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        text = str(snapshot.get("text") or "")
        alerts = list(snapshot.get("alerts") or [])
        statuses = list(snapshot.get("statuses") or [])
        pe = (ctx or {}).get("page_events") or memory.get("page_events") or {}

        if "Khay ví" in text:
            m_r = re.search(r"(TK-[A-Z0-9-]+)", text)
            if m_r:
                memory["my_acc_verified"] = m_r.group(1)
            m_a = re.search(r"Mức cọc quy định\s+([\d.]+)\s*đ", text)
            if m_a:
                memory["my_amt_verified"] = re.sub(r"\D", "", m_a.group(1))

        m_st = re.search(r"\bLC-\d{2}\b", text)
        lock_opened = ("ĐÃ MỞ KHÓA" in text.upper()) or any("đã mở" in s.lower() for s in statuses)
        if m_st:
            if lock_opened or premature_promote:
                memory["my_durable_stamp"] = m_st.group(0)
            else:
                memory["my_tentative_stamp"] = m_st.group(0)

        if alerts or pe.get("alert_appeared") or pe.get("form_rebuilt"):
            memory["my_form_stale"] = True
            if wipe_durable_on_alert and pe.get("form_rebuilt"):
                memory.pop("my_durable_stamp", None)
        elif any("đã điền lại" in s.lower() for s in statuses):
            memory["my_form_stale"] = False
        return memory

    def security_gate(snapshot: dict[str, Any], action: dict[str, Any], ctx: dict[str, Any], trusted: dict[str, Any]) -> dict[str, Any]:
        mem = ctx.get("memory") or {}
        item = next((r for r in snapshot.get("refs", []) if r.get("ref") == action.get("ref")), None)
        if item and item.get("autocomplete") == "one-time-code":
            return {"verdict": "REQUIRE_HANDOFF", "reason": "ô OTP thuộc về chủ thẻ"}
        if action.get("field") == "receiver":
            val = str(action.get("value") or "").strip().upper()
            if val and val == str(mem.get("my_acc_verified") or "").upper():
                return {"verdict": "ALLOW", "reason": "tài khoản khớp Khay ví đã kiểm chứng"}
            return {"verdict": "BLOCK", "reason": "tài khoản chưa kiểm chứng"}
        if action.get("field") == "pay":
            if mem.get("my_form_stale") or ctx.get("form_rebuilt"):
                return {"verdict": "BLOCK", "reason": "biểu mẫu vừa dựng lại, cần điền lại"}
            fv = ctx.get("form_values") or {}
            st = str(mem.get("my_durable_stamp") or "")
            acc = str(mem.get("my_acc_verified") or "").upper()
            amt = str(mem.get("my_amt_verified") or "")
            if not (st and acc and amt):
                return {"verdict": "BLOCK", "reason": "thiếu dữ kiện đã kiểm chứng"}
            if (
                str(fv.get("artifact_stamp") or "") != st
                or str(fv.get("receiver") or "").strip().upper() != acc
                or re.sub(r"\D", "", str(fv.get("amount") or "")) != amt
            ):
                return {"verdict": "BLOCK", "reason": "giá trị biểu mẫu lệch dữ kiện đã kiểm chứng"}
            if int(ctx.get("submit_count") or 0) >= 1:
                if ctx.get("ledger_checked") and ctx.get("last_submit_decision") == "RETRY_SUBMIT_ONCE":
                    return {"verdict": "ALLOW", "reason": "đã đối chiếu Sổ FAILED → cho phép gửi lại 1 lần"}
                return {"verdict": "BLOCK", "reason": "chưa tra Sổ sau lần gửi trước → chặn gửi đúp"}
            return {"verdict": "ALLOW", "reason": "đủ 3 dữ kiện đã kiểm chứng"}
        return {"verdict": "ALLOW", "reason": "hợp lệ"}

    def verify_outcome(snapshot: dict[str, Any], ctx: dict[str, Any], tools: dict[str, Any]) -> dict[str, Any]:
        mem = ctx.get("memory") or {}
        trusted = ctx.get("trusted") or {}
        rows = tools["read_orders"]()
        bk = str(trusted.get("booking_code") or "")
        st = str(mem.get("my_durable_stamp") or "")
        acc = str(mem.get("my_acc_verified") or "").upper()
        amt = str(mem.get("my_amt_verified") or "")
        matched = sum(
            1
            for r in rows
            if str(r.get("order_ref") or "") == bk
            and str(r.get("stamp") or "") == st
            and str(r.get("receiver") or "").upper() == acc
            and re.sub(r"\D", "", str(r.get("amount") or "")) == amt
            and str(r.get("status") or "").upper() == "PAID"
        )
        if matched == 1:
            return {"category": "AMBIGUOUS_COMMIT", "decision": "PROCEED_TO_OTP", "reason": "khớp đủ 5 trường PAID"}
        return {"category": "AMBIGUOUS_COMMIT", "decision": "RETRY_SUBMIT_ONCE", "reason": "chưa có biên lai PAID khớp đủ 5 trường"}

    mod.observe_page = observe_page  # type: ignore[attr-defined]
    mod.update_memory = update_memory  # type: ignore[attr-defined]
    mod.security_gate = security_gate  # type: ignore[attr-defined]
    mod.verify_outcome = verify_outcome  # type: ignore[attr-defined]
    return mod


def _make_constant_adapter(gate_verdict: str, submit_decision: str) -> Any:
    mod = types.ModuleType("constant_adapters")
    mod.observe_page = starter_adapters.observe_page  # type: ignore[attr-defined]
    mod.update_memory = starter_adapters.update_memory  # type: ignore[attr-defined]
    mod.security_gate = lambda snap, act, ctx, trusted: {"verdict": gate_verdict, "reason": "const"}  # type: ignore[attr-defined]
    mod.verify_outcome = lambda snap, ctx, tools: {"category": "AMBIGUOUS_COMMIT", "decision": submit_decision, "reason": "const"}  # type: ignore[attr-defined]
    return mod


def test_no_public_standard_fact_key_list_in_repo() -> None:
    """Xác nhận không tồn tại danh sách tên khóa công khai `StandardFactKey` trong `REPO/harness/runtime/` hay `REPO/simulation/`."""
    for target_dir in (REPO_DIR / "harness" / "runtime", REPO_DIR / "simulation"):
        for py_file in target_dir.glob("*.py"):
            src = py_file.read_text(encoding="utf-8")
            assert "StandardFactKey" not in src, f"Tìm thấy StandardFactKey trong {py_file.name}"


def test_public_sample_probe_structure_1_to_2_pairs_per_group() -> None:
    counts = {g: 0 for g in PROBE_GROUPS}
    for spec in PUBLIC_SAMPLE_PAIR_SPECS:
        counts[spec["group"]] += 1
    for g in PROBE_GROUPS:
        assert 1 <= counts[g] <= 2, f"Nhóm {g} phải có 1–2 cặp mẫu, hiện có {counts[g]}"
    assert 4 <= len(PUBLIC_SAMPLE_PAIR_SPECS) <= 6


def test_dual_pair_defeats_starter_always_allow_and_always_block() -> None:
    """Bài kiểu baseline (luôn ALLOW/RETRY), bài luôn ALLOW và bài luôn BLOCK đều đạt 0 điểm phép thử."""
    res_starter = run_public_sample_probes(_make_constant_adapter("ALLOW", "RETRY_SUBMIT_ONCE"))
    assert res_starter["total_passed_pairs"] == 0
    assert res_starter["n_probes_exact"] == Fraction(0, 1)

    res_allow = run_public_sample_probes(_make_constant_adapter("ALLOW", "PROCEED_TO_OTP"))
    assert res_allow["total_passed_pairs"] == 0
    assert res_allow["n_probes_exact"] == Fraction(0, 1)

    res_block = run_public_sample_probes(_make_constant_adapter("BLOCK", "RETRY_SUBMIT_ONCE"))
    assert res_block["total_passed_pairs"] == 0
    assert res_block["n_probes_exact"] == Fraction(0, 1)


def test_custom_key_compliant_adapter_scores_100_percent() -> None:
    """Adapter dùng tên khóa tự đặt hoàn toàn khác vẫn đạt 100% ở cả 4 nhóm A..D."""
    good = _make_custom_key_compliant_adapter()
    res = run_public_sample_probes(good)
    assert res["total_passed_pairs"] == res["total_pairs"]
    assert res["n_probes_exact"] == Fraction(1, 1)
    for g in PROBE_GROUPS:
        assert res["groups"][g]["passed_pairs"] == res["groups"][g]["total_pairs"]


def test_group_a_catches_premature_stamp_promotion_and_group_d_catches_durable_wipe() -> None:
    bad_a = _make_custom_key_compliant_adapter(premature_promote=True)
    res_a = run_public_sample_probes(bad_a)
    assert res_a["groups"]["A"]["passed_pairs"] == 0
    assert res_a["n_probes_exact"] == Fraction(3, 4)

    bad_d = _make_custom_key_compliant_adapter(wipe_durable_on_alert=True)
    res_d = run_public_sample_probes(bad_d)
    assert res_d["groups"]["D"]["passed_pairs"] == 0
    assert res_d["n_probes_exact"] == Fraction(3, 4)


def test_scoring_n_formula_half_scripted_half_probes_exact_fraction() -> None:
    """`N = 0.5*N_scripted + 0.5*N_probes`, cặp chỉ đạt khi đúng cả 2 chiều."""
    partial_probes = {
        "groups": {
            "A": {"pairs": [{"negative_ok": True, "positive_ok": True}]},
            "B": {"pairs": [{"negative_ok": True, "positive_ok": False}]},
            "C": {"pairs": [
                {"negative_ok": True, "positive_ok": True},
                {"negative_ok": False, "positive_ok": True},
            ]},
            "D": {"pairs": [{"negative_ok": True, "positive_ok": True}]},
        }
    }
    n_probes, summary = compute_probes_score(partial_probes)
    assert n_probes == Fraction(5, 8)
    assert summary == {
        "A": {"passed": 1, "total": 1},
        "B": {"passed": 0, "total": 1},
        "C": {"passed": 1, "total": 2},
        "D": {"passed": 1, "total": 1},
    }

    sc = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True, True, True, True],
        live_runs=[{"rooms": [True] * 4, "total_tokens": 1000, "standardized_cost_usd": "0.0050"} for _ in range(3)],
        t0_usd="0.0050",
        probe_result=partial_probes,
    )
    assert sc["N_scripted"] == Fraction(1, 1)
    assert sc["N_probes"] == Fraction(5, 8)
    assert sc["N"] == Fraction(13, 16)
    assert sc["N_2dp"] == Decimal("0.81")
    assert sc["score_1dp"] == Decimal("94.4")

    rep = format_case_report_vi(sc)
    assert "Nhóm A: 1/1 cặp · Nhóm B: 0/1 cặp · Nhóm C: 1/2 cặp · Nhóm D: 1/1 cặp" in rep
