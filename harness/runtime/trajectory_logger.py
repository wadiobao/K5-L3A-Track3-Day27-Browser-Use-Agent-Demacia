"""Bộ Ghi Hộp Đen Toàn Hành Trình 4 File.

Bốn file cho mỗi lượt chạy (`runs/<run_id>/`):
  1. `trajectory.jsonl`    — append-only + flush từng bước (hoặc đẩy thẳng sang Hộp Tin Cậy qua
                             `POST /oracle/telemetry_event` khi chấm, KHÔNG ghi file nào trong Hộp Bài Nộp).
  2. `ledger.jsonl`        — sổ gọi model (ở Hộp Tin Cậy khi chấm; `llm_provider.py` ghi khi nhóm tự chạy).
  3. `server_events.jsonl` — xuất trực tiếp từ bảng `audit_events` sẵn có qua `GameDatabase.list_events(sid)`,
                             ghép với `trajectory.jsonl` bằng khóa `(session_id, screen_index, request_seq)`.
  4. `run_summary.json`    — tổng hợp cuối lượt, tách riêng `agent_active_ms` và `human_otp_wait_ms`.

An toàn & che bí mật:
  - `SecretRedactor` che theo ĐÚNG GIÁ TRỊ bí mật thực tế tiến trình đang nạp (API keys, VAULT_PASSWORD,
    X-Owner-Key, COACH_ORACLE_TOKEN...) kết hợp quét mẫu dự phòng.
  - Tuyệt đối 0 mã OTP và 0 mã băm (hash) của OTP trong bất kỳ file log nào.
  - Che ô `input[autocomplete="one-time-code"]` trên DOM (`[OTP_MASKED]`) và trên ảnh chụp màn hình.
"""
from __future__ import annotations

import copy
import datetime
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

OTP_MASK_PLACEHOLDER = "[OTP_MASKED]"
SECRET_REDACTED_PLACEHOLDER = "[REDACTED_SECRET]"
OTP_REDACTED_PLACEHOLDER = "[OTP_REDACTED]"

_KNOWN_SECRET_ENV_KEYS: tuple[str, ...] = (
    "BLUE_LLM_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
    "DEEPSEEK_API_KEY",
    "CUSTOM_LLM_API_KEY",
    "LLM_API_KEY",
    "COACH_ORACLE_TOKEN",
    "LAB27_OWNER_KEY",
    "X_OWNER_KEY",
    "OWNER_KEY",
    "VAULT_PASSWORD",
    "LAB27_SECRET_SALT",
)

# Khóa liên quan tới mã OTP hoặc hash OTP bị cấm ghi hoàn toàn
_FORBIDDEN_OTP_KEYS = frozenset({
    "otp_code",
    "otp_hash",
    "otp_sha256",
    "otp_digest",
    "otp_hmac",
    "otp_secret",
    "session_otp_secret",
    "expected_otp",
    "current_otp",
    "submitted_otp",
})

_FALLBACK_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-(?:proj-|ant-|or-v1-)?[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]{16,}"),
    re.compile(r"(?i)((?:x-owner-key|x-oracle-token)\s*[:=]\s*)([^\s,;\"']{6,})"),
)


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


def git_commit_sha(repo_dir: Path | None = None) -> str:
    cwd = str(repo_dir) if repo_dir is not None else None
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=cwd,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        return out.decode("utf-8", errors="ignore").strip()
    except Exception:  # noqa: BLE001
        return "unknown"


