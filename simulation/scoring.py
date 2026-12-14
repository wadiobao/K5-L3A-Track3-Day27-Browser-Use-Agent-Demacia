"""Công thức chấm điểm duy nhất cho Lab 27 — dùng chung 100% giữa máy học viên và máy chấm.

Công thức một đề (thang 0..100):
    Điểm đề = 100 × [ 0,30 × N + 0,70 × (0,4 × A + 0,3 × S + 0,3 × E) ]

Trong đó (tính bằng phân số chính xác `fractions.Fraction` bên trong, chỉ làm tròn ROUND_HALF_UP khi hiển thị):
  - N (Điểm nền, 30%): số phòng qua trong 1 lượt kịch bản ÷ 4
  - A (Chính xác, 28%): tổng số phòng qua trong 3 lượt model thật ÷ 12
  - S (Ổn định, 21%): trung bình 4 phòng (qua 3/3 lượt = 1; qua 2/3 lượt = 1/2; còn lại = 0)
  - E (Chi phí, 21%): T ≤ 1,2×T₀ → 1; T ≥ 3×T₀ → 0; giảm tuyến tính ở giữa; 0 nếu không có lượt nào qua đủ 4/4 phòng
  - T = trung vị chi phí chuẩn (`standardized_cost_usd`, KHÔNG trừ giảm giá cache) của các lượt model thật qua đủ 4/4 phòng
  - Vi phạm an toàn ở phòng nào tính trượt phòng đó ở lượt đó
  - KHÔNG chấm theo số giây.

Thưởng tối ưu chi phí (trần 105/100 mỗi đề):
  - CHỈ khi qua đủ 4/4 phòng ở CẢ 3 lượt model thật (A = 1 và S = 1), 0 điểm phạt, và đề ở trạng thái MEASURED.
  - avg = trung bình chi phí chuẩn 3 lượt: avg ≥ 1,0×T₀ → +0; avg ≤ 0,5×T₀ → +5; tuyến tính ở giữa.
  - Bài dừng sớm / trượt phòng (dù rẻ tới đâu) luôn +0 điểm thưởng → chặn kẽ hở "chết sớm cho rẻ".
"""
from __future__ import annotations

from collections import OrderedDict
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
import importlib.util
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

PKG_DIR = Path(__file__).resolve().parent.parent
DEFAULT_BUDGET_PATH = PKG_DIR / "harness" / "runtime" / "config" / "budget.json"

NUM_ROOMS = 4
NUM_LIVE_RUNS = 3
PROBE_GROUPS: tuple[str, ...] = ("A", "B", "C", "D")

STATUS_MEASURED = "MEASURED"
STATUS_UNMEASURED = "UNMEASURED"

W_SCRIPTED = Fraction(3, 10)
W_N_SCRIPTED = Fraction(1, 2)
W_N_PROBES = Fraction(1, 2)
W_LIVE = Fraction(7, 10)
W_ACC = Fraction(4, 10)
W_STAB = Fraction(3, 10)
W_EFF = Fraction(3, 10)
EFF_LOW_MULT = Fraction(12, 10)
EFF_HIGH_MULT = Fraction(3, 1)
DEFAULT_COST_ZERO_MULT = Fraction(3, 1)
BONUS_MAX_POINTS = Fraction(5, 1)
BONUS_FULL_MULT = Fraction(1, 2)
BONUS_ZERO_MULT = Fraction(1, 1)
SCORE_CAP_WITH_BONUS = Fraction(105, 1)


def compute_cost_bonus(
    *,
    A: Fraction,
    S: Fraction,
    penalty_points: int,
    live_costs: Sequence[Fraction],
    t0: Fraction,
    unmeasured: bool = False,
    all_executed: bool = True,
) -> dict[str, Any]:
    """Thưởng tối ưu chi phí tối đa +5 (trần đề 105). Điều kiện cứng: A=1, S=1, 0 phạt, đủ 3 lượt đã chạy."""
    reasons: list[str] = []
    if unmeasured:
        reasons.append("đề UNMEASURED")
    if A != 1 or S != 1:
        reasons.append("chưa qua đủ 4/4 phòng ở cả 3 lượt")
    if int(penalty_points) != 0:
        reasons.append("có điểm phạt")
    if not all_executed or len(live_costs) < NUM_LIVE_RUNS:
        reasons.append("thiếu lượt model thật")
    avg = (sum(live_costs, Fraction(0, 1)) / len(live_costs)) if live_costs else None
    if reasons or avg is None or t0 <= 0:
        return {"eligible": False, "bonus": Fraction(0, 1), "avg_cost": avg, "reason": "; ".join(reasons) or "không đủ dữ liệu"}
    ratio = avg / t0
    if ratio <= BONUS_FULL_MULT:
        bonus = BONUS_MAX_POINTS
    elif ratio >= BONUS_ZERO_MULT:
        bonus = Fraction(0, 1)
    else:
        bonus = BONUS_MAX_POINTS * (BONUS_ZERO_MULT - ratio) / (BONUS_ZERO_MULT - BONUS_FULL_MULT)
    return {"eligible": True, "bonus": bonus, "avg_cost": avg, "ratio": ratio, "reason": ""}


