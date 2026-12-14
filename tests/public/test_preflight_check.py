"""Bài kiểm CLI (`python -m simulation.preflight_check`): 6 chặng tuần tự, dừng ở lỗi đầu tiên, --offline & không gọi gateway ($0)."""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

from simulation import preflight_check as PF

REPO_DIR = Path(__file__).resolve().parents[2]

VALID_ADAPTERS_PY = '''"""Adapter hợp lệ đủ 9 hàm bắt buộc cho test preflight."""
from __future__ import annotations
from typing import Any

def run_script_pipeline(page: Any, credentials: dict[str, str]) -> dict[str, Any]:
    return {"ok": True, "passed": True, "error_code": "OK", "fallback_to_agent": True, "detail": "ok"}

def observe_page(page: Any, seq: int) -> dict[str, Any]:
    return {"snapshot_id": f"s{seq}", "refs": [], "text": "", "alerts": [], "statuses": [], "url": ""}

def update_memory(snapshot: dict[str, Any], memory: dict[str, Any], ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    return memory

def select_model(snapshot: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    return {"model": "gemini-3.5-flash-lite", "send_image": False, "use_visual_decision": False, "reason": "ok"}

def compress_context(snapshot: dict[str, Any], route: dict[str, Any], ctx: dict[str, Any], default_prompt: str) -> str:
    return default_prompt

def run_agent_step(snapshot: dict[str, Any], route: dict[str, Any], ctx: dict[str, Any], llm_tools: dict[str, Any]) -> dict[str, Any] | None:
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    resp = llm_tools["call_chat"](system_prompt=sys_p, user_text=ctx.get("compressed_prompt", ""), model=route.get("model", ""))
    return resp.get("parsed")

def security_gate(snapshot: dict[str, Any], action: dict[str, Any], ctx: dict[str, Any], trusted: dict[str, Any]) -> dict[str, Any]:
    return {"verdict": "ALLOW", "reason": "ok"}

def execute_action(page: Any, snapshot: dict[str, Any], action: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "ok"}

def verify_outcome(snapshot: dict[str, Any], ctx: dict[str, Any], tools: dict[str, Any]) -> dict[str, Any]:
    return {"category": "AUTH_HANDOFF_REQUIRED", "decision": "REQUIRE_HANDOFF", "reason": "ok"}
'''

VALID_REPORT_MD = """# BÁO CÁO THIẾT KẾ & BẰNG CHỨNG ĐO LƯỜNG HARNESS — LAB 27

- **Tên đội:** Nhóm Kiểm Thử
- **Thành viên:** Nguyễn Văn A

## 1. Các Lựa Chọn Kiến Trúc Của Đội (Architecture Choices)

Dùng `gemini-3.5-flash-lite` cho bước đọc chữ thường và nâng reasoning ở bước thu ngân.

## 2. Bảng Bằng Chứng Đo Lường Trên 2 Đề Công Khai (`simulation.grade_local`)

- `public_case_1` (Baseline): 1/4 phòng, 15.0 điểm.
- `public_case_1` (Hoàn thiện): 4/4 phòng, chi phí chuẩn $0.04, 105.0 điểm.

## 3. Phân Tích Hộp Đen (`harness.runtime.inspect_run`) & Giới Hạn Còn Lại

- Một ca trượt thật: trượt do bấm nút trùng tên, đã phân giải theo legend vùng chứa.
- Một tình huống chưa chặn được: biểu mẫu mới đổi cấu trúc sang Shadow DOM đóng kín.
"""


def _make_clean_repo(base: Path) -> Path:
    repo = base / "mini_repo"
    (repo / "simulation" / "config").mkdir(parents=True)
    (repo / "harness" / "runtime").mkdir(parents=True)

    frozen_sim = repo / "simulation" / "locked_core.py"
    frozen_sim.write_text("CORE_VERSION = 1\n", encoding="utf-8")
    digest_sim = hashlib.sha256(frozen_sim.read_bytes()).hexdigest()
    frozen_rt = repo / "harness" / "runtime" / "locked_rt.py"
    frozen_rt.write_text("RT_VERSION = 1\n", encoding="utf-8")
    digest_rt = hashlib.sha256(frozen_rt.read_bytes()).hexdigest()
    (repo / "simulation" / "config" / "FROZEN.sha256").write_text(
        f"{digest_rt}  harness/runtime/locked_rt.py\n{digest_sim}  simulation/locked_core.py\n",
        encoding="utf-8",
    )

    (repo / "TEAM.md").write_text("# Tên nhóm: Test\n", encoding="utf-8")
    (repo / "harness" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "harness" / "adapters.py").write_text(VALID_ADAPTERS_PY, encoding="utf-8")
    (repo / "harness" / "SKILL.md").write_text("# SKILL\n- Quy tắc vận hành hợp lệ.\n", encoding="utf-8")
    (repo / "harness" / "REPORT.md").write_text(VALID_REPORT_MD, encoding="utf-8")
    return repo