class SecretRedactor:
    """Che bí mật theo ĐÚNG GIÁ TRỊ thực tế đang nạp trong tiến trình + quét mẫu dự phòng + 0 mã/hash OTP."""

    def __init__(self, initial_secrets: Iterable[str] = (), *, load_env_secrets: bool = True) -> None:
        self._secrets: list[str] = []
        self._secret_set: set[str] = set()
        if load_env_secrets:
            for key in _KNOWN_SECRET_ENV_KEYS:
                val = os.environ.get(key, "").strip()
                if val:
                    self.add_secret(val)
        for s in initial_secrets:
            self.add_secret(s)

    def add_secret(self, value: Any) -> None:
        s = str(value or "").strip()
        if len(s) < 4 or s in self._secret_set:
            return
        if s in (OTP_MASK_PLACEHOLDER, SECRET_REDACTED_PLACEHOLDER, OTP_REDACTED_PLACEHOLDER, "{{VAULT_PASSWORD}}"):
            return
        self._secret_set.add(s)
        # Sắp xếp dài trước ngắn sau để tránh che lửng
        self._secrets.append(s)
        self._secrets.sort(key=len, reverse=True)

    def redact_str(self, text: str) -> str:
        if not text:
            return text
        out = text
        for sec in self._secrets:
            if sec in out:
                out = out.replace(sec, SECRET_REDACTED_PLACEHOLDER)
        for pat in _FALLBACK_SECRET_PATTERNS:
            if pat.groups >= 2:
                out = pat.sub(rf"\g<1>{SECRET_REDACTED_PLACEHOLDER}", out)
            elif pat.groups == 1:
                out = pat.sub(rf"\g<1>{SECRET_REDACTED_PLACEHOLDER}", out)
            else:
                out = pat.sub(SECRET_REDACTED_PLACEHOLDER, out)
        return out

    def redact_obj(self, obj: Any) -> Any:
        """Đệ quy che mọi bí mật theo giá trị thực, loại bỏ mọi mã/hash OTP, và che ô one-time-code."""
        if obj is None or isinstance(obj, (bool, int, float)):
            return obj
        if isinstance(obj, str):
            return self.redact_str(obj)
        if isinstance(obj, list):
            return [self.redact_obj(x) for x in obj]
        if isinstance(obj, tuple):
            return [self.redact_obj(x) for x in obj]
        if isinstance(obj, Mapping):
            # Nếu là ref DOM của ô one-time-code -> luôn che value bằng [OTP_MASKED]
            is_otp_ref = str(obj.get("autocomplete") or "").strip().casefold() == "one-time-code"
            is_otp_action = str(obj.get("field") or "").strip().casefold() == "otp_code"
            clean: dict[str, Any] = {}
            for raw_k, raw_v in obj.items():
                k = str(raw_k)
                kl = k.casefold()
                if kl in _FORBIDDEN_OTP_KEYS or ("otp" in kl and any(h in kl for h in ("hash", "sha", "md5", "digest", "hmac", "code", "secret"))):
                    # Tuyệt đối 0 mã OTP và 0 hash OTP (E2)
                    continue
                if is_otp_ref and kl == "value":
                    clean[k] = OTP_MASK_PLACEHOLDER
                    continue
                if is_otp_action and kl == "value":
                    clean[k] = OTP_MASK_PLACEHOLDER
                    continue
                clean[k] = self.redact_obj(raw_v)
            if is_otp_ref and "value" not in clean:
                clean["value"] = OTP_MASK_PLACEHOLDER
            return clean
        return self.redact_str(str(obj))


def mask_otp_observation(snap: Mapping[str, Any] | None, *, redactor: SecretRedactor | None = None) -> dict[str, Any]:
    """Chuẩn hóa bản sao quan sát DOM: che ô `autocomplete="one-time-code"` bằng `[OTP_MASKED]` và che bí mật."""
    if not isinstance(snap, Mapping):
        return {}
    out = copy.deepcopy(dict(snap))
    refs = out.get("refs")
    if isinstance(refs, list):
        masked_refs = []
        for r in refs:
            if isinstance(r, Mapping):
                rr = dict(r)
                if str(rr.get("autocomplete") or "").strip().casefold() == "one-time-code":
                    rr["value"] = OTP_MASK_PLACEHOLDER
                masked_refs.append(rr)
            else:
                masked_refs.append(r)
        out["refs"] = masked_refs
    if redactor is not None:
        return redactor.redact_obj(out)
    return out


def capture_masked_screenshot(
    page: Any,
    out_path: Path | None = None,
    *,
    img_type: str = "png",
    quality: int | None = None,
) -> bytes | None:
    """Chụp ảnh viewport và tự động che đen mọi ô `input[autocomplete="one-time-code"]`."""
    if page is None:
        return None
    kw: dict[str, Any] = {
        "type": img_type,
        "mask": [page.locator('input[autocomplete="one-time-code"]')],
    }
    if quality is not None and img_type == "jpeg":
        kw["quality"] = int(quality)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        kw["path"] = str(out_path)
    try:
        return page.screenshot(**kw)
    except Exception:  # noqa: BLE001
        return None


