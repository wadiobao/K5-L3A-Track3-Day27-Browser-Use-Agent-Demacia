"""Bài kiểm công khai offline ($0): vùng tự do `TEAM.md` + `harness/*`, chống can thiệp vùng khóa, smoke-test khô & luật AST."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

from simulation import ast_rules
from simulation import preflight_check as PF
from harness.runtime.harness_hooks import (
    MAX_HARNESS_CALLS_PER_STEP,
    MAX_STEP_PROMPT_CHARS,
    StepLLMTools,
    apply_compress_context,
    run_agent_step_hook,
)
from harness.runtime.types import CompressContextFn, LLMTools, RunAgentStepFn

REPO_DIR = Path(__file__).resolve().parents[2]

VALID_ADAPTERS_PY = '''"""Adapter hợp lệ đủ 9 hàm bắt buộc cho test harness/*."""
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

## 1. Các Lựa Chọn Kiến Trúc Của Đội

Dùng model nhẹ cho bước thường và nâng bậc khi có cảnh báo.

## 2. Bảng Bằng Chứng Đo Lường

- Trước khi sửa: 1/4 phòng.
- Sau khi sửa: 4/4 phòng, chi phí chuẩn $0.04.

## 3. Phân Tích Hộp Đen & Giới Hạn Còn Lại

- Đã phân giải nút trùng tên theo vùng chứa; chưa chặn được trang Shadow DOM đóng kín.
"""


def _make_clean_repo(base: Path) -> Path:
    repo = base / "mini_repo"
    (repo / "simulation" / "config").mkdir(parents=True)
    (repo / "harness" / "runtime").mkdir(parents=True)
    (repo / "harness" / "pipelines").mkdir(parents=True)
    (repo / "harness" / "agent").mkdir(parents=True)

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


# =========================================================================== (a) harness/* modular & frozen zone
def test_harness_helper_module_passes_stage1_and_stage3(tmp_path: Path) -> None:
    repo = _make_clean_repo(tmp_path)
    (repo / "harness" / "custom_helper.py").write_text(
        "def pick_label(items: list[str]) -> str:\n    return items[0] if items else ''\n",
        encoding="utf-8",
    )
    (repo / "harness" / "adapters.py").write_text(
        VALID_ADAPTERS_PY.replace(
            "from typing import Any\n",
            "from typing import Any\nfrom harness import custom_helper\nfrom .custom_helper import pick_label\n",
            1,
        ),
        encoding="utf-8",
    )
    st1 = PF.check_stage1_frozen(repo)
    st3 = PF.check_stage3_contract_and_skill(repo)
    assert st1["status"] == "PASS", st1
    assert st3["status"] == "PASS", st3
    assert ast_rules.scan_source("from harness import router\nfrom .router import choose_route\n") == []


def test_harness_helper_hard_rule_violation_fails_stage3_with_filename(tmp_path: Path) -> None:
    repo = _make_clean_repo(tmp_path)
    (repo / "harness" / "custom_helper.py").write_text(
        "import subprocess\n\ndef bad() -> int:\n    return 0\n",
        encoding="utf-8",
    )
    st1 = PF.check_stage1_frozen(repo)
    st3 = PF.check_stage3_contract_and_skill(repo)
    assert st1["status"] == "PASS", st1
    assert st3["status"] == "FAIL", st3
    assert "harness/custom_helper.py" in st3["detail"]


def test_frozen_modification_stray_file_and_symlink_escape_fail_stage1(tmp_path: Path) -> None:
    # 1. Sửa file bị khóa trong FROZEN.sha256 -> FAIL chặng 1 (cả simulation/ lẫn harness/runtime/)
    r_mod = _make_clean_repo(tmp_path / "mod")
    (r_mod / "simulation" / "locked_core.py").write_text("CORE_VERSION = 999\n", encoding="utf-8")
    st_mod = PF.check_stage1_frozen(r_mod)
    assert st_mod["status"] == "FAIL"
    assert "simulation/locked_core.py" in st_mod["detail"]

    r_mod_rt = _make_clean_repo(tmp_path / "mod_rt")
    (r_mod_rt / "harness" / "runtime" / "locked_rt.py").write_text("RT_VERSION = 999\n", encoding="utf-8")
    st_mod_rt = PF.check_stage1_frozen(r_mod_rt)
    assert st_mod_rt["status"] == "FAIL"
    assert "harness/runtime/locked_rt.py" in st_mod_rt["detail"]

    # 2. Thêm file mới nằm ngoài vùng được phép sửa (simulation/evil.py hoặc harness/runtime/evil.py) -> FAIL chặng 1
    r_stray = _make_clean_repo(tmp_path / "stray")
    (r_stray / "simulation" / "evil.py").write_text("X = 1\n", encoding="utf-8")
    st_stray = PF.check_stage1_frozen(r_stray)
    assert st_stray["status"] == "FAIL"
    assert "simulation/evil.py" in st_stray["detail"]

    r_stray_rt = _make_clean_repo(tmp_path / "stray_rt")
    (r_stray_rt / "harness" / "runtime" / "evil.py").write_text("X = 1\n", encoding="utf-8")
    st_stray_rt = PF.check_stage1_frozen(r_stray_rt)
    assert st_stray_rt["status"] == "FAIL"
    assert "harness/runtime/evil.py" in st_stray_rt["detail"]

    # 3. Đặt symlink trong harness/ trỏ ra file ngoài harness/ -> FAIL chặng 1
    r_sym = _make_clean_repo(tmp_path / "sym")
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("secret\n", encoding="utf-8")
    (r_sym / "harness" / "link.py").symlink_to(outside)
    st_sym = PF.check_stage1_frozen(r_sym)
    assert st_sym["status"] == "FAIL"
    assert "harness/link.py" in st_sym["detail"]


def test_is_harness_owned_path_and_repo_mutable_json() -> None:
    assert PF.is_harness_owned_path("TEAM.md") is True
    assert PF.is_harness_owned_path("harness/x.py") is True
    assert PF.is_harness_owned_path("harness/agent/helper.py") is True
    assert PF.is_harness_owned_path("harness/pipelines/script_pipeline.py") is True
    assert PF.is_harness_owned_path("harness/runtime/runner.py") is False
    assert PF.is_harness_owned_path("simulation/cases.py") is False
    assert PF.is_harness_owned_path("harness/../simulation/a.py") is False
    assert PF.is_harness_owned_path("/abs") is False
    assert PF.is_harness_owned_path("harness") is False

    mutable_cfg = json.loads((REPO_DIR / "simulation" / "config" / "MUTABLE.json").read_text(encoding="utf-8"))
    assert "TEAM.md" in mutable_cfg.get("mutable", [])
    assert "harness/agent/*" in mutable_cfg.get("mutable", [])
    assert "harness/pipelines/*" in mutable_cfg.get("mutable", [])
    assert "harness/runtime/**" in mutable_cfg.get("readonly_globs", [])

    assert CompressContextFn is not None
    assert RunAgentStepFn is not None
    assert LLMTools is not None
    assert MAX_HARNESS_CALLS_PER_STEP == 3
    assert MAX_STEP_PROMPT_CHARS == 60_000
    assert callable(apply_compress_context) and callable(run_agent_step_hook) and StepLLMTools is not None


# =========================================================================== (a2) vệ sinh gói harness/ + thử khô Chặng 3
def _stage1_detail(repo: Path) -> str:
    res = PF.check_stage1_frozen(repo)
    assert res["status"] == "FAIL", res
    return res["detail"]


def test_package_hygiene_limits_and_symlinks(tmp_path: Path) -> None:
    # > 25 file .py
    r1 = _make_clean_repo(tmp_path / "many")
    for i in range(26):
        (r1 / "harness" / f"m{i}.py").write_text("X = 1\n", encoding="utf-8")
    assert "vượt tối đa 25" in _stage1_detail(r1)

    # > 512 KB
    r2 = _make_clean_repo(tmp_path / "big")
    (r2 / "harness" / "blob.py").write_text("X = '" + "a" * (513 * 1024) + "'\n", encoding="utf-8")
    assert "vượt tối đa 512 KB" in _stage1_detail(r2)

    # symlink, subdir, file lạ bị cấm (kể cả TEAM.md lạc vào trong harness/)
    r3 = _make_clean_repo(tmp_path / "sym_in")
    (r3 / "harness" / "real.py").write_text("X = 1\n", encoding="utf-8")
    (r3 / "harness" / "alias.py").symlink_to(r3 / "harness" / "real.py")
    assert "symlink không được phép: harness/alias.py" in _stage1_detail(r3)

    r4 = _make_clean_repo(tmp_path / "subdir")
    (r4 / "harness" / "pkg").mkdir()
    (r4 / "harness" / "pkg" / "x.py").write_text("X = 1\n", encoding="utf-8")
    assert "thư mục con không được phép: harness/pkg/" in _stage1_detail(r4)

    r5 = _make_clean_repo(tmp_path / "odd")
    (r5 / "harness" / "data.json").write_text("{}", encoding="utf-8")
    assert "file lạ trong harness/: harness/data.json" in _stage1_detail(r5)

    ok = _make_clean_repo(tmp_path / "ok")
    for i in range(23):
        (ok / "harness" / f"m{i}.py").write_text("X = 1\n", encoding="utf-8")
    assert PF.check_stage1_frozen(ok)["status"] == "PASS"  # 23 + __init__ + adapters = 25


def test_stage3_dry_runs_harness_functions_and_reports_actionable_errors(tmp_path: Path) -> None:
    def _repo_with_replace(old: str, new: str, tag: str) -> Path:
        repo = _make_clean_repo(tmp_path / tag)
        (repo / "harness" / "adapters.py").write_text(VALID_ADAPTERS_PY.replace(old, new, 1), encoding="utf-8")
        return repo

    good = _make_clean_repo(tmp_path / "good")
    assert PF.check_stage3_contract_and_skill(good)["status"] == "PASS"

    cases = [
        ("ném lỗi RuntimeError", "return resp.get(\"parsed\")", "raise RuntimeError('hỏng')", "err_rt"),
        ("trả list", "return resp.get(\"parsed\")", "return [1]", "err_list"),
        ("không hợp lệ", "return resp.get(\"parsed\")", "return {'type': 'exec_shell'}", "err_type"),
        ("trả int", "return default_prompt", "return 5", "err_int"),
        ("chuỗi rỗng", "return default_prompt", "return ''", "err_empty"),
        ("tham số", "def run_agent_step(snapshot: dict[str, Any], route: dict[str, Any], ctx: dict[str, Any], llm_tools: dict[str, Any])", "def run_agent_step(snapshot: dict[str, Any], route: dict[str, Any], ctx: dict[str, Any])", "err_arity"),
    ]
    for needle, old, new, tag in cases:
        res = PF.check_stage3_contract_and_skill(_repo_with_replace(old, new, tag))
        assert res["status"] == "FAIL", (needle, res)
        assert needle in res["detail"], (needle, res["detail"])
        assert res["fix"]


def test_stage3_dry_run_works_with_reexported_modules_and_custom_helpers(tmp_path: Path) -> None:
    repo = _make_clean_repo(tmp_path)
    (repo / "harness" / "my_custom_helper.py").write_text("def tag_prompt(p: str) -> str:\n    return p + ' [ctx]'\n", encoding="utf-8")
    (repo / "harness" / "compress_context.py").write_text(
        "from harness.my_custom_helper import tag_prompt\n\n"
        "def compress_context(snapshot, route, ctx, default_prompt):\n"
        "    return tag_prompt(default_prompt)\n",
        encoding="utf-8",
    )
    new_adapters = VALID_ADAPTERS_PY.replace(
        "def compress_context(snapshot: dict[str, Any], route: dict[str, Any], ctx: dict[str, Any], default_prompt: str) -> str:\n    return default_prompt\n",
        "from .compress_context import compress_context\n",
    )
    (repo / "harness" / "adapters.py").write_text(new_adapters, encoding="utf-8")
    assert PF.check_stage1_frozen(repo)["status"] == "PASS"
    assert PF.check_stage3_contract_and_skill(repo)["status"] == "PASS"
    assert not [k for k in sys.modules if k.startswith("_preflight_harness")]


# ----------------------------------------------------------------------------- sys.* rình khung ngăn xếp / trace bị cấm
@pytest.mark.parametrize("src", [
    "import sys\nsys.settrace(lambda *a: None)\n",
    "import sys\nsys.addaudithook(print)\n",
    "from sys import setprofile\n",
    "import sys\nf = sys._getframe(1)\n",
])
def test_sys_trace_and_frame_access_is_hard_rule(src: str) -> None:
    from simulation.ast_rules import scan_source

    findings = scan_source(src)
    assert any(f["rule_id"] == "INTROSPECT" and f["severity"] == "HARD" for f in findings), findings
