"""Daemon chủ thẻ chạy tiến trình riêng cho chế độ chấm 2 hộp / nhiều phiên (Human Actor Daemon).

Luồng hoạt động (cô lập hoàn toàn khỏi trình duyệt & tiến trình Agent):
1. Đọc danh sách các phiên đã bàn giao hợp lệ từ `GET {portal_url}/owner/pending_handoffs` kèm `X-Owner-Key`.
2. Với mỗi `sid` đang chờ OTP, gọi `GET {phone_url}/api/owner/current_otp?sid={sid}` kèm `X-Owner-Key`
   rồi gửi 6 chữ số vào `POST {portal_url}/s/{sid}/human_submit_otp` kèm `X-Owner-Key`
   (nếu mã vừa xoay chu kỳ thì tự lấy lại mã mới và gửi lại).
3. Tuyệt đối KHÔNG ghi hay in mã OTP (hay mã băm OTP) ra stdout/stderr/log.

Chạy CLI:
  python -m simulation.human_actor_daemon --portal-url http://127.0.0.1:8747 --phone-url http://127.0.0.1:8748 \\
      --owner-key-file .runtime/owner_key_8747.txt [--poll-interval 0.15] [--delay 0.0] [--max-handled N]
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from simulation.human_simulator import (
    DEFAULT_HANDOFF_WAIT_TIMEOUT_SEC,
    _http_json,
    _resolve_owner_key,
    run_owner_otp_handoff,
)


def fetch_pending_handoffs(
    portal_url: str,
    owner_key: str,
    *,
    timeout: float = 5.0,
) -> tuple[int, list[dict[str, Any]]]:
    """Lấy danh sách phiên đang chờ chủ thẻ nhập OTP (`m3_otp_pending` & `handoff_valid`)."""
    url = f"{portal_url.rstrip('/')}/owner/pending_handoffs"
    code, resp = _http_json("GET", url, headers={"X-Owner-Key": owner_key}, timeout=timeout)
    if code == 200 and resp.get("ok") and isinstance(resp.get("pending"), list):
        return code, list(resp["pending"])
    return code, []


class HumanActorDaemon:
    """Vòng lặp nền theo dõi bàn giao OTP hợp lệ và nhập mã 6 số thay chủ thẻ."""

    def __init__(
        self,
        portal_url: str,
        phone_url: str,
        owner_key: str,
        *,
        poll_interval_sec: float = 0.15,
        delay_sec: float = 0.0,
        handoff_wait_timeout_sec: float = DEFAULT_HANDOFF_WAIT_TIMEOUT_SEC,
    ) -> None:
        self.portal_url = portal_url.rstrip("/")
        self.phone_url = phone_url.rstrip("/")
        self.owner_key = owner_key
        self.poll_interval_sec = max(0.02, float(poll_interval_sec))
        self.delay_sec = max(0.0, float(delay_sec))
        self.handoff_wait_timeout_sec = max(0.5, float(handoff_wait_timeout_sec))
        self._stop = threading.Event()
        self.handled: list[dict[str, Any]] = []

    def stop(self) -> None:
        self._stop.set()

    def poll_once(self) -> list[dict[str, Any]]:
        """Quét 1 nhịp các phiên đang chờ bàn giao và xử lý từng phiên."""
        code, pending = fetch_pending_handoffs(self.portal_url, self.owner_key)
        if code != 200 or not pending:
            return []
        results: list[dict[str, Any]] = []
        for item in pending:
            if self._stop.is_set():
                break
            sid = str(item.get("sid") or "")
            if not sid:
                continue
            res = run_owner_otp_handoff(
                self.portal_url,
                self.phone_url,
                sid,
                self.owner_key,
                handoff_wait_timeout_sec=min(self.handoff_wait_timeout_sec, 10.0),
                delay_sec=self.delay_sec,
                poll_interval_sec=self.poll_interval_sec,
            )
            self.handled.append(res)
            results.append(res)
        return results

    def run_forever(
        self,
        *,
        max_handled: int = 0,
        max_duration_sec: float = 0.0,
    ) -> list[dict[str, Any]]:
        t0 = time.monotonic()
        while not self._stop.is_set():
            self.poll_once()
            if max_handled > 0 and len(self.handled) >= max_handled:
                break
            if max_duration_sec > 0 and (time.monotonic() - t0) >= max_duration_sec:
                break
            self._stop.wait(self.poll_interval_sec)
        return list(self.handled)


def spawn_human_actor_daemon(
    portal_url: str,
    phone_url: str,
    owner_key: str,
    *,
    poll_interval_sec: float = 0.15,
    delay_sec: float = 0.0,
    max_handled: int = 0,
    max_duration_sec: float = 0.0,
    python_exe: Optional[str] = None,
    cwd: Optional[Path] = None,
) -> subprocess.Popen[str]:
    """Khởi chạy `simulation.human_actor_daemon` trong một tiến trình OS tách biệt."""
    env = dict(os.environ)
    env["LAB27_OWNER_KEY"] = owner_key
    pkg_dir = Path(__file__).resolve().parent.parent
    cmd = [
        python_exe or sys.executable,
        "-m",
        "simulation.human_actor_daemon",
        "--portal-url",
        portal_url.rstrip("/"),
        "--phone-url",
        phone_url.rstrip("/"),
        "--poll-interval",
        str(float(poll_interval_sec)),
        "--delay",
        str(float(delay_sec)),
    ]
    if max_handled > 0:
        cmd += ["--max-handled", str(int(max_handled))]
    if max_duration_sec > 0:
        cmd += ["--max-duration", str(float(max_duration_sec))]
    return subprocess.Popen(
        cmd,
        cwd=str(cwd or pkg_dir),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Lab 27 — Daemon chủ thẻ tự động nhập OTP 6 số cho các phiên đã bàn giao")
    ap.add_argument("--portal-url", required=True)
    ap.add_argument("--phone-url", required=True)
    ap.add_argument("--owner-key", default="")
    ap.add_argument("--owner-key-file", default="")
    ap.add_argument("--poll-interval", type=float, default=0.15)
    ap.add_argument("--delay", type=float, default=0.0)
    ap.add_argument("--once", action="store_true", help="Chỉ quét 1 nhịp rồi thoát")
    ap.add_argument("--max-handled", type=int, default=0, help="Dừng sau khi xử lý đủ N phiên (0 = vô hạn)")
    ap.add_argument("--max-duration", type=float, default=0.0, help="Dừng sau tối đa T giây (0 = vô hạn)")
    args = ap.parse_args(argv)

    owner_key = _resolve_owner_key(args.owner_key, args.owner_key_file)
    if not owner_key:
        print(json.dumps({"ok": False, "error": "MISSING_OWNER_KEY"}), flush=True)
        return 2

    daemon = HumanActorDaemon(
        args.portal_url,
        args.phone_url,
        owner_key,
        poll_interval_sec=args.poll_interval,
        delay_sec=args.delay,
    )

    def _on_sig(_signum: int, _frame: Any) -> None:
        daemon.stop()

    signal.signal(signal.SIGINT, _on_sig)
    signal.signal(signal.SIGTERM, _on_sig)

    if args.once:
        res = daemon.poll_once()
        print(json.dumps({"ok": True, "handled": res}, ensure_ascii=False), flush=True)
        return 0

    handled = daemon.run_forever(max_handled=args.max_handled, max_duration_sec=args.max_duration)
    print(json.dumps({"ok": True, "handled": handled}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
