"""Công cụ đọc & ghép 4 file hộp đen của 1 lượt chạy (`python -m harness.runtime.inspect_run <runs/run_id>`).

Ghép `trajectory.jsonl` với `server_events.jsonl` bằng khóa định danh `(session_id, screen_index, request_seq)`
(không dựa vào đồng hồ hệ thống giữa 2 hộp) và đối chiếu `ledger.jsonl` + `run_summary.json`.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for ln in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict):
                rows.append(obj)
        except Exception:  # noqa: BLE001
            continue
    return rows


def load_run_bundle(run_dir: Path) -> dict[str, Any]:
    """Đọc trọn bộ 4 file hộp đen trong `run_dir` và ghép bước agent với sự kiện server theo khóa định danh."""
    run_dir = Path(run_dir)
    traj_rows = _read_jsonl(run_dir / "trajectory.jsonl")
    ledger_rows = _read_jsonl(run_dir / "ledger.jsonl")
    server_events = _read_jsonl(run_dir / "server_events.jsonl")
    summary_p = run_dir / "run_summary.json"
    summary = json.loads(summary_p.read_text(encoding="utf-8")) if summary_p.is_file() else {}

    header = next((r for r in traj_rows if r.get("record_type") == "run_header"), {})
    steps = [r for r in traj_rows if r.get("record_type") == "agent_step"]

    # Ghép bằng (session_id, screen_index, request_seq) — KHÔNG dựa vào timestamp đồng hồ 2 hộp (F2)
    events_by_key: dict[tuple[str, int, int], list[dict[str, Any]]] = {}
    unmatched_events: list[dict[str, Any]] = []
    for ev in server_events:
        sid = str(ev.get("session_id") or "")
        sc = int(ev.get("screen_index", 0) or 0)
        seq = ev.get("request_seq")
        if sid and seq is not None:
            try:
                key = (sid, sc, int(seq))
                events_by_key.setdefault(key, []).append(ev)
                continue
            except (TypeError, ValueError):
                pass
        unmatched_events.append(ev)

    ledger_by_call: dict[str, dict[str, Any]] = {}
    for lr in ledger_rows:
        cid = str(lr.get("call_id") or lr.get("step_id") or "")
        if cid:
            ledger_by_call[cid] = lr

    joined_steps: list[dict[str, Any]] = []
    for st in steps:
        sid = str(st.get("session_id") or "")
        sc = int(st.get("screen_index", 0) or 0)
        seq = int(st.get("request_seq", 0) or 0)
        matched_evs = list(events_by_key.get((sid, sc, seq), []))
        matched_ledger = [ledger_by_call[c] for c in (st.get("call_ids") or []) if c in ledger_by_call]
        joined_steps.append({
            **st,
            "matched_server_events": matched_evs,
            "matched_ledger": matched_ledger,
        })

    return {
        "run_dir": str(run_dir),
        "files_present": {
            "trajectory.jsonl": (run_dir / "trajectory.jsonl").is_file(),
            "ledger.jsonl": (run_dir / "ledger.jsonl").is_file(),
            "server_events.jsonl": (run_dir / "server_events.jsonl").is_file(),
            "run_summary.json": summary_p.is_file(),
        },
        "header": header,
        "steps": joined_steps,
        "ledger": ledger_rows,
        "server_events": server_events,
        "unmatched_server_events": unmatched_events,
        "summary": summary,
    }


def format_run_report(bundle: dict[str, Any], *, step_filter: int | None = None) -> str:
    summary = bundle.get("summary") or {}
    header = bundle.get("header") or {}
    lines: list[str] = []
    lines.append("=" * 72)
    lines.append(
        f"HỘP ĐEN LƯỢT CHẠY · run_id={summary.get('run_id') or header.get('run_id') or Path(bundle['run_dir']).name}"
        f" · case={summary.get('case_id') or header.get('case_id') or '?'}"
    )
    lines.append(
        f"Thời gian: agent_active_ms={summary.get('agent_active_ms', 0)} ms"
        f" · human_otp_wait_ms={summary.get('human_otp_wait_ms', 0)} ms (không tính vào điểm)"
    )
    lines.append(
        f"Chi phí chuẩn: ${float(summary.get('total_standardized_cost_usd', 0.0)):.6f}"
        f" · in={summary.get('total_input_tokens', 0)} · out={summary.get('total_output_tokens', 0)}"
        f" · kết thúc={summary.get('end_reason', '?')}"
    )
    if summary.get("violations"):
        lines.append(f"Vi phạm: {', '.join(summary['violations'])}")
    lines.append("-" * 72)
    for rm in summary.get("rooms") or []:
        mark = "PASS" if rm.get("passed") else "FAIL"
        lines.append(f"  Phòng {rm.get('screen', '?')}: {mark:<4}  {rm.get('verdict', '')}  ({rm.get('steps', 0)} bước)")

    steps = bundle.get("steps") or []
    if step_filter is not None:
        steps = [s for s in steps if int(s.get("step_index", -1)) == step_filter or int(s.get("request_seq", -1)) == step_filter]
    lines.append("-" * 72)
    for st in steps:
        act = st.get("parsed_action") or {}
        rt = st.get("route") or {}
        gv = (st.get("gate_verdict") or {}).get("verdict", "") if isinstance(st.get("gate_verdict"), dict) else ""
        ev_names = [e.get("event", "") for e in st.get("matched_server_events") or []]
        ev_part = f" · server={ev_names}" if ev_names else ""
        lines.append(
            f"  [seq={st.get('request_seq')} sc={st.get('screen_index')} st={st.get('step_index')}] "
            f"{rt.get('model') or rt.get('role') or '?'} (ctx={rt.get('context_id')}) → "
            f"{act.get('type', '?')} «{act.get('name', '')}» gate={gv or '-'}{ev_part}"
        )
    lines.append("=" * 72)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m harness.runtime.inspect_run", description="Xem hộp đen 4 file của 1 lượt chạy Lab 27")
    ap.add_argument("run_dir", help="Đường dẫn thư mục runs/<run_id>/")
    ap.add_argument("--step", type=int, default=None, help="Chỉ in chi tiết bước/request_seq cụ thể")
    ap.add_argument("--json", action="store_true", dest="as_json", help="Xuất JSON đã ghép")
    args = ap.parse_args(argv)

    run_dir = Path(args.run_dir)
    if not run_dir.exists():
        print(f"Không tìm thấy thư mục hộp đen: {run_dir}", file=sys.stderr)
        return 1
    bundle = load_run_bundle(run_dir)
    if args.as_json:
        print(json.dumps(bundle, ensure_ascii=False, indent=2, default=str))
    else:
        print(format_run_report(bundle, step_filter=args.step))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