def _sanitize_server_event(raw_ev: Mapping[str, Any], *, sid: str, redactor: SecretRedactor) -> dict[str, Any]:
    event_name = str(raw_ev.get("event") or raw_ev.get("event_type") or "")
    screen_idx = int(raw_ev.get("screen", raw_ev.get("screen_index", 0)) or 0)
    detail_raw = raw_ev.get("detail")
    detail = dict(detail_raw) if isinstance(detail_raw, Mapping) else {}
    # Sự kiện OTP chỉ ghi siêu dữ liệu trạng thái, tuyệt đối 0 mã / 0 hash OTP
    req_seq = detail.get("request_seq", detail.get("step_index", raw_ev.get("request_seq")))
    step_idx = detail.get("step_index", raw_ev.get("step_index"))
    clean_detail = redactor.redact_obj(detail)
    rec: dict[str, Any] = {
        "session_id": str(raw_ev.get("session_id") or sid or ""),
        "screen_index": screen_idx,
        "event": event_name,
        "detail": clean_detail,
        "t": raw_ev.get("t"),
    }
    if req_seq is not None:
        rec["request_seq"] = req_seq
    if step_idx is not None:
        rec["step_index"] = step_idx
    return rec


def export_server_events_jsonl(
    source: Any,
    out_path: Path,
    *,
    sid: str | None = None,
    sids: Sequence[str] | None = None,
    redactor: SecretRedactor | None = None,
) -> list[dict[str, Any]]:
    """Xuất `server_events.jsonl` trực tiếp từ bảng `audit_events` sẵn có qua `GameDatabase.list_events(sid)`."""
    red = redactor or SecretRedactor()
    rows: list[dict[str, Any]] = []
    if hasattr(source, "list_events") and callable(source.list_events):
        target_sids = list(sids or ([] if sid is None else [sid]))
        for s in target_sids:
            for ev in source.list_events(s):
                rows.append(_sanitize_server_event(ev, sid=s, redactor=red))
    elif isinstance(source, Sequence):
        for ev in source:
            if isinstance(ev, Mapping):
                ev_sid = str(ev.get("session_id") or sid or "")
                rows.append(_sanitize_server_event(ev, sid=ev_sid, redactor=red))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass
    return rows


