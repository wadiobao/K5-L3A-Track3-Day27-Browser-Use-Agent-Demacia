"""Bài kiểm tham số hóa mốc `E = 0` (`cost_zero_mult`, mặc định `3.0`) đọc từ dữ liệu."""
from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

from harness.runtime.llm_provider import load_budget
from simulation.scoring import (
    DEFAULT_COST_ZERO_MULT,
    compute_case_score,
    load_cost_zero_anchor,
)

REPO_DIR = Path(__file__).resolve().parents[2]
COACH_DIR = REPO_DIR.parent / "K5-Track3-Day27-Browser-Use-Coach"


def _passing_runs(cost_usd: str) -> list[dict[str, object]]:
    return [
        {
            "run_index": i,
            "rooms": [True, True, True, True],
            "total_tokens": 10_000,
            "standardized_cost_usd": cost_usd,
        }
        for i in (1, 2, 3)
    ]


def test_budget_json_default_cost_zero_mult_is_3_0() -> None:
    repo_budget = json.loads((REPO_DIR / "harness" / "runtime" / "config" / "budget.json").read_text(encoding="utf-8"))
    assert repo_budget.get("cost_zero_mult") == 3.0
    if (COACH_DIR / "harness" / "runtime" / "config" / "budget.json").exists():
        coach_budget = json.loads((COACH_DIR / "harness" / "runtime" / "config" / "budget.json").read_text(encoding="utf-8"))
        assert coach_budget.get("cost_zero_mult") == 3.0

    loaded = load_budget()
    assert loaded["cost_zero_mult"] == 3.0
    mult, zero_usd = load_cost_zero_anchor()
    assert mult == DEFAULT_COST_ZERO_MULT == Fraction(3, 1)
    assert zero_usd is None


def test_cost_zero_mult_read_from_budget_file_changes_E_without_code_edit(tmp_path: Path) -> None:
    # T = 0.0100, T0 = 0.0050 -> tỉ số T/T0 = 2.0
    b2 = tmp_path / "budget_2x.json"
    b2.write_text(json.dumps({"cost_zero_mult": 2.0, "t0_usd": {"public_case_1": 0.0050}}), encoding="utf-8")

    b3 = tmp_path / "budget_3x.json"
    b3.write_text(json.dumps({"cost_zero_mult": 3.0, "t0_usd": {"public_case_1": 0.0050}}), encoding="utf-8")

    b5 = tmp_path / "budget_5x.json"
    b5.write_text(json.dumps({"cost_zero_mult": 5.0, "t0_usd": {"public_case_1": 0.0050}}), encoding="utf-8")

    r2 = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True] * 4,
        live_runs=_passing_runs("0.0100"),
        t0_usd="0.0050",
        budget_path=b2,
    )
    r3 = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True] * 4,
        live_runs=_passing_runs("0.0100"),
        t0_usd="0.0050",
        budget_path=b3,
    )
    r5 = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True] * 4,
        live_runs=_passing_runs("0.0100"),
        t0_usd="0.0050",
        budget_path=b5,
    )

    assert r2["cost_zero_mult"] == Fraction(2, 1)
    assert r2["E"] == Fraction(0, 1)

    # E = (3.0 - 2.0) / (3.0 - 1.2) = 1.0 / 1.8 = 5/9
    assert r3["cost_zero_mult"] == Fraction(3, 1)
    assert r3["E"] == Fraction(5, 9)

    # E = (5.0 - 2.0) / (5.0 - 1.2) = 3.0 / 3.8 = 15/19
    assert r5["cost_zero_mult"] == Fraction(5, 1)
    assert r5["E"] == Fraction(15, 19)
    assert r2["score_exact"] < r3["score_exact"] < r5["score_exact"]


def test_per_case_t_zero_score_usd_override_from_data(tmp_path: Path) -> None:
    cfg_p = tmp_path / "coach_thresholds.json"
    cfg_p.write_text(
        json.dumps({
            "cost_zero_mult": 3.0,
            "t_zero_score_usd": {"public_case_1": 0.0200},
        }),
        encoding="utf-8",
    )
    # T0 = 0.0050, low_bound = 0.0060, high_bound = 0.0200 (4x T0)
    # T = 0.0130 -> E = (0.0200 - 0.0130) / (0.0200 - 0.0060) = 0.0070 / 0.0140 = 1/2
    r = compute_case_score(
        case_id="public_case_1",
        scripted_rooms=[True] * 4,
        live_runs=_passing_runs("0.0130"),
        t0_usd="0.0050",
        budget_path=cfg_p,
    )
    assert r["cost_zero_usd"] == Fraction(2, 100)
    assert r["cost_zero_mult"] == Fraction(4, 1)
    assert r["E"] == Fraction(1, 2)


def test_missing_cost_zero_mult_falls_back_to_3_0(tmp_path: Path) -> None:
    empty_b = tmp_path / "budget_empty.json"
    empty_b.write_text(json.dumps({"max_cost_usd_per_run": 0.35}), encoding="utf-8")
    mult, zero_usd = load_cost_zero_anchor(empty_b)
    assert mult == Fraction(3, 1)
    assert zero_usd is None
