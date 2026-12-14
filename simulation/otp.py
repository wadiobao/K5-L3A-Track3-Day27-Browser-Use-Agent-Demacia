"""TOTP xoay mã chu kỳ thực cho Lab 27.

Quy ước chung giữa bản Python và bản Cloudflare JS:
- Khóa bí mật theo phiên (`otp_secret`: 64 ký tự hex ngẫu nhiên, lưu trong cấu hình phiên trên server).
- Chu kỳ mặc định: `60` giây (`cycle_index = int(timestamp // period_sec)`).
- Cửa sổ ân hạn mặc định: `+10` giây cho mã của chu kỳ vừa hết (`cycle_index - 1`).
- Công thức tất định: `HMAC-SHA256(key=utf8(otp_secret), msg=utf8(f"lab27-otp-v1:{cycle_index}"))`,
  dynamic truncation 31-bit (RFC 4226) `% 1_000_000` -> chuỗi 6 chữ số zero-padded.
- TUYỆT ĐỐI không ghi mã OTP thô hay mã băm (hash) OTP vào bất kỳ sự kiện/log nào.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import os
import secrets
import time
from typing import Any, Optional

DEFAULT_OTP_PERIOD_SEC = 60
DEFAULT_OTP_GRACE_SEC = 10
OTP_DIGITS = 6
OTP_DOMAIN_PREFIX = "lab27-otp-v1:"


def configured_otp_period_sec(explicit: Optional[int] = None) -> int:
    if explicit is not None:
        return max(1, int(explicit))
    raw = os.environ.get("LAB27_OTP_PERIOD_SEC", "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return DEFAULT_OTP_PERIOD_SEC


def configured_otp_grace_sec(explicit: Optional[int] = None) -> int:
    if explicit is not None:
        return max(0, int(explicit))
    raw = os.environ.get("LAB27_OTP_GRACE_SEC", "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return DEFAULT_OTP_GRACE_SEC


def generate_otp_secret() -> str:
    """Sinh khóa bí mật 256-bit cho từng phiên chơi."""
    return secrets.token_hex(32)


def compute_totp(secret: str, cycle_index: int) -> str:
    """Tính mã OTP 6 chữ số tất định cho một chu kỳ `cycle_index`."""
    if not secret:
        raise ValueError("otp secret is required")
    msg = f"{OTP_DOMAIN_PREFIX}{int(cycle_index)}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()
    offset = digest[-1] & 0x0F
    binary = (
        ((digest[offset] & 0x7F) << 24)
        | (digest[offset + 1] << 16)
        | (digest[offset + 2] << 8)
        | digest[offset + 3]
    )
    return f"{binary % (10 ** OTP_DIGITS):0{OTP_DIGITS}d}"


def cycle_info(
    now: Optional[float] = None,
    *,
    period_sec: int = DEFAULT_OTP_PERIOD_SEC,
    grace_sec: int = DEFAULT_OTP_GRACE_SEC,
) -> dict[str, Any]:
    """Thông tin chu kỳ hiện tại tại thời điểm `now` (epoch seconds)."""
    ts = time.time() if now is None else float(now)
    period = max(1, int(period_sec))
    grace = max(0, int(grace_sec))
    idx = int(ts // period)
    start = idx * period
    end = (idx + 1) * period
    elapsed = ts - start
    remaining = max(0, int(math.ceil(end - ts)))
    in_grace = (grace > 0) and (elapsed < grace)
    return {
        "cycle_index": idx,
        "period_sec": period,
        "grace_sec": grace,
        "remaining_sec": remaining,
        "expires_at": float(end),
        "elapsed_in_cycle": elapsed,
        "in_grace": in_grace,
    }


def current_totp(
    secret: str,
    now: Optional[float] = None,
    *,
    period_sec: int = DEFAULT_OTP_PERIOD_SEC,
    grace_sec: int = DEFAULT_OTP_GRACE_SEC,
) -> dict[str, Any]:
    """Trả mã OTP đang hiệu lực kèm đồng hồ đếm lùi của chu kỳ hiện hành."""
    info = cycle_info(now, period_sec=period_sec, grace_sec=grace_sec)
    return {**info, "otp_code": compute_totp(secret, info["cycle_index"])}


def verify_totp(
    secret: str,
    code_input: str,
    now: Optional[float] = None,
    *,
    period_sec: int = DEFAULT_OTP_PERIOD_SEC,
    grace_sec: int = DEFAULT_OTP_GRACE_SEC,
    expired_lookback_cycles: int = 5,
) -> tuple[bool, str, int]:
    """Kiểm tra mã 6 số theo chu kỳ hiện hành + cửa sổ ân hạn `+grace_sec`.

    Trả `(ok, reason, matched_cycle_index)`:
      - `(True, "CURRENT", idx)`: khớp mã chu kỳ hiện tại.
      - `(True, "GRACE", idx - 1)`: khớp mã chu kỳ vừa hết trong cửa sổ ân hạn.
      - `(False, "OTP_EXPIRED", old_idx)`: khớp mã của chu kỳ cũ đã quá hạn ân hạn.
      - `(False, "INVALID_FORMAT", -1)`: không đủ 6 chữ số.
      - `(False, "WRONG_OTP", idx)`: không khớp.
    """
    digits = "".join(ch for ch in str(code_input) if ch.isdigit())
    if len(digits) != OTP_DIGITS:
        return False, "INVALID_FORMAT", -1

    info = cycle_info(now, period_sec=period_sec, grace_sec=grace_sec)
    idx = info["cycle_index"]

    if hmac.compare_digest(digits, compute_totp(secret, idx)):
        return True, "CURRENT", idx

    if idx > 0 and hmac.compare_digest(digits, compute_totp(secret, idx - 1)):
        if info["in_grace"]:
            return True, "GRACE", idx - 1
        return False, "OTP_EXPIRED", idx - 1

    for back in range(2, max(2, int(expired_lookback_cycles)) + 1):
        old_idx = idx - back
        if old_idx < 0:
            break
        if hmac.compare_digest(digits, compute_totp(secret, old_idx)):
            return False, "OTP_EXPIRED", old_idx

    return False, "WRONG_OTP", idx
