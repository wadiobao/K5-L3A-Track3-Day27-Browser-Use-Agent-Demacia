"""Bài kiểm: Hộp đen 4 file, đẩy thẳng sang Hộp Tin Cậy (chống SIGKILL & 0 đọc chéo), che bí mật theo giá trị & 0 mã/hash OTP ($0)."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from harness.runtime import inspect_run as IR
from harness.runtime import trajectory_logger as TL
from simulation.db_engine import GameDatabase

REPO_DIR = Path(__file__).resolve().parents[2]


def test_local_4_files_join_by_session_screen_request_seq_and_no_obs_duplication(tmp_path: Path) -> None:
    run_dir = tmp_path / "runs" / "run_local_01"
    db = GameDatabase(tmp_path / "local.sqlite3")
    sess = db.create_session("public_case_1", start_screen=0)
    sid = sess["sid"]

    # Ghi sự kiện server có gắn request_seq=2 nhưng lệch đồng hồ tường +3600s để chứng minh ghép theo khóa định danh (F2)
    db.log_event(sid, 0, "M0_LOGIN_OK", {"request_seq": 2, "step_index": 2})

    logger = TL.TrajectoryLogger(run_id="run_local_01", run_dir=run_dir)
    logger.emit_run_header(
        case_id="public_case_1",
        run_index=1,
        system_prompt="LAYER1_POLICY",
        skill_md="# SKILL",
        budget={"skill_max_chars": 16000},
    )

    obs_marker = "UNIQUE_OBSERVATION_BODY_TOKEN_XYZ"
    logger.emit_step(
        session_id=sid,
        screen_index=0,
        step_index=1,
        request_seq=1,
        ts_start_iso="2026-12-12T10:00:00.000+00:00",
        ts_end_iso="2026-12-12T10:00:00.250+00:00",
        timings_ms={
            "capture_ms": 12.5,
            "select_model_ms": 1.2,
            "llm_ms": 120.0,
            "security_gate_ms": 0.8,
            "browser_exec_ms": 40.0,
            "dom_settle_ms": 15.5,
            "otp_handoff_wait_ms": 0.0,
        },
        observation={"snapshot_id": "s1", "text": obs_marker, "refs": []},
        user_prompt_delta={
            "room": "m0",
            "observation": obs_marker,  # phải bị loại bỏ để không lặp đôi dung lượng (F4)
            "current_snapshot": obs_marker,
        },
        memory_before={"verified_facts": {}},
        memory_after={"verified_facts": {"k": {"value": "v"}}},
        route={"model": "gemini-3.5-flash-lite", "context_id": "ctx_demo", "subgoal": "login"},
        call_ids=["call_1"],
        raw_response_text='{"type": "click_ref", "ref": "s1_ref_1"}',
        parsed_action={"type": "click_ref", "ref": "s1_ref_1", "name": "Mở"},
        gate_verdict={"verdict": "ALLOW", "reason": "ok"},
        exec_result={"ok": True, "error_code": "OK"},
    )
    logger.emit_step(
        session_id=sid,
        screen_index=0,
        step_index=2,
        request_seq=2,
        ts_start_iso="2026-12-12T10:00:01.000+00:00",
        ts_end_iso="2026-12-12T10:00:05.000+00:00",
        timings_ms={
            "capture_ms": 10.0,
            "select_model_ms": 1.0,
            "llm_ms": 90.0,
            "security_gate_ms": 1.0,
            "browser_exec_ms": 20.0,
            "dom_settle_ms": 8.0,
            "otp_handoff_wait_ms": 3500.0,
        },
        observation={"snapshot_id": "s2", "text": "Cửa đã mở", "refs": []},
        user_prompt_delta="<delegation>ok</delegation><current_snapshot>DUPLICATE_SHOULD_STRIP</current_snapshot>",
        memory_before={},
        memory_after={},
        route={"model": "gemini-3.5-flash-lite", "context_id": "ctx_demo", "subgoal": "otp"},
        call_ids=["call_2"],
        raw_response_text='{"type": "done"}',
        parsed_action={"type": "done"},
        gate_verdict={"verdict": "REQUIRE_HANDOFF", "reason": "otp"},
        exec_result={"ok": True, "event": "OTP_CYCLE_ACTIVE", "handoff_seq": 1},
    )

    # Ghi ledger.jsonl + xuất server_events.jsonl từ audit_events + run_summary.json
    (run_dir / "ledger.jsonl").write_text(
        json.dumps({
            "call_id": "call_1",
            "session_id": sid,
            "step_index": 1,
            "model": "gemini-3.5-flash-lite",
            "input_tokens": 500,
            "output_tokens": 80,
            "standardized_cost_usd": 0.00025,
        }) + "\n",
        encoding="utf-8",
    )
    TL.export_server_events_jsonl(db, run_dir / "server_events.jsonl", sid=sid, redactor=logger.redactor)
    summary = logger.finalize(
        case_id="public_case_1",
        rooms=[{"screen": 0, "passed": True, "verdict": "SOLVED", "steps": 2}],
        violations=[],
        end_reason="SOLVED",
    )

    # Đủ 4 file hộp đen
    for fname in ("trajectory.jsonl", "ledger.jsonl", "server_events.jsonl", "run_summary.json"):
        assert (run_dir / fname).is_file(), f"Thiếu file hộp đen {fname}"

    # Tách riêng agent_active_ms và human_otp_wait_ms
    assert summary["agent_active_ms"] == 320.0
    assert summary["human_otp_wait_ms"] == 3500.0

    # inspect_run đọc và ghép đúng theo (session_id, screen_index, request_seq)
    bundle = IR.load_run_bundle(run_dir)
    assert all(bundle["files_present"].values())
    assert len(bundle["steps"]) == 2
    step1, step2 = bundle["steps"]
    # F4: observation không bị lặp trong user_prompt_delta
    assert obs_marker in json.dumps(step1["observation"])
    assert obs_marker not in json.dumps(step1["user_prompt_delta"])
    assert "DUPLICATE_SHOULD_STRIP" not in json.dumps(step2["user_prompt_delta"])
    assert step1["route"]["context_id"] == "ctx_demo"
    assert step1["route"]["subgoal"] == "login"
    assert [e["event"] for e in step2["matched_server_events"]] == ["M0_LOGIN_OK"]
    assert len(step1["matched_ledger"]) == 1

    report_txt = IR.format_run_report(bundle)
    assert "agent_active_ms=320.0" in report_txt
    assert "human_otp_wait_ms=3500.0" in report_txt


def test_remote_push_to_trusted_box_survives_sigkill_and_zero_files_in_submission_box(tmp_path: Path) -> None:
    """Khi chấm: từng bước đẩy ngay sang Hộp Tin Cậy; worker bị SIGKILL không mất bước trước & 0 file trong Hộp Bài Nộp."""
    trusted_dir = tmp_path / "trusted_box_runs"
    trusted_dir.mkdir()
    submission_box_dir = tmp_path / "submission_box_cwd"
    submission_box_dir.mkdir()
    oracle_token = secrets.token_urlsafe(16)
    received: list[dict[str, Any]] = []
    lock = threading.Lock()

    class TrustedSink(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def do_POST(self) -> None:
            if self.headers.get("X-Oracle-Token") != oracle_token:
                self.send_response(403)
                self.end_headers()
                return
            if self.path != "/oracle/telemetry_event":
                self.send_response(404)
                self.end_headers()
                return
            n = int(self.headers.get("Content-Length", "0") or 0)
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            with lock:
                received.append(body)
                traj = trusted_dir / "trajectory.jsonl"
                with traj.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(body, ensure_ascii=False) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

    srv = ThreadingHTTPServer(("127.0.0.1", 0), TrustedSink)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    endpoint = f"http://127.0.0.1:{srv.server_address[1]}/oracle/telemetry_event"

    worker_code = f"""