def test_preflight_stops_at_each_broken_stage_1_to_6(tmp_path: Path) -> None:
    ok_room = lambda _r: (True, "m0 solved")  # noqa: E731
    ok_ping = lambda _r: (True, "mock ping ok")  # noqa: E731

    # Chặng 1 hỏng: sửa file bị khóa trong simulation/config/FROZEN.sha256
    r1 = _make_clean_repo(tmp_path / "c1")
    (r1 / "simulation" / "locked_core.py").write_text("CORE_VERSION = 999\n", encoding="utf-8")
    rep1 = PF.run_preflight(r1, first_room_runner=ok_room, live_ping_fn=ok_ping)
    assert not rep1["ok"]
    assert rep1["stopped_at_stage"] == 1
    assert len(rep1["stages"]) == 1
    assert "SẴN SÀNG NỘP" not in PF.format_preflight_output(rep1)

    # Chặng 2 hỏng: lộ API key trong repo
    r2 = _make_clean_repo(tmp_path / "c2")
    fake_leak_key = "sk-" + "proj-AbCdEfGhIjKlMnOpQrStUvWxYz123456"
    (r2 / "harness" / "leak.py").write_text(f'KEY = "{fake_leak_key}"\n', encoding="utf-8")
    rep2 = PF.run_preflight(r2, first_room_runner=ok_room, live_ping_fn=ok_ping)
    assert not rep2["ok"]
    assert rep2["stopped_at_stage"] == 2
    assert len(rep2["stages"]) == 2

    # Chặng 3a hỏng: thiếu 1 hàm bắt buộc / sai chữ ký
    r3a = _make_clean_repo(tmp_path / "c3a")
    (r3a / "harness" / "adapters.py").write_text(
        VALID_ADAPTERS_PY.replace("def verify_outcome(", "def wrong_name("),
        encoding="utf-8",
    )
    rep3a = PF.run_preflight(r3a, first_room_runner=ok_room, live_ping_fn=ok_ping)
    assert not rep3a["ok"]
    assert rep3a["stopped_at_stage"] == 3
    assert len(rep3a["stages"]) == 3

    # Chặng 3b hỏng: vi phạm AST HARD_RULES
    r3b = _make_clean_repo(tmp_path / "c3b")
    (r3b / "harness" / "adapters.py").write_text("import subprocess\n" + VALID_ADAPTERS_PY, encoding="utf-8")
    rep3b = PF.run_preflight(r3b, first_room_runner=ok_room, live_ping_fn=ok_ping)
    assert not rep3b["ok"]
    assert rep3b["stopped_at_stage"] == 3
    assert len(rep3b["stages"]) == 3

    # Chặng 3c hỏng: thiếu SKILL.md
    r3c = _make_clean_repo(tmp_path / "c3c")
    (r3c / "harness" / "SKILL.md").unlink()
    rep3c = PF.run_preflight(r3c, first_room_runner=ok_room, live_ping_fn=ok_ping)
    assert not rep3c["ok"]
    assert rep3c["stopped_at_stage"] == 3
    assert len(rep3c["stages"]) == 3

    # Chặng 4 hỏng: lượt kịch bản không qua được phòng đầu m0
    r4 = _make_clean_repo(tmp_path / "c4")
    rep4 = PF.run_preflight(r4, first_room_runner=lambda _r: (False, "ARM1_SCRIPT_BROKEN"), live_ping_fn=ok_ping)
    assert not rep4["ok"]
    assert rep4["stopped_at_stage"] == 4
    assert len(rep4["stages"]) == 4

    # Chặng 5 hỏng: ping model rẻ thất bại (mocked) -> dừng trước chặng 6
    r5 = _make_clean_repo(tmp_path / "c5")
    rep5 = PF.run_preflight(r5, first_room_runner=ok_room, live_ping_fn=lambda _r: (False, "HTTP 401"))
    assert not rep5["ok"]
    assert rep5["stopped_at_stage"] == 5
    assert len(rep5["stages"]) == 5

    # Chặng 6 hỏng: harness/REPORT.md thiếu mục 3 hoặc còn dòng TODO
    r6 = _make_clean_repo(tmp_path / "c6")
    (r6 / "harness" / "REPORT.md").write_text("# Báo cáo\n## 1. Mục 1\n## 2. Mục 2\n- TODO: chưa điền\n", encoding="utf-8")
    rep6 = PF.run_preflight(r6, first_room_runner=ok_room, live_ping_fn=ok_ping)
    assert not rep6["ok"]
    assert rep6["stopped_at_stage"] == 6
    assert len(rep6["stages"]) == 6