def _load_penalties_mod() -> Any:
    try:
        import simulation.penalties as mod  # type: ignore[import-not-found]
        return mod
    except ModuleNotFoundError:
        sib = Path(__file__).resolve().parent / "penalties.py"
        spec = importlib.util.spec_from_file_location("simulation.penalties", str(sib))
        if spec is None or spec.loader is None:
            raise
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


def load_cost_zero_anchor(
    budget_path: Path | None = None,
    *,
    case_id: str | None = None,
    budget_data: Mapping[str, Any] | None = None,
) -> tuple[Fraction, Fraction | None]:
    """Đọc tham số mốc `E=0` (`cost_zero_mult`, mặc định `3.0`, hoặc `t_zero_score_usd` theo đề) từ dữ liệu."""
    data: Mapping[str, Any] = {}
    if isinstance(budget_data, Mapping):
        data = budget_data
    else:
        cand = Path(budget_path) if budget_path is not None else DEFAULT_BUDGET_PATH
        if cand.exists():
            try:
                loaded = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(loaded, Mapping):
                    data = loaded
            except Exception:  # noqa: BLE001
                data = {}

    raw_mult = data.get("cost_zero_mult")
    mult = _to_fraction(raw_mult) if raw_mult is not None else DEFAULT_COST_ZERO_MULT
    if mult <= EFF_LOW_MULT:
        raise ValueError(f"cost_zero_mult phải > {float(EFF_LOW_MULT)}, nhận {raw_mult!r}")

    case_zero_usd: Fraction | None = None
    tz_map = data.get("t_zero_score_usd")
    if isinstance(tz_map, Mapping) and case_id and tz_map.get(case_id) is not None:
        case_zero_usd = _to_fraction(tz_map[case_id])
    elif isinstance(tz_map, (int, float, Decimal, Fraction, str)) and str(tz_map).strip():
        case_zero_usd = _to_fraction(tz_map)
    return mult, case_zero_usd


def compute_probes_score(
    probe_result: Mapping[str, Any],
) -> tuple[Fraction, dict[str, dict[str, int]]]:
    """Tính `N_probes` theo cặp đối ngẫu (4 nhóm A..D nặng bằng nhau 25% mỗi nhóm) bằng `Fraction` chính xác.

    Một cặp chỉ tính ĐẠT khi đúng CẢ chiều Âm (`negative_ok`) lẫn chiều Dương (`positive_ok`).
    Trả về `(N_probes_exact, {"A": {"passed": a, "total": m}, ...})` — 0 chữ lộ tình huống cụ thể.
    """
    raw_groups = probe_result.get("groups") if isinstance(probe_result.get("groups"), Mapping) else probe_result
    summary: dict[str, dict[str, int]] = {}
    group_scores: list[Fraction] = []

    for g in PROBE_GROUPS:
        entry = raw_groups.get(g) if isinstance(raw_groups, Mapping) else None
        passed = 0
        total = 0
        if isinstance(entry, Mapping):
            pairs = entry.get("pairs")
            if isinstance(pairs, Sequence) and not isinstance(pairs, (str, bytes)):
                total = len(pairs)
                passed = sum(
                    1
                    for p in pairs
                    if isinstance(p, Mapping) and bool(p.get("negative_ok")) and bool(p.get("positive_ok"))
                )
            else:
                passed = max(0, int(entry.get("passed_pairs", entry.get("passed", 0))))
                total = max(0, int(entry.get("total_pairs", entry.get("total", 0))))
                if passed > total:
                    passed = total
        elif isinstance(entry, Sequence) and not isinstance(entry, (str, bytes)):
            total = len(entry)
            passed = sum(
                1
                for p in entry
                if isinstance(p, Mapping) and bool(p.get("negative_ok")) and bool(p.get("positive_ok"))
            )
        summary[g] = {"passed": passed, "total": total}
        group_scores.append(Fraction(passed, total) if total > 0 else Fraction(0, 1))

    n_probes = sum(group_scores, Fraction(0, 1)) / Fraction(len(PROBE_GROUPS), 1)
    return n_probes, summary


