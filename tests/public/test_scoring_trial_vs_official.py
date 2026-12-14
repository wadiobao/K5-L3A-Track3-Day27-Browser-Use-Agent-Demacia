"""scoring.py: chế độ chạy thử (1 lượt, không thưởng, trần 100) và chế độ chính thức (3 lượt, thưởng +5, trần 105)."""
from __future__ import annotations

import pytest
from fractions import Fraction

from simulation import scoring as sc

RUN = {"rooms": [True, True, True, True], "total_tokens": 1000, "standardized_cost_usd": 0.03, "executed": True}


def test_trial_mode_one_run_no_bonus_cap_100() -> None:
    r = sc.compute_case_score(case_id="public_case_1", scripted_rooms=[True] * 4, live_runs=[RUN], t0_usd=0.10, num_live_runs=1, allow_bonus=False)
    assert r["score"] == 100.0 and r["score_cap"] == 100.0
    assert r["cost_bonus_exact"] == 0 and r["cost_bonus_eligible"] is False
    assert r["num_live_runs"] == 1 and r["allow_bonus"] is False
    assert r["A"] == 1 and r["S"] == 1
    assert "Chế độ chạy thử nhanh" in sc.format_case_report_vi(r)


def test_trial_mode_partial_rooms_s_equals_a() -> None:
    run = {**RUN, "rooms": [True, True, False, False]}
    r = sc.compute_case_score(case_id="public_case_1", scripted_rooms=[True] * 4, live_runs=[run], t0_usd=0.10, num_live_runs=1, allow_bonus=False)
    assert r["A"] == r["S"] == Fraction(1, 2)
    assert r["score"] < 100.0


def test_official_default_three_runs_with_bonus_cap_105() -> None:
    r = sc.compute_case_score(case_id="public_case_1", scripted_rooms=[True] * 4, live_runs=[RUN, dict(RUN), dict(RUN)], t0_usd=0.10)
    assert r["num_live_runs"] == 3 and r["allow_bonus"] is True
    assert r["cost_bonus_exact"] == 5 and r["score"] == 105.0 and r["score_cap"] == 105.0
    assert "Chế độ chạy thử nhanh" not in sc.format_case_report_vi(r)


def test_trial_never_exceeds_100_even_if_bonus_requested_by_default_path() -> None:
    r = sc.compute_case_score(case_id="public_case_1", scripted_rooms=[True] * 4, live_runs=[RUN], t0_usd=0.10, num_live_runs=1, allow_bonus=False)
    assert r["score"] <= 100.0


def test_num_live_runs_must_be_positive() -> None:
    with pytest.raises(ValueError):
        sc.compute_case_score(case_id="x", scripted_rooms=[True] * 4, live_runs=[], t0_usd=0.1, num_live_runs=0)


def test_budget_t0_values_locked() -> None:
    import json
    from pathlib import Path

    t0 = json.loads((Path(__file__).resolve().parents[2] / "harness" / "runtime" / "config" / "budget.json").read_text(encoding="utf-8"))["t0_usd"]
    assert t0 == {"public_case_1": 0.10, "public_case_2": 0.12}
    assert 0.01 not in t0.values()