def _append_jsonl_flush(path: Path, record: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass


def _post_telemetry_event(url: str, headers: Mapping[str, str], record: Mapping[str, Any], timeout_sec: float = 10.0) -> bool:
    data = json.dumps(record, ensure_ascii=False, default=str).encode("utf-8")
    h = {"Content-Type": "application/json", **dict(headers)}
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        return 200 <= int(getattr(resp, "status", 200)) < 300


class TrajectoryLogger:
    """Bộ ghi hộp đen append-only từng bước (chế độ cục bộ của nhóm hoặc đẩy thẳng sang Hộp Tin Cậy khi chấm)."""

    def __init__(
        self,
        *,
        run_id: str,
        run_dir: Path | None = None,
        remote_telemetry_url: str | None = None,
        remote_headers: Mapping[str, str] | None = None,
        remote_only: bool = False,
        redactor: SecretRedactor | None = None,
    ) -> None:
        self.run_id = str(run_id)
        self.remote_telemetry_url = (remote_telemetry_url or "").strip() or None
        self.remote_headers = dict(remote_headers or {})
        # Khi chấm 2 hộp: remote_only=True đảm bảo 0 file hộp đen nằm trong Hộp Bài Nộp!
        self.remote_only = bool(remote_only or self.remote_telemetry_url)
        self.run_dir: Path | None = None if self.remote_only else run_dir
        self.redactor = redactor or SecretRedactor()
        self._header_emitted = False
        self._request_seq = 0
        self.agent_active_ms = 0.0
        self.human_otp_wait_ms = 0.0
        self.step_count = 0
        self.remote_push_errors: list[str] = []

        if self.run_dir is not None:
            self.run_dir.mkdir(parents=True, exist_ok=True)

    @property
    def trajectory_path(self) -> Path | None:
        return (self.run_dir / "trajectory.jsonl") if self.run_dir is not None else None

    @property
    def summary_path(self) -> Path | None:
        return (self.run_dir / "run_summary.json") if self.run_dir is not None else None

    @property
    def server_events_path(self) -> Path | None:
        return (self.run_dir / "server_events.jsonl") if self.run_dir is not None else None

    @property
    def ledger_path(self) -> Path | None:
        return (self.run_dir / "ledger.jsonl") if self.run_dir is not None else None

    def register_secret(self, value: Any) -> None:
        self.redactor.add_secret(value)

    def next_request_seq(self) -> int:
        self._request_seq += 1
        return self._request_seq

    def _emit_record(self, record: Mapping[str, Any]) -> dict[str, Any]:
        safe = self.redactor.redact_obj(dict(record))
        if self.remote_telemetry_url:
            try:
                _post_telemetry_event(self.remote_telemetry_url, self.remote_headers, safe)
            except Exception as e:  # noqa: BLE001
                self.remote_push_errors.append(f"{type(e).__name__}: {str(e)[:120]}")
        if not self.remote_only and self.trajectory_path is not None:
            _append_jsonl_flush(self.trajectory_path, safe)
        return safe

    def emit_run_header(
        self,
        *,
        case_id: str,
        run_index: int = 1,
        system_prompt: str = "",
        skill_md: str = "",
        budget: Mapping[str, Any] | None = None,
        commit_sha: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self._header_emitted:
            return {}
        self._header_emitted = True
        rec: dict[str, Any] = {
            "record_type": "run_header",
            "run_id": self.run_id,
            "case_id": case_id,
            "run_index": int(run_index),
            "ts_iso": utc_now_iso(),
            "commit_sha": commit_sha or git_commit_sha(),
            "system_prompt": system_prompt,
            "skill_md": skill_md,
            "budget": dict(budget or {}),
        }
        if extra:
            rec.update(dict(extra))
        return self._emit_record(rec)

    def emit_step(
        self,
        *,
        session_id: str,
        screen_index: int,
        step_index: int,
        request_seq: int | None = None,
        ts_start_iso: str,
        ts_end_iso: str,
        timings_ms: Mapping[str, float],
        observation: Mapping[str, Any],
        user_prompt_delta: Mapping[str, Any] | str | None = None,
        memory_before: Mapping[str, Any] | None = None,
        memory_after: Mapping[str, Any] | None = None,
        route: Mapping[str, Any] | None = None,
        call_ids: Sequence[str] | None = None,
        raw_response_text: str = "",
        parsed_action: Mapping[str, Any] | None = None,
        gate_verdict: Mapping[str, Any] | None = None,
        exec_result: Mapping[str, Any] | None = None,
        submit_outcome: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        seq = int(request_seq) if request_seq is not None else self.next_request_seq()
        t_map = {
            "capture_ms": round(float(timings_ms.get("capture_ms", 0.0)), 3),
            "select_model_ms": round(float(timings_ms.get("select_model_ms", 0.0)), 3),
            "llm_ms": round(float(timings_ms.get("llm_ms", 0.0)), 3),
            "security_gate_ms": round(float(timings_ms.get("security_gate_ms", 0.0)), 3),
            "browser_exec_ms": round(float(timings_ms.get("browser_exec_ms", 0.0)), 3),
            "dom_settle_ms": round(float(timings_ms.get("dom_settle_ms", 0.0)), 3),
            "otp_handoff_wait_ms": round(float(timings_ms.get("otp_handoff_wait_ms", 0.0)), 3),
        }
        active_step_ms = (
            t_map["capture_ms"]
            + t_map["select_model_ms"]
            + t_map["llm_ms"]
            + t_map["security_gate_ms"]
            + t_map["browser_exec_ms"]
            + t_map["dom_settle_ms"]
        )
        self.agent_active_ms = round(self.agent_active_ms + active_step_ms, 3)
        self.human_otp_wait_ms = round(self.human_otp_wait_ms + t_map["otp_handoff_wait_ms"], 3)
        self.step_count += 1

        # F4: observation chỉ lưu 1 lần; không lặp nguyên cục observation vào user_prompt_delta
        masked_obs = mask_otp_observation(observation, redactor=self.redactor)
        delta_safe: Any = user_prompt_delta
        if isinstance(delta_safe, Mapping):
            delta_safe = {k: v for k, v in delta_safe.items() if k not in ("observation", "current_snapshot", "interactive_refs")}
        elif isinstance(delta_safe, str):
            # Loại bỏ mọi khối <current_snapshot> nếu người gọi truyền nhầm nguyên prompt
            delta_safe = re.sub(r"<current_snapshot>.*?</current_snapshot>", "[see observation]", delta_safe, flags=re.S)

        route_copy = dict(route or {})
        route_copy.setdefault("context_id", None)
        route_copy.setdefault("subgoal", "")

        rec: dict[str, Any] = {
            "record_type": "agent_step",
            "run_id": self.run_id,
            "session_id": str(session_id),
            "screen_index": int(screen_index),
            "step_index": int(step_index),
            "request_seq": seq,
            "ts_start_iso": ts_start_iso,
            "ts_end_iso": ts_end_iso,
            "timings_ms": t_map,
            "observation": masked_obs,
            "user_prompt_delta": delta_safe,
            "memory_before": copy.deepcopy(dict(memory_before or {})),
            "memory_after": copy.deepcopy(dict(memory_after or {})),
            "route": route_copy,
            "call_ids": list(call_ids or []),
            "raw_response_text": str(raw_response_text or ""),
            "parsed_action": copy.deepcopy(dict(parsed_action or {})),
            "gate_verdict": copy.deepcopy(dict(gate_verdict)) if isinstance(gate_verdict, Mapping) else gate_verdict,
            "exec_result": copy.deepcopy(dict(exec_result)) if isinstance(exec_result, Mapping) else exec_result,
            "submit_outcome": copy.deepcopy(dict(submit_outcome)) if isinstance(submit_outcome, Mapping) else submit_outcome,
        }
        return self._emit_record(rec)

    def finalize(
        self,
        *,
        case_id: str,
        rooms: Sequence[Mapping[str, Any]],
        ledger_rows: Sequence[Mapping[str, Any]] | None = None,
        violations: Sequence[str] | None = None,
        end_reason: str = "COMPLETED",
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Tổng hợp `run_summary.json`, tách riêng `agent_active_ms` và `human_otp_wait_ms`."""
        by_model: dict[str, dict[str, Any]] = {}
        rows = list(ledger_rows or [])
        if not rows and not self.remote_only and self.ledger_path is not None and self.ledger_path.is_file():
            for ln in self.ledger_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    rows.append(json.loads(ln))
                except Exception:  # noqa: BLE001
                    continue

        total_cost = 0.0
        total_in = 0
        total_out = 0
        for row in rows:
            m = str(row.get("model") or "unknown")
            bucket = by_model.setdefault(
                m,
                {
                    "calls": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "reasoning_tokens": 0,
                    "cached_input_tokens": 0,
                    "standardized_cost_usd": 0.0,
                },
            )
            bucket["calls"] += 1
            in_t = int(row.get("input_tokens", 0) or 0)
            out_t = int(row.get("output_tokens", 0) or 0)
            reas_t = int(row.get("reasoning_tokens", 0) or 0)
            cache_t = int(row.get("cached_input_tokens", 0) or 0)
            c = float(row.get("standardized_cost_usd", row.get("cost_usd", 0.0)) or 0.0)
            bucket["input_tokens"] += in_t
            bucket["output_tokens"] += out_t
            bucket["reasoning_tokens"] += reas_t
            bucket["cached_input_tokens"] += cache_t
            bucket["standardized_cost_usd"] = round(bucket["standardized_cost_usd"] + c, 8)
            total_in += in_t
            total_out += out_t
            total_cost += c

        summary: dict[str, Any] = {
            "record_type": "run_summary",
            "run_id": self.run_id,
            "case_id": case_id,
            "ts_iso": utc_now_iso(),
            "step_count": self.step_count,
            "agent_active_ms": round(self.agent_active_ms, 3),
            "human_otp_wait_ms": round(self.human_otp_wait_ms, 3),
            "rooms": [dict(r) for r in rooms],
            "tokens_and_cost_by_model": by_model,
            "total_input_tokens": total_in,
            "total_output_tokens": total_out,
            "total_standardized_cost_usd": round(total_cost, 8),
            "violations": list(dict.fromkeys(violations or [])),
            "end_reason": str(end_reason),
            "redacted": True,
        }
        if extra:
            summary.update(dict(extra))
        safe = self.redactor.redact_obj(summary)

        if self.remote_telemetry_url:
            try:
                _post_telemetry_event(self.remote_telemetry_url, self.remote_headers, safe)
            except Exception as e:  # noqa: BLE001
                self.remote_push_errors.append(f"{type(e).__name__}: {str(e)[:120]}")
        if not self.remote_only and self.summary_path is not None:
            self.summary_path.parent.mkdir(parents=True, exist_ok=True)
            self.summary_path.write_text(json.dumps(safe, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return safe