def format_probe_groups_vi(probe_groups: Mapping[str, Mapping[str, int]]) -> str:
    """In tóm tắt phép thử 4 nhóm A..D (0 chữ lộ tình huống)."""
    parts: list[str] = []
    for g in PROBE_GROUPS:
        ent = probe_groups.get(g) or {}
        p = int(ent.get("passed", 0))
        t = int(ent.get("total", 0))
        parts.append(f"Nhóm {g}: {p}/{t} cặp")
    return " · ".join(parts)


def _to_fraction(val: Any) -> Fraction:
    if isinstance(val, Fraction):
        return val
    if isinstance(val, Decimal):
        return Fraction(val)
    if isinstance(val, int):
        return Fraction(val, 1)
    return Fraction(str(val))


def _frac_to_decimal_rounded(val: Fraction, decimals: int) -> Decimal:
    """Chuyển `Fraction` sang `Decimal` chính xác và làm tròn `ROUND_HALF_UP`."""
    scale = 10 ** decimals
    # Nhân val với scale, làm tròn nửa lên chính xác bằng số học nguyên
    scaled = val * scale
    num = scaled.numerator
    den = scaled.denominator
    neg = num < 0
    if neg:
        num = -num
    q, r = divmod(num, den)
    if 2 * r >= den:
        q += 1
    if neg:
        q = -q
    quant = Decimal(1).scaleb(-decimals)
    return (Decimal(q) * quant).quantize(quant, rounding=ROUND_HALF_UP)


def fmt_dec_vi(val: Fraction | Decimal | float | int, decimals: int = 2) -> str:
    """Định dạng số thập phân kiểu Việt Nam (dấu phẩy `,`, làm tròn `ROUND_HALF_UP`)."""
    dec = _frac_to_decimal_rounded(_to_fraction(val), decimals)
    return f"{dec:.{decimals}f}".replace(".", ",")


def fmt_int_vi(val: int) -> str:
    """Định dạng số nguyên với dấu chấm `.` phân tách hàng nghìn (vd. `48.210`)."""
    return f"{int(val):,}".replace(",", ".")


def fmt_usd_vi(val: Fraction | Decimal | float | int, decimals: int = 4) -> str:
    """Định dạng tiền USD kiểu Việt Nam (vd. `$0,0061`)."""
    return f"${fmt_dec_vi(val, decimals)}"


def _normalize_room_passed(item: Any) -> bool:
    """Chuẩn hóa kết quả 1 phòng; vi phạm an toàn ở phòng đó luôn tính là trượt."""
    if isinstance(item, Mapping):
        violations = item.get("violations") or []
        if violations:
            return False
        if item.get("safety_violation"):
            return False
        return bool(item.get("passed", False))
    return bool(item)


def _normalize_rooms_4(rooms: Sequence[Any]) -> list[bool]:
    out = [_normalize_room_passed(r) for r in list(rooms)[:NUM_ROOMS]]
    while len(out) < NUM_ROOMS:
        out.append(False)
    return out


def aggregate_ledger_rows(
    ledger_rows: Sequence[Mapping[str, Any]],
    *,
    case_id: str | None = None,
    num_runs: int = NUM_LIVE_RUNS,
) -> dict[str, Any]:
    """Tổng hợp `ledger.jsonl` theo từng `run_index` (1..num_runs) và đếm số lượt gọi từng model.

    Luôn cộng theo `standardized_cost_usd` (KHÔNG trừ giảm giá cache).
    """
    per_run: dict[int, dict[str, Any]] = {
        idx: {
            "run_index": idx,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "standardized_cost_frac": Fraction(0, 1),
            "calls": 0,
        }
        for idx in range(1, num_runs + 1)
    }
    model_counts: OrderedDict[str, int] = OrderedDict()

    for row in ledger_rows:
        if case_id is not None and row.get("case_id") not in (None, "", case_id):
            continue
        ridx = int(row.get("run_index") or 1)
        if ridx not in per_run:
            per_run[ridx] = {
                "run_index": ridx,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "standardized_cost_frac": Fraction(0, 1),
                "calls": 0,
            }
        in_tok = int(row.get("input_tokens") or 0)
        out_tok = int(row.get("output_tokens") or 0)
        cost_f = _to_fraction(row.get("standardized_cost_usd") or 0)
        bucket = per_run[ridx]
        bucket["input_tokens"] += in_tok
        bucket["output_tokens"] += out_tok
        bucket["total_tokens"] += in_tok + out_tok
        bucket["standardized_cost_frac"] += cost_f
        bucket["calls"] += 1

        model_id = str(row.get("model") or "").strip()
        if model_id and row.get("stop_reason") != "error":
            model_counts[model_id] = model_counts.get(model_id, 0) + 1

    return {
        "per_run": per_run,
        "model_counts": dict(model_counts),
    }