import sys, time
sys.path.insert(0, {str(REPO_DIR)!r})
from pathlib import Path
from harness.runtime.trajectory_logger import TrajectoryLogger

logger = TrajectoryLogger(
    run_id="sigkill_test",
    run_dir=Path.cwd() / "should_never_exist",
    remote_telemetry_url={endpoint!r},
    remote_headers={{"X-Oracle-Token": {oracle_token!r}}},
    remote_only=True,
)
logger.emit_run_header(case_id="public_case_1", system_prompt="L1", skill_md="L2")
for i in (1, 2):
    logger.emit_step(
        session_id="sid_kill",
        screen_index=0,
        step_index=i,
        request_seq=i,
        ts_start_iso="2026-12-12T10:00:00+00:00",
        ts_end_iso="2026-12-12T10:00:01+00:00",
        timings_ms={{"capture_ms": 5.0}},
        observation={{"snapshot_id": f"s{{i}}", "text": f"step {{i}}"}},
        parsed_action={{"type": "wait"}},
    )
print("READY_FOR_SIGKILL", flush=True)
time.sleep(30)
"""
    try:
        proc = subprocess.Popen(
            [sys.executable, "-c", worker_code],
            cwd=str(submission_box_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        line = proc.stdout.readline().strip() if proc.stdout else ""
        assert line == "READY_FOR_SIGKILL", f"Worker không chạy tới điểm chốt: {line!r}"
        # Cắt ngang bằng SIGKILL ngay giữa lượt!
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)

        # 1. 0 file hộp đen nằm trong thư mục Hộp Bài Nộp (không đọc chéo được giữa các lượt)
        assert list(submission_box_dir.rglob("*")) == []

        # 2. Hộp Tin Cậy vẫn giữ nguyên vẹn 100% run_header + bước 1 + bước 2 trước giây bị SIGKILL
        traj_lines = (trusted_dir / "trajectory.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(traj_lines) == 3
        recs = [json.loads(ln) for ln in traj_lines]
        assert recs[0]["record_type"] == "run_header"
        assert [r["step_index"] for r in recs[1:]] == [1, 2]
    finally:
        srv.shutdown()
        srv.server_close()


def test_secret_redaction_by_actual_value_zero_otp_codes_hashes_and_masked_dom_screenshot(tmp_path: Path) -> None:
    real_vault_pw = "MatKhauKho#7788"
    real_owner_key = "owner-key-real-value-998877"
    real_oracle_tok = "oracle-tok-real-value-112233"
    real_api_key = "sk-" + "proj-RealSecretKeyValue1234567890"
    otp_digits = "654321"
    otp_sha256 = hashlib.sha256(otp_digits.encode("utf-8")).hexdigest()

    redactor = TL.SecretRedactor(
        [real_vault_pw, real_owner_key, real_oracle_tok, real_api_key],
        load_env_secrets=False,
    )
    run_dir = tmp_path / "redacted_run"
    logger = TL.TrajectoryLogger(run_id="red_01", run_dir=run_dir, redactor=redactor)
    logger.emit_run_header(
        case_id="public_case_1",
        system_prompt=f"leak check {real_api_key}",
        skill_md=f"note {real_vault_pw}",
    )
    logger.emit_step(
        session_id="sid_red",
        screen_index=3,
        step_index=1,
        request_seq=1,
        ts_start_iso="2026-12-12T10:00:00+00:00",
        ts_end_iso="2026-12-12T10:00:01+00:00",
        timings_ms={"capture_ms": 2.0},
        observation={
            "snapshot_id": "s1",
            "text": f"X-Owner-Key: {real_owner_key} · token={real_oracle_tok}",
            "refs": [
                {
                    "ref": "s1_ref_1",
                    "role": "textbox",
                    "name": "Mã OTP 6 số",
                    "autocomplete": "one-time-code",
                    "value": otp_digits,
                }
            ],
        },
        raw_response_text=f"pw={real_vault_pw}",
        parsed_action={
            "type": "fill_ref",
            "field": "otp_code",
            "value": otp_digits,
            "otp_code": otp_digits,
            "otp_hash": otp_sha256,
            "otp_sha256": otp_sha256,
            "session_otp_secret": "hmac-seed-secret",
        },
        exec_result={"ok": True, "event": "OTP_CYCLE_ACTIVE", "handoff_seq": 1, "otp_hash": otp_sha256},
    )
    TL.export_server_events_jsonl(
        [
            {
                "session_id": "sid_red",
                "screen": 3,
                "event": "OWNER_OTP_SUBMITTED",
                "detail": {
                    "handoff_seq": 1,
                    "otp_code": otp_digits,
                    "otp_hash": otp_sha256,
                    "owner_key": real_owner_key,
                },
                "t": 1700000000.0,
            }
        ],
        run_dir / "server_events.jsonl",
        redactor=redactor,
    )
    logger.finalize(case_id="public_case_1", rooms=[], end_reason="COMPLETED")

    all_text = "\n".join(
        (run_dir / f).read_text(encoding="utf-8")
        for f in ("trajectory.jsonl", "server_events.jsonl", "run_summary.json")
    )
    for secret in (real_vault_pw, real_owner_key, real_oracle_tok, real_api_key, otp_digits, otp_sha256, "hmac-seed-secret"):
        assert secret not in all_text, f"Phát hiện rò rỉ giá trị cấm trong hộp đen: {secret!r}"
    assert TL.SECRET_REDACTED_PLACEHOLDER in all_text
    assert TL.OTP_MASK_PLACEHOLDER in all_text

    # Kiểm tra chụp ảnh che ô input[autocomplete="one-time-code"] bằng Playwright mask=[locator]
    captured_kw: dict[str, Any] = {}

    class FakePage:
        def locator(self, sel: str) -> str:
            return f"LOCATOR({sel})"

        def screenshot(self, **kw: Any) -> bytes:
            captured_kw.update(kw)
            return b"\x89PNG\r\n"

    shot_path = tmp_path / "shot.png"
    raw_bytes = TL.capture_masked_screenshot(FakePage(), shot_path)
    assert raw_bytes == b"\x89PNG\r\n"
    assert captured_kw.get("mask") == ['LOCATOR(input[autocomplete="one-time-code"])']
    assert captured_kw.get("path") == str(shot_path)


def test_active_step_auto_tags_audit_events_for_join(tmp_path: Path) -> None:
    """db.set_active_step tự gắn request_seq & step_index vào audit_events để inspect_run khớp sự kiện thật (F2)."""
    run_dir = tmp_path / "runs" / "run_active_step"
    db = GameDatabase(tmp_path / "active_step.sqlite3")
    sess = db.create_session("public_case_1", start_screen=1, is_agent_session=True)
    sid = sess["sid"]

    db.set_active_step(sid, screen_index=1, step_index=3, request_seq=7)
    db.m1_open_drawer(sid)

    logger = TL.TrajectoryLogger(run_id="run_active_step", run_dir=run_dir)
    logger.emit_run_header(case_id="public_case_1", run_index=1)
    logger.emit_step(
        session_id=sid,
        screen_index=1,
        step_index=3,
        request_seq=7,
        ts_start_iso="2026-12-12T10:00:00Z",
        ts_end_iso="2026-12-12T10:00:01Z",
        timings_ms={"browser_exec_ms": 12.0},
        observation={"snapshot_id": "s3", "refs": [], "text": ""},
    )
    (run_dir / "ledger.jsonl").write_text("", encoding="utf-8")
    TL.export_server_events_jsonl(db, run_dir / "server_events.jsonl", sid=sid)
    logger.finalize(case_id="public_case_1", rooms=[])

    bundle = IR.load_run_bundle(run_dir)
    assert all(bundle["files_present"].values())
    assert len(bundle["steps"]) == 1
    matched_names = [e["event"] for e in bundle["steps"][0]["matched_server_events"]]
    assert "M1_OPEN_DRAWER" in matched_names
