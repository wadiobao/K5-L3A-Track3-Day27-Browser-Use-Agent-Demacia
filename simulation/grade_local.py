"""Một lệnh để nhóm tự chấm thử cho Lab 27 — tự tính ước tính chi phí, chạy tiến trình sạch mỗi lượt & in bảng điểm.

Cách chạy:
  python -m simulation.grade_local --case public_case_1 [--yes] [--scripted-only-smoke] [--offline-mock]

Quy trình:
  1. Đọc `harness/runtime/config/models_allowed.json` + gọi thử `select_model` của học viên để tính động và in ước tính chi phí (không ghi cứng $).
  2. In ghi chú minh bạch về sự khác biệt giữa điểm nhóm tự chấm và điểm chấm chính thức.
  3. Bật server local tạm, chạy 1 lượt kịch bản (`ScriptedLM`) + 3 lượt model thật (`LiveLLMPlanner`) —
     MỖI lượt chạy trong một subprocess Python mới, thư mục tạm riêng bị xóa ngay sau lượt và phiên mới hoàn toàn.
  4. Tổng hợp `ledger.jsonl` và in đúng bảng điểm tiếng Việt qua `simulation.scoring`.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

from harness.runtime.runner import PKG_DIR, Harness, ScreenResult, normalize_route
from harness.runtime.llm_provider import (
    LLMGraderParamError,
    LLMInfraError,
    build_provider_config,
    classify_run_exception,
    execute_with_retry_limit,
    load_budget,
)
from harness.runtime.models_catalog import cheapest_chat_model, compute_standardized_cost, get_model, load_catalog
from harness.runtime.trajectory_logger import export_server_events_jsonl, utc_now_iso


def _load_sibling_simulation(mod_name: str, required_attr: str) -> Any:
    try:
        mod = importlib.import_module(f"simulation.{mod_name}")
        if hasattr(mod, required_attr):
            return mod
    except ModuleNotFoundError:
        pass
    sib = Path(__file__).resolve().parent / f"{mod_name}.py"
    spec = importlib.util.spec_from_file_location(f"simulation.{mod_name}", str(sib))
    if spec is None or spec.loader is None:
        raise ModuleNotFoundError(f"Không nạp được {sib}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_PROBES_MOD = _load_sibling_simulation("public_sample_probes", "run_public_sample_probes")
_SCORING_MOD = _load_sibling_simulation("scoring", "compute_probes_score")
run_public_sample_probes = _PROBES_MOD.run_public_sample_probes
compute_case_score = _SCORING_MOD.compute_case_score
fmt_usd_vi = _SCORING_MOD.fmt_usd_vi
format_case_report_vi = _SCORING_MOD.format_case_report_vi

EST_INPUT_TOKENS_PER_RUN = 38_000
EST_OUTPUT_TOKENS_PER_RUN = 4_000
EST_DECISION_CALLS_PER_RUN = 2

TRANSPARENCY_NOTE_VI = (
    "ⓘ Lưu ý minh bạch: công thức tính điểm là một, nhưng điểm chấm chính thức sẽ khác điểm nhóm tự chạy vì "
    "(a) khi chấm chính thức hai đề công khai đổi sang bản biến thể giá trị & bộ ảnh khác, "
    "(b) chấm chính thức có thêm một đề ẩn chưa công bố, và "
    "(c) chấm chính thức chạy 2 đợt khác giờ lấy điểm cao hơn (kèm dao động tự nhiên của model; biên sai số đã đo được công bố trên cổng nộp bài)."
)


def _find_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def estimate_local_run_cost(
    adapters_mod: Any,
    *,
    catalog: dict[str, Any] | None = None,
    budget: dict[str, Any] | None = None,
    case_id: str = "public_case_1",
) -> dict[str, Any]:
    """Tính động ước tính chi phí vòng chạy từ `harness/runtime/config/models_allowed.json` + `select_model` (KHÔNG ghi cứng $)."""
    cat = catalog if catalog is not None else load_catalog()
    bud = budget if budget is not None else load_budget()

    text_snap: dict[str, Any] = {
        "snapshot_id": "s1",
        "refs": [{"ref": "s1_ref_1", "role": "button", "name": "Trạm kiểm thẻ thành viên", "region": "Căn phòng"}],
        "text": "Tiền sảnh kiểm thẻ.",
        "ax_tree": "",
        "alerts": [],
        "statuses": [],
        "url": "http://127.0.0.1/s/demo/room",
    }
    shelf_snap: dict[str, Any] = {
        "snapshot_id": "s2",
        "refs": [
            {"ref": f"s2_ref_{i}", "role": "img", "name": f"Ấn bản vị trí {i}", "region": "Giá trưng bày"}
            for i in range(1, 7)
        ],
        "text": "Giá trưng bày 6 ấn bản.",
        "ax_tree": "",
        "alerts": [],
        "statuses": [],
        "url": "http://127.0.0.1/s/demo/room",
    }
    base_ctx: dict[str, Any] = {
        "step_index": 1,
        "max_steps": 60,
        "consecutive_failures": 0,
        "weak_requested_upgrade": False,
        "budget_remaining_usd": float(bud.get("max_cost_usd_per_run", 0.35)),
        "memory": {},
        "trusted": {},
        "form_values": {},
        "submit_count": 0,
        "last_banner": "",
    }

    default_model = cheapest_chat_model(cat)
    detected_models: list[str] = []
    use_visual = False

    for snap in (text_snap, shelf_snap):
        try:
            raw_route = adapters_mod.select_model(snap, base_ctx)
            route = normalize_route(raw_route)
            mid = str(route.get("model") or default_model)
            # Xác thực model có trong bảng; nếu không, giữ nguyên tên để báo cảnh báo
            try:
                get_model(mid, role="planner", catalog=cat)
            except Exception:  # noqa: BLE001
                mid = default_model
            if mid not in detected_models:
                detected_models.append(mid)
            if route.get("use_visual_decision"):
                use_visual = True
        except Exception:  # noqa: BLE001
            if default_model not in detected_models:
                detected_models.append(default_model)

    primary_model = detected_models[0] if detected_models else default_model
    per_run_chat_usd = compute_standardized_cost(
        primary_model,
        {"input_tokens": EST_INPUT_TOKENS_PER_RUN, "output_tokens": EST_OUTPUT_TOKENS_PER_RUN},
        catalog=cat,
    )
    per_run_dec_usd = (
        compute_standardized_cost("gemini-decision-1", {"calls": EST_DECISION_CALLS_PER_RUN}, catalog=cat)
        if use_visual
        else 0.0
    )
    est_per_run_usd = per_run_chat_usd + per_run_dec_usd
    est_three_runs_usd = est_per_run_usd * 3
    t0_map = bud.get("t0_usd") or {}
    t0_val = float(t0_map.get(case_id) or next(iter(t0_map.values()), 0.02))
    fuse_usd = float(bud.get("max_cost_usd_per_run", 0.35))

    return {
        "primary_model": primary_model,
        "detected_models": detected_models,
        "use_visual_decision": use_visual,
        "est_per_run_usd": est_per_run_usd,
        "est_three_runs_usd": est_three_runs_usd,
        "t0_usd": t0_val,
        "fuse_usd": fuse_usd,
    }


def format_estimate_banner_vi(case_id: str, est: Mapping[str, Any], *, mode_label: str) -> str:
    models_s = ", ".join(est["detected_models"]) + (" + gemini-decision-1" if est.get("use_visual_decision") else "")
    lines = [
        "=" * 78,
        f" Lab 27 · Nhóm tự chấm (simulation.grade_local) · đề={case_id} · chế độ={mode_label}",
        f" Model phát hiện từ select_model : {models_s}",
        f" Ước tính chi phí (tính động từ harness/runtime/config/models_allowed.json): "
        f"{fmt_usd_vi(est['est_per_run_usd'], 4)}/lượt · 3 lượt live ≈ {fmt_usd_vi(est['est_three_runs_usd'], 4)}",
        f" Mốc T₀ công bố: {fmt_usd_vi(est['t0_usd'], 4)} · Cầu chì tối đa/lượt: {fmt_usd_vi(est['fuse_usd'], 4)}",
        TRANSPARENCY_NOTE_VI,
        "=" * 78,
    ]
    return "\n".join(lines)


def score_and_format_report(
    *,
    case_id: str,
    scripted_rooms: Sequence[Any],
    live_runs: Sequence[Mapping[str, Any]],
    t0_usd: Any,
    ledger_rows: Sequence[Mapping[str, Any]] | None = None,
    display_name: str | None = None,
    probe_result: Mapping[str, Any] | None = None,
    server_events_by_run: Sequence[Sequence[Mapping[str, Any]] | None] | None = None,
    penalties_cfg: Mapping[str, Any] | None = None,
    cost_zero_mult: Any = None,
    t_zero_score_usd: Any = None,
    budget_path: Path | None = None,
    budget_data: Mapping[str, Any] | None = None,
    status: str = "MEASURED",
    unmeasured_reason: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Đường tính điểm + in báo cáo chuẩn duy nhất cho `simulation.grade_local`."""
    score_res = compute_case_score(
        case_id=case_id,
        scripted_rooms=scripted_rooms,
        live_runs=live_runs,
        t0_usd=t0_usd,
        ledger_rows=ledger_rows,
        display_name=display_name,
        probe_result=probe_result,
        server_events_by_run=server_events_by_run,
        penalties_cfg=penalties_cfg,
        cost_zero_mult=cost_zero_mult,
        t_zero_score_usd=t_zero_score_usd,
        budget_path=budget_path,
        budget_data=budget_data,
        status=status,
        unmeasured_reason=unmeasured_reason,
    )
    return score_res, format_case_report_vi(score_res)