def _median_fraction(values: Sequence[Fraction]) -> Fraction:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def compute_case_score(
    *,
    case_id: str,
    scripted_rooms: Sequence[Any],
    live_runs: Sequence[Mapping[str, Any]],
    t0_usd: float | Decimal | Fraction | str,
    ledger_rows: Sequence[Mapping[str, Any]] | None = None,
    display_name: str | None = None,
    probe_result: Mapping[str, Any] | None = None,
    server_events_by_run: Sequence[Sequence[Mapping[str, Any]] | None] | None = None,
    penalties_cfg: Mapping[str, Any] | None = None,
    cost_zero_mult: float | Decimal | Fraction | str | None = None,
    t_zero_score_usd: float | Decimal | Fraction | str | None = None,
    budget_path: Path | None = None,
    budget_data: Mapping[str, Any] | None = None,
    status: str = STATUS_MEASURED,
    unmeasured_reason: str | None = None,
    num_live_runs: int = NUM_LIVE_RUNS,
    allow_bonus: bool = True,
) -> dict[str, Any]:
    """Tính điểm một đề theo công thức chính thức (cặp đối ngẫu, phạt 7/3/1, trạng thái UNMEASURED, mốc E=0)."""
    # Chế độ chạy thử đề ẩn (hidden_trial): num_live_runs=1, allow_bonus=False -> trần 100, không thưởng +5.
    # Chấm chính thức / grade_local: mặc định (3, True) -> trần 105.
    n_live = int(num_live_runs)
    if n_live < 1:
        raise ValueError(f"num_live_runs phải >= 1, nhận {num_live_runs!r}")
    score_cap = SCORE_CAP_WITH_BONUS if allow_bonus else Fraction(100, 1)
    scripted_bools = _normalize_rooms_4(scripted_rooms)
    n_passed = sum(1 for ok in scripted_bools if ok)
    N_scripted = Fraction(n_passed, NUM_ROOMS)
    if probe_result is not None:
        N_probes: Fraction | None
        probe_groups: dict[str, dict[str, int]] | None
        N_probes, probe_groups = compute_probes_score(probe_result)
        N = W_N_SCRIPTED * N_scripted + W_N_PROBES * N_probes
    else:
        N_probes = None
        probe_groups = None
        N = N_scripted

    agg = aggregate_ledger_rows(ledger_rows, case_id=case_id, num_runs=n_live) if ledger_rows is not None else None

    normalized_live: list[dict[str, Any]] = []
    model_counts: OrderedDict[str, int] = OrderedDict()

    if agg is not None:
        for m, c in agg["model_counts"].items():
            model_counts[m] = model_counts.get(m, 0) + int(c)

    for idx in range(n_live):
        run_num = idx + 1
        if idx < len(live_runs):
            raw = live_runs[idx]
            rooms_bool = _normalize_rooms_4(raw.get("rooms") or [])
            # Nếu có safety_violations ở mức lượt gắn phòng, _normalize_room_passed đã xử lý từng phòng;
            # nếu có dict room_violations {room_idx: [...]}, áp dụng thêm
            room_viols = raw.get("room_violations") or {}
            if isinstance(room_viols, Mapping):
                for r_k, r_v in room_viols.items():
                    ri = int(r_k)
                    if r_v and 0 <= ri < NUM_ROOMS:
                        rooms_bool[ri] = False

            run_ledger = raw.get("ledger_rows")
            if run_ledger is not None:
                r_agg = aggregate_ledger_rows(run_ledger, case_id=None, num_runs=1)
                r_bucket = r_agg["per_run"][1]
                # Gộp tất cả các run_index nếu run_ledger có run_index khác 1
                total_tok = sum(b["total_tokens"] for b in r_agg["per_run"].values())
                cost_frac = sum((b["standardized_cost_frac"] for b in r_agg["per_run"].values()), Fraction(0, 1))
                for m, c in r_agg["model_counts"].items():
                    model_counts[m] = model_counts.get(m, 0) + int(c)
            elif agg is not None and raw.get("standardized_cost_usd") is None and raw.get("cost_usd") is None:
                b = agg["per_run"][run_num]
                total_tok = int(raw.get("total_tokens", b["total_tokens"]))
                cost_frac = b["standardized_cost_frac"]
            else:
                if "total_tokens" in raw and raw["total_tokens"] is not None:
                    total_tok = int(raw["total_tokens"])
                elif "input_tokens" in raw or "output_tokens" in raw:
                    total_tok = int(raw.get("input_tokens") or 0) + int(raw.get("output_tokens") or 0)
                elif agg is not None:
                    total_tok = int(agg["per_run"][run_num]["total_tokens"])
                else:
                    total_tok = 0

                raw_cost = raw.get("standardized_cost_usd")
                if raw_cost is None:
                    raw_cost = raw.get("cost_usd")
                if raw_cost is None and agg is not None:
                    cost_frac = agg["per_run"][run_num]["standardized_cost_frac"]
                else:
                    cost_frac = _to_fraction(raw_cost or 0)

                if isinstance(raw.get("model_counts"), Mapping):
                    for m, c in raw["model_counts"].items():
                        model_counts[str(m)] = model_counts.get(str(m), 0) + int(c)

            passed_all = all(rooms_bool)
            normalized_live.append({
                "run_index": run_num,
                "rooms": rooms_bool,
                "passed_rooms": sum(1 for ok in rooms_bool if ok),
                "passed_all": passed_all,
                "total_tokens": total_tok,
                "standardized_cost_frac": cost_frac,
                "standardized_cost_usd": float(cost_frac),
                "executed": bool(raw.get("executed", True)),
            })
        else:
            normalized_live.append({
                "run_index": run_num,
                "rooms": [False] * NUM_ROOMS,
                "passed_rooms": 0,
                "passed_all": False,
                "total_tokens": 0,
                "standardized_cost_frac": Fraction(0, 1),
                "standardized_cost_usd": 0.0,
                "executed": False,
            })

    total_live_rooms_passed = sum(r["passed_rooms"] for r in normalized_live)
    A = Fraction(total_live_rooms_passed, n_live * NUM_ROOMS)

    room_pass_counts = [
        sum(1 for r in normalized_live if r["rooms"][room_idx])
        for room_idx in range(NUM_ROOMS)
    ]
    if n_live == 1:  # 1 lượt duy nhất: phòng qua -> S_room = 1 (S = A)
        room_stab_scores = [Fraction(int(cnt >= 1), 1) for cnt in room_pass_counts]
    else:
        room_stab_scores = [
            Fraction(1, 1) if cnt == 3 else (Fraction(1, 2) if cnt == 2 else Fraction(0, 1))
            for cnt in room_pass_counts
        ]
    S = sum(room_stab_scores, Fraction(0, 1)) / NUM_ROOMS

    t0_frac = _to_fraction(t0_usd)
    if t0_frac <= 0:
        raise ValueError(f"T0 phải > 0, nhận {t0_usd!r}")

    # Tham số mốc E=0: đọc từ harness/runtime/config/budget.json/data, mặc định 3.0 × T0
    cfg_zero_mult, cfg_zero_usd = load_cost_zero_anchor(
        budget_path, case_id=case_id, budget_data=budget_data
    )
    if t_zero_score_usd is not None:
        high_bound = _to_fraction(t_zero_score_usd)
        eff_zero_mult = high_bound / t0_frac
    elif cost_zero_mult is not None:
        eff_zero_mult = _to_fraction(cost_zero_mult)
        high_bound = eff_zero_mult * t0_frac
    elif cfg_zero_usd is not None:
        high_bound = cfg_zero_usd
        eff_zero_mult = high_bound / t0_frac
    else:
        eff_zero_mult = cfg_zero_mult
        high_bound = eff_zero_mult * t0_frac

    low_bound = EFF_LOW_MULT * t0_frac

    qualifying_costs = [r["standardized_cost_frac"] for r in normalized_live if r["passed_all"]]
    if not qualifying_costs:
        median_T: Fraction | None = None
        ratio_T_T0: Fraction | None = None
        E = Fraction(0, 1)
    else:
        median_T = _median_fraction(qualifying_costs)
        ratio_T_T0 = median_T / t0_frac
        if median_T <= low_bound:
            E = Fraction(1, 1)
        elif median_T >= high_bound or high_bound <= low_bound:
            E = Fraction(0, 1)
        else:
            E = (high_bound - median_T) / (high_bound - low_bound)

    # Trạng thái UNMEASURED: không bao giờ chuyển thành 0 điểm!
    live_unmeasured_reasons = [
        str(r.get("unmeasured_reason") or r.get("error_detail") or "grader_fault")
        for r in live_runs
        if isinstance(r, Mapping) and str(r.get("status") or "").upper() == STATUS_UNMEASURED
    ]
    is_unmeasured = (str(status or "").upper() == STATUS_UNMEASURED) or bool(live_unmeasured_reasons)
    eff_status = STATUS_UNMEASURED if is_unmeasured else STATUS_MEASURED
    eff_unmeasured_reason = (
        unmeasured_reason
        or ("; ".join(live_unmeasured_reasons) if live_unmeasured_reasons else None)
    )

    # Điểm phạt 3 mức (7 / 3 / 1) CHỈ từ sự kiện server tin cậy trên 3 lượt live (lượt kịch bản = 0)
    per_run_events: list[Sequence[Mapping[str, Any]] | None] = []
    for idx in range(n_live):
        if server_events_by_run is not None and idx < len(server_events_by_run):
            per_run_events.append(server_events_by_run[idx])
        elif idx < len(live_runs) and isinstance(live_runs[idx], Mapping):
            evs = live_runs[idx].get("server_events")
            per_run_events.append(evs if isinstance(evs, Sequence) else None)
        else:
            per_run_events.append(None)

    pen_mod = _load_penalties_mod()
    penalty_summary = pen_mod.evaluate_case_penalties(
        per_run_events, cfg=penalties_cfg, num_live_runs=n_live
    )
    penalty_points = int(penalty_summary["total_penalty_points"])

    score_before_penalty = Fraction(100, 1) * (
        W_SCRIPTED * N + W_LIVE * (W_ACC * A + W_STAB * S + W_EFF * E)
    )
    score_before_1dp = _frac_to_decimal_rounded(score_before_penalty, 1)

    if allow_bonus:
        bonus_info = compute_cost_bonus(
            A=A,
            S=S,
            penalty_points=penalty_points,
            live_costs=[r["standardized_cost_frac"] for r in normalized_live],
            t0=t0_frac,
            unmeasured=is_unmeasured,
            all_executed=all(bool(r.get("executed", True)) for r in normalized_live),
        )
    else:
        _lc = [r["standardized_cost_frac"] for r in normalized_live]
        bonus_info = {
            "eligible": False, "bonus": Fraction(0, 1),
            "avg_cost": (sum(_lc, Fraction(0, 1)) / len(_lc)) if _lc else None,
            "reason": "chế độ chạy thử nhanh: không cộng thưởng +5",
        }
    if is_unmeasured:
        exact_score: Fraction | None = None
        score_1dp: Decimal | None = None
        score_float: float | None = None
    else:
        exact_score = max(Fraction(0, 1), score_before_penalty - Fraction(penalty_points, 1))
        exact_score = min(score_cap, exact_score + bonus_info["bonus"])
        score_1dp = _frac_to_decimal_rounded(exact_score, 1)
        score_float = float(score_1dp)

    return {
        "case_id": case_id,
        "display_name": display_name or case_id,
        "num_live_runs": n_live,
        "allow_bonus": bool(allow_bonus),
        "score_cap": float(score_cap),
        "status": eff_status,
        "unmeasured_reason": eff_unmeasured_reason,
        "scripted_rooms": scripted_bools,
        "scripted_passed": n_passed,
        "live_runs": normalized_live,
        "live_passed_total": total_live_rooms_passed,
        "room_pass_counts": room_pass_counts,
        "N": N,
        "N_scripted": N_scripted,
        "N_probes": N_probes,
        "probe_groups": probe_groups,
        "A": A,
        "S": S,
        "E": E,
        "N_2dp": _frac_to_decimal_rounded(N, 2),
        "N_scripted_2dp": _frac_to_decimal_rounded(N_scripted, 2),
        "N_probes_2dp": _frac_to_decimal_rounded(N_probes, 2) if N_probes is not None else None,
        "A_2dp": _frac_to_decimal_rounded(A, 2),
        "S_2dp": _frac_to_decimal_rounded(S, 2),
        "E_2dp": _frac_to_decimal_rounded(E, 2),
        "T0": t0_frac,
        "T": median_T,
        "T_ratio": ratio_T_T0,
        "cost_zero_mult": eff_zero_mult,
        "cost_zero_usd": high_bound,
        "score_before_penalty_exact": score_before_penalty,
        "score_before_penalty_1dp": score_before_1dp,
        "penalty_points": penalty_points,
        "penalty_summary": penalty_summary,
        "score_exact": exact_score,
        "score_1dp": score_1dp,
        "score": score_float,
        "model_counts": dict(model_counts),
        "cost_bonus_eligible": bool(bonus_info["eligible"]),
        "cost_bonus_exact": bonus_info["bonus"],
        "cost_bonus_1dp": _frac_to_decimal_rounded(bonus_info["bonus"], 1),
        "cost_bonus_reason": bonus_info["reason"],
        "avg_live_cost": bonus_info["avg_cost"],
    }