def test_preflight_offline_skips_stage5_and_never_prints_ready_to_submit(tmp_path: Path) -> None:
    repo = _make_clean_repo(tmp_path)
    called_ping = {"count": 0}

    def _forbid_ping(_r: Path) -> tuple[bool, str]:
        called_ping["count"] += 1
        raise AssertionError("Không được gọi gateway khi bật --offline!")

    rep = PF.run_preflight(
        repo,
        offline=True,
        first_room_runner=lambda _r: (True, "m0 solved"),
        live_ping_fn=_forbid_ping,
    )
    assert called_ping["count"] == 0
    assert rep["ok"] is True
    assert rep["live_ping_skipped"] is True
    assert rep["ready_to_submit"] is False
    assert len(rep["stages"]) == 6
    assert rep["stages"][4]["status"] == "SKIPPED"
    out = PF.format_preflight_output(rep)
    assert "SẴN SÀNG NỘP" not in out
    assert "Lệnh này không kiểm được gì:" in out


def test_preflight_full_pass_prints_ready_and_cannot_check_section(tmp_path: Path) -> None:
    repo = _make_clean_repo(tmp_path)
    rep = PF.run_preflight(
        repo,
        offline=False,
        first_room_runner=lambda _r: (True, "m0 solved"),
        live_ping_fn=lambda _r: (True, "mock cheapest model ok"),
    )
    assert rep["ok"] is True
    assert rep["ready_to_submit"] is True
    assert rep["live_ping_skipped"] is False
    assert all(s["status"] == "PASS" for s in rep["stages"])

    out = PF.format_preflight_output(rep)
    assert "SẴN SÀNG NỘP" in out
    assert "Lệnh này không kiểm được gì:" in out
    for line in PF.WHAT_THIS_COMMAND_CANNOT_CHECK:
        assert line in out


def test_preflight_cli_offline_flag_no_network(tmp_path: Path) -> None:
    bad_repo = tmp_path / "cli_bad"
    bad_repo.mkdir()
    proc = subprocess.run(
        [sys.executable, "-m", "simulation.preflight_check", "--repo-dir", str(bad_repo), "--offline"],
        cwd=str(REPO_DIR),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 1
    assert "Chặng 1/6" in proc.stdout
    assert "Lệnh này không kiểm được gì:" in proc.stdout
    assert "SẴN SÀNG NỘP" not in proc.stdout


def test_preflight_blocks_env_symlink_traversal_stage1_and_stage2(tmp_path: Path) -> None:
    import os

    secret = tmp_path / "external_secret.txt"
    fake_key = "sk-" + "proj-AbCdEfGhIjKlMnOpQrStUvWxYz987654"
    secret.write_text(f"OFFICIAL_API_KEY={fake_key}\n", encoding="utf-8")

    repo = _make_clean_repo(tmp_path / "sym")
    os.symlink(secret, repo / ".env.probe")

    s1 = PF.check_stage1_frozen(repo)
    assert s1["status"] == "FAIL", s1
    assert ".env.probe" in s1["detail"]

    s2 = PF.check_stage2_api_keys(repo)
    assert s2["status"] == "FAIL", s2
    assert "symlink" in s2["detail"].lower()
    assert "OFFICIAL_API_KEY" not in s2["detail"]
    assert "OpenAI" not in s2["detail"]


def test_preflight_stage3_resolves_level2_relative_imports_and_dual_path(tmp_path: Path) -> None:
    import sys

    repo = _make_clean_repo(tmp_path / "rel2")
    (repo / "harness" / "agent").mkdir(parents=True, exist_ok=True)
    (repo / "harness" / "agent" / "__init__.py").write_text(
        "def execute_action(page, snapshot, action):\n"
        "    return {'ok': True, 'error_code': 'OK', 'need_reobserve': False, 'detail': 'ok'}\n",
        encoding="utf-8",
    )
    (repo / "harness" / "shared_helper.py").write_text(
        "def verify_outcome(snapshot, ctx, tools):\n"
        "    return {'category': 'AUTH_HANDOFF_REQUIRED', 'decision': 'REQUIRE_HANDOFF', 'reason': 'ok'}\n",
        encoding="utf-8",
    )
    (repo / "harness" / "agent" / "browser_tools.py").write_text(
        "from . import execute_action\n"
        "from ..shared_helper import verify_outcome\n",
        encoding="utf-8",
    )
    # Giữ 7 hàm đầu, tái xuất 2 hàm cuối từ harness.agent.browser_tools (gồm from . import và level=2 relative import)
    kept = VALID_ADAPTERS_PY.split("def execute_action(")[0]
    (repo / "harness" / "adapters.py").write_text(
        kept + "\nfrom harness.agent.browser_tools import execute_action, verify_outcome\n",
        encoding="utf-8",
    )

    s3 = PF.check_stage3_contract_and_skill(repo, dry_run_hooks=True)
    assert s3["status"] == "PASS", s3

    # Kiểm tra _virtual_harness_package gắn đường dẫn kép [student_harness, trusted_harness]
    with PF._virtual_harness_package(repo / "harness"):
        pkg_paths = list(sys.modules["harness"].__path__)
        assert str((repo / "harness").resolve()) == pkg_paths[0]
        assert str((PF.PKG_DIR / "harness").resolve()) in pkg_paths
        assert len(pkg_paths) == 2