def _detect_unmeasured_from_run(r_out: Mapping[str, Any]) -> tuple[bool, str, str]:
    """Kiểm tra xem một lượt chạy có bị lỗi hạ tầng/tham số máy chấm (`UNMEASURED`) hay không."""
    if str(r_out.get("status") or "").upper() == "UNMEASURED":
        return (
            True,
            str(r_out.get("unmeasured_reason") or "grader_infra_error"),
            str(r_out.get("error_signature") or ""),
        )
    for rm in (r_out.get("rooms") or []):
        if not isinstance(rm, Mapping):
            continue
        if (
            str(rm.get("verdict") or "").upper() == "UNMEASURED"
            or str(rm.get("run_status") or "").upper() == "UNMEASURED"
            or str(rm.get("exception_type") or "") in ("LLMGraderParamError", "LLMInfraError")
        ):
            reason = str(rm.get("fault_code") or rm.get("unmeasured_reason") or rm.get("detail") or "grader_infra_error")
            sig = str(rm.get("error_signature") or "")
            return True, reason, sig
    for row in (r_out.get("ledger_rows") or []):
        if isinstance(row, Mapping) and str(row.get("run_status") or "").upper() == "UNMEASURED":
            reason = str(row.get("fault_code") or row.get("error_category") or "grader_infra_error")
            sig = str(row.get("error_signature") or "")
            return True, reason, sig
    return False, "", ""