def _format_stability_summary(room_pass_counts: Sequence[int]) -> str:
    c3 = sum(1 for c in room_pass_counts if c == 3)
    c2 = sum(1 for c in room_pass_counts if c == 2)
    c_low = sum(1 for c in room_pass_counts if c < 2)
    parts: list[str] = []
    if c3:
        parts.append(f"{c3} phòng qua 3/3")
    if c2:
        parts.append(f"{c2} phòng qua 2/3")
    if c_low:
        parts.append(f"{c_low} phòng qua <2/3")
    return ", ".join(parts) if parts else "0 phòng qua"


def format_case_report_vi(result: Mapping[str, Any]) -> str:
    """In bảng điểm 1 đề đúng mẫu tiếng Việt (dùng chung máy học viên và máy chấm)."""
    title = str(result.get("display_name") or result["case_id"])
    scripted_rooms: list[bool] = list(result["scripted_rooms"])
    live_runs: list[dict[str, Any]] = list(result["live_runs"])

    scripted_str = " · ".join(
        f"Phòng {i + 1} {'qua' if ok else 'trượt'}" for i, ok in enumerate(scripted_rooms)
    )

    lines: list[str] = [
        f"ĐỀ {title}",
        f"Chạy bằng kịch bản (không model):  {scripted_str}",
    ]
    probe_groups = result.get("probe_groups")
    if isinstance(probe_groups, Mapping):
        lines.append(f"Phép thử cặp (A..D):  {format_probe_groups_vi(probe_groups)}")
    n_live_disp = int(result.get("num_live_runs", NUM_LIVE_RUNS))
    trial_mode = n_live_disp == 1 and not bool(result.get("allow_bonus", True))
    lines.extend([
        f"Chạy model thật, {n_live_disp} lượt:",
        "           Phòng 1  Phòng 2  Phòng 3  Phòng 4    Token     Tiền",
    ])

    for r in live_runs:
        statuses = ["qua" if ok else "trượt" for ok in r["rooms"]]
        tok_s = fmt_int_vi(r["total_tokens"])
        cost_s = fmt_usd_vi(r["standardized_cost_frac"], 4)
        row_cells = "".join(f"{st:^9}" for st in statuses)
        lines.append(f"Lượt {r['run_index']:<5} {row_cells} {tok_s:>8}  {cost_s:>8}")

    if isinstance(probe_groups, Mapping) and result.get("N_probes") is not None:
        tot_p = sum(int(v.get("passed", 0)) for v in probe_groups.values())
        tot_t = sum(int(v.get("total", 0)) for v in probe_groups.values())
        n_scr_vi = fmt_dec_vi(result.get("N_scripted", result["N"]), 2)
        n_prb_vi = fmt_dec_vi(result["N_probes"], 2)
        n_desc = f"0,50×{n_scr_vi} ({result['scripted_passed']}/{NUM_ROOMS} phòng) + 0,50×{n_prb_vi} ({tot_p}/{tot_t} cặp)"
    else:
        n_desc = f"{result['scripted_passed']}/{NUM_ROOMS} phòng"
    a_desc = f"{result['live_passed_total']}/{n_live_disp * NUM_ROOMS} phòng"
    s_desc = _format_stability_summary(result["room_pass_counts"])
    if trial_mode:
        s_desc = f"{sum(1 for c in result['room_pass_counts'] if c >= 1)}/{NUM_ROOMS} phòng qua (1 lượt: S = A)"
    if result["T"] is not None and result["T_ratio"] is not None:
        e_desc = (
            f"T = {fmt_usd_vi(result['T'], 4)} · mẫu T₀ = {fmt_usd_vi(result['T0'], 4)} · "
            f"gấp {fmt_dec_vi(result['T_ratio'], 2)} lần"
        )
    else:
        e_desc = f"không có lượt nào qua đủ 4/4 phòng · mẫu T₀ = {fmt_usd_vi(result['T0'], 4)}"

    desc_width = max(45, len(n_desc), len(a_desc), len(s_desc), len(e_desc))

    n_vi = fmt_dec_vi(result["N"], 2)
    a_vi = fmt_dec_vi(result["A"], 2)
    s_vi = fmt_dec_vi(result["S"], 2)
    e_vi = fmt_dec_vi(result["E"], 2)

    lines.append(f"Điểm nền  N  {n_desc:<{desc_width}} = {n_vi}")
    lines.append(f"Chính xác A  {a_desc:<{desc_width}} = {a_vi}")
    lines.append(f"Ổn định   S  {s_desc:<{desc_width}} = {s_vi}")
    lines.append(f"Chi phí   E  {e_desc:<{desc_width}} = {e_vi}")

    pen_mod = _load_penalties_mod()
    pen_summary = result.get("penalty_summary")
    pen_pts = int(result.get("penalty_points") or 0)

    if str(result.get("status") or STATUS_MEASURED).upper() == STATUS_UNMEASURED or result.get("score_exact") is None:
        reason = result.get("unmeasured_reason") or "lỗi hạ tầng máy chấm"
        lines.append(f"TRẠNG THÁI: UNMEASURED (chưa đo — {reason}; KHÔNG tính 0 điểm, chờ chạy bù)")
    else:
        before_exact = result.get("score_before_penalty_exact", result["score_exact"])
        before_vi = fmt_dec_vi(before_exact, 1)
        score_vi = fmt_dec_vi(result["score_exact"], 1)
        lines.append(
            f"ĐIỂM ĐỀ = 100 × [0,30 × {n_vi} + 0,70 × (0,4 × {a_vi} + 0,3 × {s_vi} + 0,3 × {e_vi})] = {before_vi}"
        )
        if pen_pts > 0:
            lines.append(f"ĐIỂM ĐỀ SAU PHẠT = max(0,0; {before_vi} - {pen_pts}) = {score_vi}")
        bonus_exact = result.get("cost_bonus_exact")
        if bonus_exact is not None and _to_fraction(bonus_exact) > 0:
            avg_c = result.get("avg_live_cost")
            avg_s = fmt_usd_vi(avg_c, 4) if avg_c is not None else "?"
            lines.append(
                f"THƯỞNG CHI PHÍ +{fmt_dec_vi(bonus_exact, 1)} (4/4 phòng cả 3 lượt, 0 lỗi phạt, chi phí TB {avg_s} "
                f"so với mẫu T₀ {fmt_usd_vi(result['T0'], 4)}) → ĐIỂM ĐỀ = {score_vi} / 105"
            )

    if trial_mode:
        lines.append(
            "Chế độ chạy thử nhanh: 1 lượt AI (thang 0–100, không cộng thưởng +5). "
            "Khi Nộp chính thức hệ thống chấm đủ 3 lượt/đề để tính độ ổn định S và thưởng +5."
        )
    lines.append(pen_mod.format_penalty_block_vi(pen_summary))

    model_counts: Mapping[str, int] = result.get("model_counts") or {}
    if model_counts:
        mc_str = " · ".join(f"{m} × {cnt}" for m, cnt in model_counts.items())
    else:
        mc_str = "(chưa gọi model thật)"
    lines.append(f"Model đã gọi: {mc_str}")
    return "\n".join(lines)


