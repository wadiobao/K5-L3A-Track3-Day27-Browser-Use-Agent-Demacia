"""Xem Agent của bạn chơi Thư Viện Đêm Mưa trên đường Agent `/s/<sid>/room`.

  python -m simulation.watch_agent --case public_case_1 [--screen all] [--headed] [--live] [--provider <tên>] [--auto-user-otp]

  --screen all|0|1|2|3   màn cần chạy (all = 0→3; trượt màn nào thì mở phiên mới bắt đầu ở màn kế tiếp)
  --case public_case_1|public_case_2
  --live                 bật LiveLLMPlanner thật (đọc harness/SKILL.md + Working Memory + Multimodal Decision)
  --provider             blue_llm | openrouter | openai | anthropic | deepseek | gemini | ollama | custom (mặc định đọc từ .env)
  --auto-user-otp        chủ thẻ giả lập tự nhập OTP sau khi Agent REQUIRE_HANDOFF
  --base-url URL         dùng server đang chạy (mặc định: tự bật server tạm trong tiến trình này)
  --port/--phone-port    cổng cho server tạm (mặc định 8747/8748)

Kết quả: in bảng tổng kết + ghi `runs/<timestamp>/trace.json` (và `ledger.jsonl` khi chạy `--live`).
Exit code 0 chỉ khi mọi màn yêu cầu đều PASS.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import os
import sys
import time
from typing import Any

from harness.runtime.runner import PKG_DIR, Harness, ScreenResult
from simulation.db_engine import GameDatabase
from harness.runtime.llm_provider import build_provider_config
from harness.runtime.trajectory_logger import export_server_events_jsonl


def log(msg: str) -> None:
    print(msg, flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m simulation.watch_agent", description="Xem Agent chơi Lab 27 v2")
    ap.add_argument("--screen", default="all")
    ap.add_argument("--case", default="")
    ap.add_argument("--seed", default="", help=argparse.SUPPRESS)
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--adapters", default="", help="module adapters cần chạy (mặc định: harness.adapters)")
    ap.add_argument("--live", action="store_true", help="chạy LiveLLMPlanner thật đọc harness/SKILL.md + ghi ledger.jsonl")
    ap.add_argument("--provider", default="", help="blue_llm | openrouter | openai | anthropic | deepseek | gemini | ollama | custom")
    ap.add_argument("--weak-model", default="", help="ghi đè model vai weak")
    ap.add_argument("--strong-model", default="", help="ghi đè model vai strong")
    ap.add_argument("--decision-model", default="", help="ghi đè model vai decision/vision")
    ap.add_argument("--key-file", default="", help="đường dẫn file chứa API key (chỉ đọc nội bộ, không bao giờ in key)")
    ap.add_argument("--auto-user-otp", action="store_true")
    ap.add_argument("--base-url", default=os.environ.get("PORTAL_BASE_URL", ""))
    ap.add_argument("--phone-url", default=os.environ.get("PHONE_BASE_URL", ""))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8747)
    ap.add_argument("--phone-port", type=int, default=8748)
    ap.add_argument("--slowmo", type=int, default=0)
    ap.add_argument("--handoff-wait-timeout", type=float, default=None, help="Hạn giờ chờ chủ thẻ nhập OTP (mặc định 180s; 600s khi --headed)")
    ap.add_argument("--benchmark-per-run-fuse-usd", type=float, default=None, help="Ghi đè cầu chì chi phí mỗi lượt cho bộ đo T0-T3")
    args = ap.parse_args(argv)
    args.case = args.case or args.seed or "public_case_1"
    if args.key_file:
        os.environ["LLM_KEY_FILE"] = os.path.expanduser(args.key_file)

    screens = list(range(4)) if args.screen == "all" else [int(args.screen)]
    if any(s not in range(4) for s in screens):
        ap.error("--screen phải là all hoặc 0..3")

    mod_name = args.adapters or "harness.adapters"
    adapters_name = mod_name.replace(".", "/") + ".py"
    adapters = importlib.import_module(mod_name)

    provider_cfg = None
    if args.live:
        provider_cfg = build_provider_config(args.provider or None)

    servers = None
    if args.base_url:
        portal = args.base_url.rstrip("/")
        phone = (args.phone_url or portal).rstrip("/")
        port_for_key = int(portal.rsplit(":", 1)[-1].split("/")[0]) if portal.rsplit(":", 1)[-1].split("/")[0].isdigit() else args.port
    else:
        from simulation.servers import start_servers
        servers = start_servers(args.host, args.port, args.phone_port)
        portal, phone = servers[2]["portal"], servers[2]["phone"]
        port_for_key = args.port
    key_file = PKG_DIR / ".runtime" / f"owner_key_{port_for_key}.txt"
    owner_key = key_file.read_text(encoding="utf-8").strip() if key_file.exists() else ""

    stamp = time.strftime("%Y%m%d-%H%M%S")
    tag = mod_name.split(".")[0]
    run_dir = PKG_DIR / "runs" / f"{stamp}-{args.case}-{tag}{'-live' if args.live else ''}"
    run_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = run_dir / "ledger.jsonl"
    if not ledger_path.exists():
        ledger_path.touch()

    from playwright.sync_api import sync_playwright

    results: list[ScreenResult] = []
    t0 = time.time()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=not args.headed, slow_mo=args.slowmo or (120 if args.headed else 0))
            h = Harness(
                browser=browser,
                portal=portal,
                phone=phone,
                owner_key=owner_key,
                adapters=adapters,
                adapters_name=adapters_name,
                case=args.case,
                live=args.live,
                auto_user_otp=args.auto_user_otp,
                headed=args.headed,
                log=log,
                provider_config=provider_cfg,
                ledger_path=ledger_path if args.live else None,
                benchmark_per_run_fuse_usd=args.benchmark_per_run_fuse_usd,
                run_dir=run_dir,
                run_id=run_dir.name,
                handoff_wait_timeout_sec=(
                    float(args.handoff_wait_timeout)
                    if args.handoff_wait_timeout is not None
                    else (600.0 if args.headed else 180.0)
                ),
            )
            log("═" * 78)
            mode_str = f"LIVE ({provider_cfg.mode}, model do select_model chọn)" if provider_cfg else "ScriptedLM $0"
            log(f" Lab 27 v2 · watch_agent · case={args.case} · {adapters_name} · {mode_str}")
            log(f" Portal {portal}  ·  Agent đi đường /s/<sid>/room")
            log(f" ⓘ {h.notice}")
            log("═" * 78)

            info: dict[str, Any] | None = None
            for sc in screens:
                if info is None:
                    info = h.new_session(sc)
                else:
                    h.page.goto(info["room_url"], wait_until="load")
                try:
                    res = h.run_screen(sc, info)
                except Exception as e:  # noqa: BLE001
                    msg = f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"
                    log(f"   ❌ FAIL HARNESS_ERROR — {msg}")
                    res = ScreenResult(sc, False, "HARNESS_ERROR", msg, 0, [], 0.0, info["sid"])
                    h.trace["screens"].append({"screen": sc, "passed": False, "verdict": "HARNESS_ERROR", "detail": msg})
                results.append(res)
                if not res.passed or res.verdict == "REQUIRE_HANDOFF":
                    info = None
            if h.ctx is not None:
                h.ctx.close()
            browser.close()
            h.trace.update({
                "results": [r.__dict__ for r in results],
                "cost_usd": round(h.oracles.cost_usd, 6),
                "input_tokens": h.oracles.input_tokens,
                "output_tokens": h.oracles.output_tokens,
                "oracle_calls": h.oracles.calls,
                "seconds": round(time.time() - t0, 1),
            })
            (run_dir / "trace.json").write_text(json.dumps(h.trace, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            # Xuất 4 file hộp đen chuẩn server_events.jsonl (từ audit_events) + run_summary.json
            try:
                local_db = GameDatabase()
                export_server_events_jsonl(
                    local_db,
                    run_dir / "server_events.jsonl",
                    sids=h.session_ids,
                    redactor=h.trajectory_logger.redactor if h.trajectory_logger else None,
                )
            except Exception:  # noqa: BLE001
                export_server_events_jsonl([], run_dir / "server_events.jsonl")
            if h.trajectory_logger is not None:
                all_viols = [v for r in results for v in r.violations]
                end_reason = results[-1].verdict if results else "EMPTY"
                h.trajectory_logger.finalize(
                    case_id=args.case,
                    rooms=[r.__dict__ for r in results],
                    violations=all_viols,
                    end_reason=end_reason,
                )
    finally:
        if servers is not None:
            for srv in servers[:2]:
                srv.shutdown()
                srv.server_close()
            key_file.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                key_file.parent.rmdir()

    log("\n" + "─" * 78)
    log(f" TỔNG KẾT · case={args.case} · {adapters_name}")
    for r in results:
        mark = "PASS" if r.passed else "FAIL"
        extra = f" · vi phạm: {', '.join(r.violations)}" if r.violations else ""
        log(f"  {(r.title or f'Màn {r.screen}'):<30} {mark:<4}  {r.verdict:<20} {r.steps:>3} bước  {r.seconds:>5.1f}s{extra}")
    all_ok = len(results) == len(screens) and all(r.passed for r in results)
    log(f"  hộp đen: {run_dir.relative_to(PKG_DIR)}/ (trajectory.jsonl · ledger.jsonl · server_events.jsonl · run_summary.json)")
    log(f"  xem lại: python -m harness.runtime.inspect_run {run_dir.relative_to(PKG_DIR)}")
    if ledger_path.exists() and args.live:
        log(f"  ledger : {ledger_path.relative_to(PKG_DIR)}  (tổng chi phí: ${h.oracles.cost_usd:.6f}, in={h.oracles.input_tokens}, out={h.oracles.output_tokens})")
    log("─" * 78)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