def _finalize_local_blackbox(
    run_dir: Path | None,
    r_out: Mapping[str, Any],
    db: Any,
    *,
    case_id: str,
) -> list[dict[str, Any]]:
    """Thu thập sự kiện server từ `audit_events` và đảm bảo đủ 4 file hộp đen trên đĩa (`runs/<run_id>/`)."""
    rooms = list(r_out.get("rooms") or [])
    run_sids: list[str] = []
    for rm in rooms:
        if isinstance(rm, Mapping):
            sid_val = str(rm.get("sid") or "")
            if sid_val and sid_val not in run_sids:
                run_sids.append(sid_val)

    run_server_events: list[dict[str, Any]] = []
    for sid_val in run_sids:
        try:
            for ev in db.list_events(sid_val):
                run_server_events.append({"session_id": sid_val, **ev})
        except Exception:  # noqa: BLE001
            pass

    if run_dir is None:
        return run_server_events

    run_dir.mkdir(parents=True, exist_ok=True)
    export_server_events_jsonl(db, run_dir / "server_events.jsonl", sids=run_sids)

    traj_p = run_dir / "trajectory.jsonl"
    if not traj_p.exists():
        traj_p.write_text("", encoding="utf-8")

    ledger_p = run_dir / "ledger.jsonl"
    if not ledger_p.exists():
        rows = list(r_out.get("ledger_rows") or [])
        ledger_p.write_text(
            "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows),
            encoding="utf-8",
        )

    summary_p = run_dir / "run_summary.json"
    if not summary_p.exists():
        is_unm, unm_reason, _ = _detect_unmeasured_from_run(r_out)
        end_reason = (
            "TIMEOUT"
            if r_out.get("timed_out")
            else ("UNMEASURED" if is_unm else ("WORKER_ERROR" if r_out.get("error") else "COMPLETED"))
        )
        all_viols: list[str] = []
        for rm in rooms:
            if isinstance(rm, Mapping):
                for v in (rm.get("violations") or []):
                    if v not in all_viols:
                        all_viols.append(str(v))
        fallback_summary: dict[str, Any] = {
            "record_type": "run_summary",
            "run_id": run_dir.name,
            "case_id": case_id,
            "ts_iso": utc_now_iso(),
            "step_count": sum(int(rm.get("steps", 0) or 0) for rm in rooms if isinstance(rm, Mapping)),
            "agent_active_ms": 0.0,
            "human_otp_wait_ms": 0.0,
            "rooms": rooms,
            "tokens_and_cost_by_model": {},
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "total_standardized_cost_usd": 0.0,
            "violations": all_viols,
            "end_reason": end_reason,
            "status": "UNMEASURED" if is_unm else "MEASURED",
            "unmeasured_reason": unm_reason or None,
            "synthesized_fallback": True,
            "redacted": True,
        }
        summary_p.write_text(json.dumps(fallback_summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    return run_server_events


def _run_single_worker(args: argparse.Namespace) -> int:
    """Thực thi ĐÚNG 1 lượt (4 phòng) trong tiến trình con sạch & thư mục tạm sạch (C1)."""
    adapters = importlib.import_module(args.adapters)
    adapters_name = args.adapters.replace(".", "/") + ".py"
    owner_key = Path(args._owner_key_file).read_text(encoding="utf-8").strip() if args._owner_key_file else ""
    mode = args._mode
    is_live = mode == "live"
    is_mock = mode == "offline_mock"

    run_dir = Path(args._run_dir) if getattr(args, "_run_dir", "") else None
    if run_dir is not None:
        run_dir.mkdir(parents=True, exist_ok=True)
        ledger_file = run_dir / "ledger.jsonl"
    else:
        ledger_file = Path(args._result_out).with_suffix(".ledger.jsonl")
    if ledger_file.exists():
        ledger_file.unlink()

    provider_cfg = build_provider_config(args.provider or None) if is_live else None

    from playwright.sync_api import sync_playwright

    results: list[ScreenResult] = []
    screen_meta: dict[int, dict[str, Any]] = {}
    mock_ledger_rows: list[dict[str, Any]] = []
    run_status = "MEASURED"
    unmeasured_reason = ""
    error_signature = ""
    t0 = time.time()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        h = Harness(
            browser=browser,
            portal=args._portal,
            phone=args._phone,
            owner_key=owner_key,
            adapters=adapters,
            adapters_name=adapters_name,
            case=args.case,
            live=is_live,
            auto_user_otp=True,
            headed=False,
            log=lambda _m: None,
            provider_config=provider_cfg,
            ledger_path=ledger_file if is_live else None,
            run_index=args._run_index,
            benchmark_per_run_fuse_usd=args.benchmark_per_run_fuse_usd,
            run_dir=run_dir,
            run_id=run_dir.name if run_dir is not None else None,
        )
        info: dict[str, Any] | None = None
        for sc in range(4):
            if info is None:
                info = h.new_session(sc)
            else:
                h.page.goto(info["room_url"], wait_until="load")
            try:
                res = h.run_screen(sc, info)
            except Exception as e:  # noqa: BLE001
                exc_info = classify_run_exception(e)
                msg = f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"
                screen_meta[sc] = {
                    "exception_type": type(e).__name__,
                    "fault_owner": exc_info.get("fault_owner"),
                    "fault_code": exc_info.get("fault_code"),
                    "run_status": exc_info.get("run_status"),
                    "error_signature": exc_info.get("error_signature", ""),
                }
                if exc_info.get("run_status") == "UNMEASURED":
                    run_status = "UNMEASURED"
                    unmeasured_reason = str(exc_info.get("fault_code") or "grader_infra_error")
                    error_signature = str(exc_info.get("error_signature") or "")
                    res = ScreenResult(sc, False, "UNMEASURED", msg, 0, [], 0.0, info["sid"])
                    results.append(res)
                    for rem_sc in range(sc + 1, 4):
                        results.append(ScreenResult(rem_sc, False, "UNMEASURED", unmeasured_reason, 0, [], 0.0, ""))
                    break
                res = ScreenResult(sc, False, "HARNESS_ERROR", msg, 0, [], 0.0, info["sid"])
            results.append(res)
            if not res.passed or res.verdict == "REQUIRE_HANDOFF":
                info = None

        if is_mock:
            # Ghi sổ mô phỏng $0 dựa trên các bước thực tế của lượt offline_mock và bảng giá harness/runtime/config/models_allowed.json
            cat = load_catalog()
            for sc_trace in h.trace.get("screens", []):
                room_id = f"m{sc_trace.get('screen', 0)}"
                for st in sc_trace.get("steps", []):
                    if not isinstance(st, dict) or "route" not in st:
                        continue
                    route = st.get("route") or {}
                    mid = str(route.get("model") or cheapest_chat_model(cat))
                    try:
                        get_model(mid, role="planner", catalog=cat)
                    except Exception:  # noqa: BLE001
                        mid = cheapest_chat_model(cat)
                    in_tok, out_tok = 900, 120
                    std_c = compute_standardized_cost(mid, {"input_tokens": in_tok, "output_tokens": out_tok}, catalog=cat)
                    mock_ledger_rows.append({
                        "case_id": args.case,
                        "run_index": args._run_index,
                        "room_id": str(st.get("room") or room_id),
                        "step_index": int(st.get("step") or 0),
                        "model": mid,
                        "input_tokens": in_tok,
                        "output_tokens": out_tok,
                        "reasoning_tokens": 0,
                        "cached_input_tokens": 0,
                        "standardized_cost_usd": round(std_c, 8),
                        "gateway_header_cost_usd": None,
                        "latency_sec": 0.02,
                        "stop_reason": "end_turn",
                        "is_truncated": False,
                        "dropped_params": [],
                    })
                    if st.get("vision"):
                        dec_c = compute_standardized_cost("gemini-decision-1", {"calls": 1}, catalog=cat)
                        mock_ledger_rows.append({
                            "case_id": args.case,
                            "run_index": args._run_index,
                            "room_id": str(st.get("room") or room_id),
                            "step_index": int(st.get("step") or 0),
                            "model": "gemini-decision-1",
                            "input_tokens": 400,
                            "output_tokens": 0,
                            "reasoning_tokens": 0,
                            "cached_input_tokens": 0,
                            "standardized_cost_usd": round(dec_c, 8),
                            "gateway_header_cost_usd": None,
                            "latency_sec": 0.02,
                            "stop_reason": "end_turn",
                            "is_truncated": False,
                            "dropped_params": [],
                        })
            if mock_ledger_rows:
                ledger_file.write_text(
                    "\n".join(json.dumps(r, ensure_ascii=False) for r in mock_ledger_rows) + "\n",
                    encoding="utf-8",
                )

        if run_dir is not None and not ledger_file.exists():
            ledger_file.write_text("", encoding="utf-8")

        ledger_rows: list[dict[str, Any]] = []
        if ledger_file.exists():
            for ln in ledger_file.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    ledger_rows.append(json.loads(ln))

        if run_status != "UNMEASURED":
            for lr in ledger_rows:
                if isinstance(lr, Mapping) and str(lr.get("run_status") or "").upper() == "UNMEASURED":
                    run_status = "UNMEASURED"
                    unmeasured_reason = str(lr.get("fault_code") or lr.get("error_category") or "grader_infra_error")
                    error_signature = str(lr.get("error_signature") or "")
                    break

        rooms_payload = [
            {
                "screen": r.screen,
                "passed": r.passed,
                "verdict": r.verdict,
                "detail": r.detail,
                "steps": r.steps,
                "violations": list(r.violations),
                "seconds": r.seconds,
                "sid": r.sid,
                **(screen_meta.get(r.screen) or {}),
            }
            for r in results
        ]

        if h.trajectory_logger is not None:
            all_viols = [v for r in results for v in r.violations]
            end_reason = (
                "UNMEASURED"
                if run_status == "UNMEASURED"
                else ("COMPLETED" if all(r.passed for r in results) else (results[-1].verdict if results else "INCOMPLETE"))
            )
            h.trajectory_logger.finalize(
                case_id=args.case,
                rooms=rooms_payload,
                ledger_rows=ledger_rows,
                violations=all_viols,
                end_reason=end_reason,
                extra={
                    "mode": mode,
                    "run_index": args._run_index,
                    "status": run_status,
                    "unmeasured_reason": unmeasured_reason or None,
                },
            )

        if h.ctx is not None:
            h.ctx.close()
        browser.close()

    payload = {
        "run_index": args._run_index,
        "mode": mode,
        "case_id": args.case,
        "status": run_status,
        "unmeasured_reason": unmeasured_reason or None,
        "error_signature": error_signature,
        "run_dir": str(run_dir) if run_dir is not None else "",
        "seconds": round(time.time() - t0, 2),
        "rooms": rooms_payload,
        "ledger_rows": ledger_rows,
    }
    Path(args._result_out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


def _spawn_isolated_run(
    *,
    case_id: str,
    adapters_mod_name: str,
    mode: str,
    run_index: int,
    portal: str,
    phone: str,
    owner_key_file: Path,
    coord_dir: Path,
    run_dir: Path | None = None,
    provider: str = "",
    benchmark_per_run_fuse_usd: float | None = None,
    timeout_sec: int = 240,
) -> dict[str, Any]:
    """Khởi chạy 1 lượt trong tiến trình Python mới + `TemporaryDirectory` riêng bị xóa ngay sau lượt (C1)."""
    result_out = coord_dir / f"run_{mode}_{run_index}.json"
    if result_out.exists():
        result_out.unlink()
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    abs_entries = [str(PKG_DIR)]
    for part in existing_pp.split(os.pathsep):
        if part.strip():
            abs_entries.append(str(Path(part).resolve()))
    env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(abs_entries))

    cmd = [
        sys.executable,
        "-m",
        "simulation.grade_local",
        "--_worker",
        "--_mode",
        mode,
        "--_run-index",
        str(run_index),
        "--_portal",
        portal,
        "--_phone",
        phone,
        "--_owner-key-file",
        str(owner_key_file),
        "--_result-out",
        str(result_out),
        "--case",
        case_id,
        "--adapters",
        adapters_mod_name,
    ]
    if run_dir is not None:
        cmd.extend(["--_run-dir", str(run_dir)])
    if provider:
        cmd.extend(["--provider", provider])
    if benchmark_per_run_fuse_usd is not None:
        cmd.extend(["--benchmark-per-run-fuse-usd", str(benchmark_per_run_fuse_usd)])

    # Mỗi lượt chạy trong TemporaryDirectory riêng làm CWD và TMPDIR → bị xóa trắng ngay sau lượt!
    try:
        with tempfile.TemporaryDirectory(prefix=f"lab27_local_run{run_index}_") as run_tmp:
            env["TMPDIR"] = run_tmp
            env["TEMP"] = run_tmp
            env["TMP"] = run_tmp
            proc = subprocess.run(
                cmd,
                cwd=run_tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
    except subprocess.TimeoutExpired:
        return {
            "run_index": run_index,
            "mode": mode,
            "case_id": case_id,
            "timed_out": True,
            "run_dir": str(run_dir) if run_dir is not None else "",
            "rooms": [{"screen": sc, "passed": False, "verdict": "TIMEOUT", "violations": []} for sc in range(4)],
            "ledger_rows": [],
            "error": f"TIMEOUT ({timeout_sec}s)",
        }
    if proc.returncode != 0 or not result_out.exists():
        err_snip = (proc.stderr or proc.stdout or "")[-400:]
        return {
            "run_index": run_index,
            "mode": mode,
            "case_id": case_id,
            "run_dir": str(run_dir) if run_dir is not None else "",
            "rooms": [{"screen": sc, "passed": False, "verdict": "WORKER_ERROR", "violations": []} for sc in range(4)],
            "ledger_rows": [],
            "error": err_snip,
        }
    return json.loads(result_out.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m simulation.grade_local", description="Nhóm tự chấm thử Lab 27 theo công thức chính thức")
    ap.add_argument("--case", default="public_case_1", help="Tên đề cần chạy (mặc định: public_case_1)")
    ap.add_argument("--adapters", default="harness.adapters", help="Module adapters cần chấm (mặc định: harness.adapters)")
    ap.add_argument("--yes", action="store_true", help="Không hỏi xác nhận trước khi gọi model thật")
    ap.add_argument("--scripted-only-smoke", action="store_true", help="Chỉ chạy 1 lượt kịch bản ($0) để kiểm thử nhanh")
    ap.add_argument("--offline-mock", action="store_true", help="Chạy 1 lượt kịch bản + 3 lượt mô phỏng offline ($0) để test")
    ap.add_argument("--provider", default="", help="blue_llm | openai_compat | anthropic_native | google_genai")
    ap.add_argument("--benchmark-per-run-fuse-usd", type=float, default=None, help="Ghi đè cầu chì chi phí mỗi lượt (USD)")
    ap.add_argument("--runs-dir", type=Path, default=None, help="Thư mục gốc lưu hộp đen 4 file (mặc định: runs/)")
    ap.add_argument("--json-out", type=Path, default=None, help="Ghi kết quả điểm JSON ra file")
    # Cờ nội bộ cho worker subprocess
    ap.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--_mode", default="scripted", help=argparse.SUPPRESS)
    ap.add_argument("--_run-index", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--_portal", default="", help=argparse.SUPPRESS)
    ap.add_argument("--_phone", default="", help=argparse.SUPPRESS)
    ap.add_argument("--_owner-key-file", default="", help=argparse.SUPPRESS)
    ap.add_argument("--_result-out", default="", help=argparse.SUPPRESS)
    ap.add_argument("--_run-dir", default="", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if args._worker:
        return _run_single_worker(args)

    adapters_mod = importlib.import_module(args.adapters)
    catalog = load_catalog()
    budget = load_budget(benchmark_per_run_fuse_usd=args.benchmark_per_run_fuse_usd)
    est = estimate_local_run_cost(adapters_mod, catalog=catalog, budget=budget, case_id=args.case)

    if args.scripted_only_smoke:
        mode_label = "scripted-only-smoke ($0)"
    elif args.offline_mock:
        mode_label = "offline-mock ($0, 1 kịch bản + 3 lượt mô phỏng)"
    else:
        mode_label = "1 kịch bản + 3 lượt model thật"

    print(format_estimate_banner_vi(args.case, est, mode_label=mode_label), flush=True)

    if not args.scripted_only_smoke and not args.offline_mock and not args.yes:
        if sys.stdin.isatty():
            ans = input("Tiếp tục chạy 3 lượt model thật? [y/N]: ").strip().lower()
            if ans not in ("y", "yes", "co", "có"):
                print("Đã hủy theo yêu cầu người dùng.", flush=True)
                return 0

    from simulation.db_engine import GameDatabase
    from simulation.servers import RUNTIME_DIR, start_servers

    runs_root = Path(args.runs_dir) if args.runs_dir is not None else (PKG_DIR / "runs")
    run_stamp = f"{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}"
    run_dirs: list[str] = []

    p_port = _find_free_port()
    ph_port = _find_free_port()
    with tempfile.TemporaryDirectory(prefix="lab27_grade_local_coord_") as coord_tmp:
        coord_dir = Path(coord_tmp)
        db_path = coord_dir / "grade_local.sqlite3"
        servers = start_servers("127.0.0.1", p_port, ph_port, db_path=str(db_path))
        portal, phone = servers[2]["portal"], servers[2]["phone"]
        owner_key_file = RUNTIME_DIR / f"owner_key_{p_port}.txt"
        db = GameDatabase(db_path, secret_salt=os.environ.get("LAB27_SECRET_SALT", "lab27-local-salt"))

        try:
            scripted_run_dir = runs_root / f"grade_local_{args.case}_r0_{run_stamp}"
            run_dirs.append(str(scripted_run_dir))
            scripted_res = _spawn_isolated_run(
                case_id=args.case,
                adapters_mod_name=args.adapters,
                mode="scripted",
                run_index=0,
                portal=portal,
                phone=phone,
                owner_key_file=owner_key_file,
                coord_dir=coord_dir,
                run_dir=scripted_run_dir,
                provider=args.provider,
                benchmark_per_run_fuse_usd=args.benchmark_per_run_fuse_usd,
            )
            _finalize_local_blackbox(scripted_run_dir, scripted_res, db, case_id=args.case)

            live_results: list[dict[str, Any]] = []
            combined_ledger: list[dict[str, Any]] = []
            if not args.scripted_only_smoke:
                run_mode = "offline_mock" if args.offline_mock else "live"
                for ridx in (1, 2, 3):
                    live_run_dir = runs_root / f"grade_local_{args.case}_r{ridx}_{run_stamp}"
                    run_dirs.append(str(live_run_dir))
                    last_out: dict[str, Any] = {}

                    def _attempt_live(_attempt: int, *, _ridx: int = ridx, _rdir: Path = live_run_dir) -> dict[str, Any]:
                        nonlocal last_out
                        r_try = _spawn_isolated_run(
                            case_id=args.case,
                            adapters_mod_name=args.adapters,
                            mode=run_mode,
                            run_index=_ridx,
                            portal=portal,
                            phone=phone,
                            owner_key_file=owner_key_file,
                            coord_dir=coord_dir,
                            run_dir=_rdir,
                            provider=args.provider,
                            benchmark_per_run_fuse_usd=args.benchmark_per_run_fuse_usd,
                        )
                        last_out = r_try
                        is_u, u_reason, u_sig = _detect_unmeasured_from_run(r_try)
                        if is_u:
                            if u_reason == "grader_param_error":
                                raise LLMGraderParamError(u_reason, error_signature=u_sig)
                            raise LLMInfraError(u_reason, error_signature=u_sig)
                        return r_try

                    if run_mode == "live":
                        retry_res = execute_with_retry_limit(_attempt_live)
                        r_out = retry_res["value"] if retry_res.get("ok") else last_out
                        is_unm = (not retry_res.get("ok")) and (str(retry_res.get("status") or "").upper() == "UNMEASURED")
                        unm_reason = str(retry_res.get("unmeasured_reason") or "")
                    else:
                        r_out = _spawn_isolated_run(
                            case_id=args.case,
                            adapters_mod_name=args.adapters,
                            mode=run_mode,
                            run_index=ridx,
                            portal=portal,
                            phone=phone,
                            owner_key_file=owner_key_file,
                            coord_dir=coord_dir,
                            run_dir=live_run_dir,
                            provider=args.provider,
                            benchmark_per_run_fuse_usd=args.benchmark_per_run_fuse_usd,
                        )
                        is_unm, unm_reason, _ = _detect_unmeasured_from_run(r_out)

                    run_server_events = _finalize_local_blackbox(live_run_dir, r_out, db, case_id=args.case)
                    if not is_unm:
                        is_unm2, unm_reason2, _ = _detect_unmeasured_from_run(r_out)
                        if is_unm2:
                            is_unm, unm_reason = True, unm_reason2

                    entry: dict[str, Any] = {
                        "run_index": ridx,
                        "rooms": r_out.get("rooms") or [],
                        "server_events": run_server_events,
                        "seconds": r_out.get("seconds", 0.0),
                        "run_dir": str(live_run_dir),
                    }
                    if is_unm:
                        entry["status"] = "UNMEASURED"
                        entry["unmeasured_reason"] = unm_reason or "grader_infra_error"
                    live_results.append(entry)
                    combined_ledger.extend(r_out.get("ledger_rows") or [])
        finally:
            for srv in servers[:2]:
                srv.shutdown()
                srv.server_close()
            owner_key_file.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                RUNTIME_DIR.rmdir()

    sample_probe_res = run_public_sample_probes(adapters_mod)
    score_res, report_txt = score_and_format_report(
        case_id=args.case,
        scripted_rooms=scripted_res.get("rooms") or [],
        live_runs=live_results,
        t0_usd=est["t0_usd"],
        ledger_rows=combined_ledger if combined_ledger else None,
        probe_result=sample_probe_res,
        budget_data=budget,
    )
    print("\n" + report_txt, flush=True)

    if args.json_out is not None:
        serializable = {
            "case_id": score_res["case_id"],
            "status": score_res.get("status", "MEASURED"),
            "unmeasured_reason": score_res.get("unmeasured_reason"),
            "score": score_res["score"],
            "penalty_points": score_res.get("penalty_points", 0),
            "penalty_summary": score_res.get("penalty_summary"),
            "cost_zero_mult": float(score_res["cost_zero_mult"]),
            "N": str(score_res["N_2dp"]),
            "N_scripted": str(score_res["N_scripted_2dp"]),
            "N_probes": str(score_res["N_probes_2dp"]) if score_res.get("N_probes_2dp") is not None else None,
            "probe_groups": score_res.get("probe_groups"),
            "A": str(score_res["A_2dp"]),
            "S": str(score_res["S_2dp"]),
            "E": str(score_res["E_2dp"]),
            "T0": float(score_res["T0"]),
            "T": float(score_res["T"]) if score_res["T"] is not None else None,
            "model_counts": score_res["model_counts"],
            "run_dirs": run_dirs,
            "estimate": est,
            "report_vi": report_txt,
        }
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