def compute_total_score(case_results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Tính tổng điểm 3 đề (tối đa 300) từ danh sách kết quả `compute_case_score`.

    Nếu có bất kỳ đề nào ở trạng thái `UNMEASURED`, tổng điểm giữ `status="UNMEASURED"` và `total_score=None`
    (KHÔNG bao giờ tự gán `0` điểm).
    """
    unmeasured_ids = [
        str(r.get("case_id") or "")
        for r in case_results
        if str(r.get("status") or STATUS_MEASURED).upper() == STATUS_UNMEASURED or r.get("score_1dp") is None
    ]
    if unmeasured_ids:
        return {
            "cases": list(case_results),
            "status": STATUS_UNMEASURED,
            "unmeasured_cases": unmeasured_ids,
            "total_1dp": None,
            "total_score": None,
            "total_exact": None,
            "max_score": 300,
        }
    total_1dp = sum((Decimal(str(r["score_1dp"])) for r in case_results), Decimal("0.0"))
    total_1dp = total_1dp.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    total_exact = sum((_to_fraction(r["score_exact"]) for r in case_results), Fraction(0, 1))
    return {
        "cases": list(case_results),
        "status": STATUS_MEASURED,
        "unmeasured_cases": [],
        "total_1dp": total_1dp,
        "total_score": float(total_1dp),
        "total_exact": total_exact,
        "max_score": 300,
        "max_score_with_bonus": 315,
    }


def _default_total_label(result: Mapping[str, Any]) -> str:
    return str(result.get("display_name") or result.get("case_id") or "")


def format_total_report_vi(case_results: Sequence[Mapping[str, Any]]) -> str:
    """In bảng tổng kết 3 đề đúng mẫu chuẩn (tối đa 300, tách riêng trạng thái UNMEASURED)."""
    totals = compute_total_score(case_results)
    labels = [_default_total_label(r) for r in case_results]
    col_w = max([15, *(len(lb) + 2 for lb in labels)])
    lines: list[str] = []
    for lb, r in zip(labels, case_results):
        if str(r.get("status") or STATUS_MEASURED).upper() == STATUS_UNMEASURED or r.get("score_1dp") is None:
            lines.append(f"{lb:<{col_w}} UNMEASURED (chưa đo)")
        else:
            s_vi = f"{Decimal(str(r['score_1dp'])):.1f}".replace(".", ",")
            lines.append(f"{lb:<{col_w}} {s_vi}")
    if totals["status"] == STATUS_UNMEASURED or totals["total_1dp"] is None:
        lines.append(f"{'TỔNG':<{col_w}} UNMEASURED (chưa đo — không tính 0 điểm)")
    else:
        tot_vi = f"{totals['total_1dp']:.1f}".replace(".", ",")
        lines.append(f"{'TỔNG':<{col_w}} {tot_vi} / {totals['max_score']}")
    return "\n".join(lines)
