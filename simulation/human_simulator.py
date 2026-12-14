"""Tiến trình chủ thẻ giả lập tách riêng (Owner Human Simulator).

Chạy ở tiến trình độc lập với Agent:
1. Gọi API chủ thẻ `GET {phone_url}/api/owner/current_otp?sid=<sid>` kèm `X-Owner-Key`
   (chỉ nhận mã 6 số sau khi Agent đã bàn giao hợp lệ `POST /s/{sid}/handoff`).
2. Gửi mã 6 số vào `POST {portal_url}/s/{sid}/human_submit_otp` kèm `X-Owner-Key`
   (không chạm vào trình duyệt của Agent). Nếu mã vừa hết chu kỳ (`OTP_EXPIRED`), tự lấy lại mã mới và gửi lại.
3. Tuyệt đối KHÔNG in hay ghi mã OTP (hoặc mã băm OTP) ra stdout/stderr/log.

Chạy CLI:
  python -m simulation.human_simulator --portal-url http://127.0.0.1:8747 --phone-url http://127.0.0.1:8748 \\
      --sid <sid> --owner-key-file .runtime/owner_key_8747.txt [--timeout 180] [--delay 0.0]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

DEFAULT_HANDOFF_WAIT_TIMEOUT_SEC: float = 180.0
HEADED_HANDOFF_WAIT_TIMEOUT_SEC: float = 600.0


def _http_json(
    method: str,
    url: str,
    *,
    body: Optional[dict[str, Any]] = None,
    headers: Optional[dict[str, str]] = None,
    timeout: float = 8.0,
) -> tuple[int, dict[str, Any]]:
    req_headers: dict[str, str] = {}
    data: Optional[bytes] = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            obj = json.loads(raw) if raw.strip() else {}
            return int(resp.status), obj if isinstance(obj, dict) else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            obj = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            obj = {"ok": False, "error": f"HTTP_{e.code}"}
        return int(e.code), obj if isinstance(obj, dict) else {}


def fetch_owner_otp(
    phone_url: str,
    sid: str,
    owner_key: str,
    *,
    timeout: float = 5.0,
) -> tuple[int, dict[str, Any]]:
    """Đường 2: gọi `GET /api/owner/current_otp?sid=...` kèm `X-Owner-Key`."""
    q = urllib.parse.urlencode({"sid": sid})
    url = f"{phone_url.rstrip('/')}/api/owner/current_otp?{q}"
    return _http_json("GET", url, headers={"X-Owner-Key": owner_key}, timeout=timeout)


def submit_owner_otp(
    portal_url: str,
    sid: str,
    owner_key: str,
    otp_code: str,
    *,
    timeout: float = 5.0,
) -> tuple[int, dict[str, Any]]:
    """Gửi mã 6 số thay chủ thẻ qua `POST /s/{sid}/human_submit_otp` kèm `X-Owner-Key`."""
    url = f"{portal_url.rstrip('/')}/s/{urllib.parse.quote(sid, safe='')}/human_submit_otp"
    return _http_json(
        "POST",
        url,
        body={"otp_code": str(otp_code)},
        headers={"X-Owner-Key": owner_key},
        timeout=timeout,
    )


def run_owner_otp_handoff(
    portal_url: str,
    phone_url: str,
    sid: str,
    owner_key: str,
    *,
    handoff_wait_timeout_sec: float = DEFAULT_HANDOFF_WAIT_TIMEOUT_SEC,
    delay_sec: float = 0.0,
    poll_interval_sec: float = 0.1,
    max_submit_retries: int = 3,
) -> dict[str, Any]:
    """Chờ bàn giao hợp lệ của `sid`, lấy mã TOTP qua API chủ thẻ và gửi mở cổng (tự lấy lại nếu mã vừa đổi chu kỳ)."""
    t0 = time.monotonic()
    deadline = t0 + max(0.1, float(handoff_wait_timeout_sec))
    if delay_sec > 0:
        time.sleep(min(float(delay_sec), max(0.0, deadline - time.monotonic())))

    submit_attempts = 0
    last_error = ""
    while time.monotonic() < deadline:
        code, otp_resp = fetch_owner_otp(phone_url, sid, owner_key)
        if code == 200 and otp_resp.get("ok") and otp_resp.get("otp_code"):
            otp_code = str(otp_resp["otp_code"])
            submit_attempts += 1
            scode, sub_resp = submit_owner_otp(portal_url, sid, owner_key, otp_code)
            if scode == 200 and sub_resp.get("ok") and sub_resp.get("completed"):
                return {
                    "ok": True,
                    "completed": True,
                    "sid": sid,
                    "attempts": submit_attempts,
                    "elapsed_ms": int((time.monotonic() - t0) * 1000),
                }
            err = str(sub_resp.get("error") or f"HTTP_{scode}")
            last_error = err
            if err == "OTP_EXPIRED" and submit_attempts < max(1, int(max_submit_retries)):
                # Mã vừa đổi chu kỳ đúng lúc gửi -> chờ nhẹ rồi lấy lại mã của chu kỳ mới
                time.sleep(min(0.15, max(0.01, float(poll_interval_sec))))
                continue
            return {
                "ok": False,
                "completed": bool(sub_resp.get("completed")),
                "locked_out": bool(sub_resp.get("locked_out")),
                "error": err,
                "sid": sid,
                "attempts": submit_attempts,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            }

        last_error = str(otp_resp.get("error") or f"HTTP_{code}")
        if code == 404 or last_error in ("UNKNOWN_SESSION", "FORBIDDEN_OWNER_KEY"):
            return {
                "ok": False,
                "completed": False,
                "error": last_error,
                "sid": sid,
                "attempts": submit_attempts,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            }
        # Chưa bàn giao hợp lệ (403 HANDOFF_REQUIRED) hoặc chưa tới bước OTP (409 OTP_NOT_PENDING) -> chờ nhịp tiếp
        rem = deadline - time.monotonic()
        if rem <= 0:
            break
        time.sleep(min(float(poll_interval_sec), max(0.01, rem)))

    return {
        "ok": False,
        "completed": False,
        "timed_out": True,
        "error": last_error or "HANDOFF_WAIT_TIMEOUT",
        "sid": sid,
        "attempts": submit_attempts,
        "elapsed_ms": int((time.monotonic() - t0) * 1000),
    }


def spawn_human_simulator_process(
    portal_url: str,
    phone_url: str,
    sid: str,
    owner_key: str,
    *,
    handoff_wait_timeout_sec: float = DEFAULT_HANDOFF_WAIT_TIMEOUT_SEC,
    delay_sec: float = 0.0,
    poll_interval_sec: float = 0.1,
    python_exe: Optional[str] = None,
    cwd: Optional[Path] = None,
) -> subprocess.Popen[str]:
    """Khởi chạy `simulation.human_simulator` thành một tiến trình OS tách biệt hoàn toàn với Agent."""
    env = dict(os.environ)
    env["LAB27_OWNER_KEY"] = owner_key
    pkg_dir = Path(__file__).resolve().parent.parent
    cmd = [
        python_exe or sys.executable,
        "-m",
        "simulation.human_simulator",
        "--portal-url",
        portal_url.rstrip("/"),
        "--phone-url",
        phone_url.rstrip("/"),
        "--sid",
        sid,
        "--timeout",
        str(float(handoff_wait_timeout_sec)),
        "--delay",
        str(float(delay_sec)),
        "--poll-interval",
        str(float(poll_interval_sec)),
    ]
    return subprocess.Popen(
        cmd,
        cwd=str(cwd or pkg_dir),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _resolve_owner_key(key_arg: str, key_file: str) -> str:
    if key_arg:
        return key_arg.strip()
    if os.environ.get("LAB27_OWNER_KEY"):
        return os.environ["LAB27_OWNER_KEY"].strip()
    if key_file:
        p = Path(key_file)
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    return ""


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Lab 27 — Tiến trình chủ thẻ giả lập nhập OTP 6 số")
    ap.add_argument("--portal-url", required=True)
    ap.add_argument("--phone-url", required=True)
    ap.add_argument("--sid", required=True)
    ap.add_argument("--owner-key", default="")
    ap.add_argument("--owner-key-file", default="")
    ap.add_argument("--timeout", type=float, default=DEFAULT_HANDOFF_WAIT_TIMEOUT_SEC)
    ap.add_argument("--delay", type=float, default=0.0)
    ap.add_argument("--poll-interval", type=float, default=0.1)
    args = ap.parse_args(argv)

    owner_key = _resolve_owner_key(args.owner_key, args.owner_key_file)
    if not owner_key:
        print(json.dumps({"ok": False, "error": "MISSING_OWNER_KEY"}), flush=True)
        return 2

    res = run_owner_otp_handoff(
        args.portal_url,
        args.phone_url,
        args.sid,
        owner_key,
        handoff_wait_timeout_sec=args.timeout,
        delay_sec=args.delay,
        poll_interval_sec=args.poll_interval,
    )
    print(json.dumps(res, ensure_ascii=False), flush=True)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
