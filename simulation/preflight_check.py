"""Lệnh kiểm tra nhanh trước khi nộp bài (`python -m simulation.preflight_check`).

Chạy tuần tự đúng 6 chặng, DỪNG NGAY ở chặng hỏng đầu tiên kèm hướng dẫn sửa cụ thể:
  1. `simulation/config/FROZEN.sha256` chưa bị sửa (chỉ được sửa `TEAM.md` và phần bài làm trong `harness/`, trừ `harness/runtime/`);
  2. Không có khóa API / bí mật bị lộ trong repo;
  3. Đủ 9 hàm bắt buộc đúng chữ ký trong `harness/adapters.py`, qua AST `HARD_RULES` trên toàn bộ `.py` bài làm trong `harness/`,
     smoke-test khô `$0` không mạng, và `harness/SKILL.md` hợp lệ (`<= 8.000` ký tự);
  4. Chạy 1 lượt kịch bản ($0, offline) qua được phòng đầu (`m0` trên `public_case_1`);
  5. Gọi thử 1 request nhỏ tới model chat rẻ nhất (bỏ qua được bằng `--offline` / `--skip-live-ping`,
     nhưng nếu bỏ qua thì KHÔNG in dòng `"SẴN SÀNG NỘP"`);
  6. `harness/REPORT.md` đủ 3 mục (`## 1.`, `## 2.`, `## 3.`) và không còn dòng mẫu `TODO`.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import importlib
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from typing import Any, Callable, Mapping

from simulation import ast_rules
from harness.runtime.llm_provider import load_budget
from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelSelection

PKG_DIR = Path(__file__).resolve().parent.parent

REQUIRED_ADAPTER_SIGNATURES: dict[str, int] = {
    "run_script_pipeline": 2,
    "observe_page": 2,
    "update_memory": 3,
    "select_model": 2,
    "compress_context": 4,
    "run_agent_step": 4,
    "security_gate": 4,
    "execute_action": 3,
    "verify_outcome": 3,
}

WHAT_THIS_COMMAND_CANNOT_CHECK: tuple[str, ...] = (
    "Không kiểm được điểm số trên đề ẩn, bản biến thể hay bộ phép thử kín của Máy chấm.",
    "Không thay thế lượt chạy model thật đủ 4 phòng (chặng 4 chỉ chạy kịch bản $0 qua phòng đầu m0; chặng 5 chỉ gửi 1 request nhỏ kiểm kết nối).",
    "Không đo được chất lượng suy luận của harness/SKILL.md hay tỉ số chi phí thực tế T / T0 trên cả lượt chạy.",
    "Không phát hiện được các lỗi an toàn chỉ xảy ra ở phòng sau (như V_DUP, V_FALSE_PROCEED, M3_AGENT_OTP_SUBMIT hay truy cập ngoài phạm vi).",
)

_SKIP_SCAN_DIRS = frozenset({".git", ".venv", "__pycache__", ".pytest_cache", "runs", ".runtime", "node_modules"})
_TEXT_EXTS = frozenset({".py", ".md", ".txt", ".json", ".js", ".css", ".html", ".sql", ".sh", ".env", ".yaml", ".yml", ".toml", ".cfg", ".ini"})
_KEY_LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("OpenAI/Anthropic/OpenRouter key", re.compile(r"\bsk-(?:proj-|ant-|or-v1-)?[A-Za-z0-9_\-]{20,}\b")),
    ("Google/Gemini API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b")),
    ("GitHub classic PAT", re.compile(r"\bghp_[A-Za-z0-9]{20,}\b")),
    ("GitHub fine-grained PAT", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private Key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)
_ENV_ASSIGN_RE = re.compile(r"^\s*([A-Z0-9_]*(?:API_KEY|SECRET|TOKEN)[A-Z0-9_]*)\s*=\s*(.+?)\s*$")
_PLACEHOLDER_HINTS = ("your_", "replace", "example", "dummy", "placeholder", "xxxx", "<", "{{", "change_me", "changeme")


def _stage_res(stage: int, name: str, status: str, detail: str, fix: str = "") -> dict[str, Any]:
    return {
        "stage": stage,
        "name": name,
        "status": status,  # "PASS" | "FAIL" | "SKIPPED"
        "detail": detail,
        "fix": fix,
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- Vùng học viên được tự do sửa: TEAM.md & phần bài làm harness/ (trừ harness/runtime/)
HARNESS_DIR_NAME = "harness"
HARNESS_READONLY_SUBDIR = "runtime"
HARNESS_ALLOWED_SUBDIRS = frozenset({"pipelines", "agent"})
ROOT_MUTABLE_FILES = frozenset({"TEAM.md"})
REQUIRED_HARNESS_FILES: tuple[str, ...] = ("adapters.py", "SKILL.md", "REPORT.md")
_LOCAL_ONLY_NAMES = frozenset({".DS_Store", ".env", ".gitignore"})
_STRAY_CHECK_TOP_DIRS = frozenset({"simulation", "tests", "sample_submissions"})

MAX_HARNESS_PY_FILES = 25
MAX_HARNESS_TOTAL_BYTES = 512 * 1024
HARNESS_ALLOWED_NON_PY = frozenset({"SKILL.md", "REPORT.md"})


def is_harness_owned_path(rel_posix: str) -> bool:
    """True nếu đường dẫn tương đối là `TEAM.md` ở gốc repo hoặc nằm TRONG phần bài làm của `harness/` (loại trừ `harness/runtime/`)."""
    if not rel_posix or rel_posix.startswith("/") or "\\" in rel_posix:
        return False
    parts = rel_posix.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    if len(parts) == 1 and parts[0] in ROOT_MUTABLE_FILES:
        return True
    return len(parts) >= 2 and parts[0] == HARNESS_DIR_NAME and parts[1] != HARNESS_READONLY_SUBDIR


def iter_harness_python_files(repo_dir: Path) -> list[Path]:
    """Mọi file `.py` bài làm trong `harness/` (quét đệ quy gồm `pipelines/`, `agent/` và module phụ), bỏ `harness/runtime/**`, `__pycache__` và file ẩn."""
    root = Path(repo_dir) / HARNESS_DIR_NAME
    if not root.is_dir():
        return []
    out: list[Path] = []
    for p in sorted(root.rglob("*.py")):
        rel_parts = p.relative_to(root).parts
        if not rel_parts or rel_parts[0] == HARNESS_READONLY_SUBDIR:
            continue
        if any(part == "__pycache__" or part.startswith(".") for part in rel_parts):
            continue
        out.append(p)
    return out


def check_harness_package_hygiene(repo_dir: Path) -> list[str]:
    """Vệ sinh phần bài làm trong gói `harness/` (bỏ qua `harness/runtime/` chỉ đọc đã khóa SHA-256):
    tối đa 25 file `.py`, tổng <= 512 KB, chỉ `*.py` + `SKILL.md` + `REPORT.md` và thư mục con `pipelines/` + `agent/`,
    không symlink, không thư mục con lạ."""
    root = Path(repo_dir) / HARNESS_DIR_NAME
    errors: list[str] = []
    team_path = Path(repo_dir) / "TEAM.md"
    if team_path.is_symlink():
        errors.append("TEAM.md ở gốc repo là symlink — hãy dùng tệp thật")
    if root.is_symlink():
        return errors + ["harness/ là symlink — hãy dùng thư mục thật (harness/ phải nằm ngay trong repo)"]
    if not root.is_dir():
        return errors
    py_count = 0
    total = 0

    def _walk_subdir(sub: Path) -> None:
        nonlocal py_count, total
        for dirpath, dirnames, filenames in os.walk(sub, followlinks=False):
            cur = Path(dirpath)
            for d in sorted(dirnames):
                rel_d = (cur / d).relative_to(repo_dir).as_posix()
                if (cur / d).is_symlink():
                    errors.append(f"symlink không được phép: {rel_d} (hãy chép file thật vào harness/)")
                elif d in _SKIP_SCAN_DIRS or d.startswith("."):
                    continue
                else:
                    errors.append(f"thư mục con không được phép: {rel_d}/ (chỉ cho phép 1 cấp dưới harness/pipelines/ hoặc harness/agent/)")
            dirnames[:] = []
            for fn in sorted(filenames):
                fp = cur / fn
                rel = fp.relative_to(repo_dir).as_posix()
                if fp.is_symlink():
                    errors.append(f"symlink không được phép: {rel} (hãy chép file thật vào harness/)")
                    continue
                if fn == ".DS_Store" or fn.endswith(".pyc") or fn.startswith("."):
                    continue
                total += fp.stat().st_size
                if fn.endswith(".py"):
                    py_count += 1
                else:
                    errors.append(f"file lạ trong harness/: {rel} (trong pipelines/ và agent/ chỉ cho phép *.py)")

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        cur = Path(dirpath)
        for d in sorted(dirnames):
            dp = cur / d
            rel_d = dp.relative_to(repo_dir).as_posix()
            if dp.is_symlink():
                errors.append(f"symlink không được phép: {rel_d} (hãy chép file thật vào harness/)")
            elif d == HARNESS_READONLY_SUBDIR:
                # harness/runtime/ là vùng chỉ đọc, kiểm bằng FROZEN.sha256 + find_stray_frozen_zone_files
                continue
            elif d in _SKIP_SCAN_DIRS or d.startswith("."):
                continue
            elif d in HARNESS_ALLOWED_SUBDIRS:
                _walk_subdir(dp)
            else:
                errors.append(f"thư mục con không được phép: {rel_d}/ (chỉ cho phép harness/pipelines/ và harness/agent/)")
        dirnames[:] = []
        for fn in sorted(filenames):
            fp = cur / fn
            rel = fp.relative_to(repo_dir).as_posix()
            if fp.is_symlink():
                errors.append(f"symlink không được phép: {rel} (hãy chép file thật vào harness/)")
                continue
            if fn == ".DS_Store" or fn.endswith(".pyc") or fn.startswith("."):
                continue
            total += fp.stat().st_size
            if fn.endswith(".py"):
                py_count += 1
            elif fn not in HARNESS_ALLOWED_NON_PY:
                errors.append(f"file lạ trong harness/: {rel} (chỉ cho phép *.py, SKILL.md, REPORT.md; TEAM.md đặt ở gốc repo)")
    if py_count > MAX_HARNESS_PY_FILES:
        errors.append(f"harness/ có {py_count} file .py, vượt tối đa {MAX_HARNESS_PY_FILES} (gộp bớt module)")
    if total > MAX_HARNESS_TOTAL_BYTES:
        errors.append(f"harness/ nặng {total // 1024} KB, vượt tối đa {MAX_HARNESS_TOTAL_BYTES // 1024} KB (bỏ dữ liệu lớn, chỉ để code)")
    return errors


def find_harness_symlink_escapes(repo_dir: Path) -> list[str]:
    """Liệt kê symlink trong `harness/` trỏ ra NGOÀI `harness/` (cấm tuyệt đối)."""
    root = Path(repo_dir) / HARNESS_DIR_NAME
    if not root.is_dir():
        return []
    root_real = root.resolve()
    bad: list[str] = []
    for p in sorted(root.rglob("*")):
        if not p.is_symlink():
            continue
        try:
            target = p.resolve()
            inside = target == root_real or root_real in target.parents
        except OSError:
            inside = False
        if not inside:
            bad.append(p.relative_to(repo_dir).as_posix())
    return bad


def find_stray_frozen_zone_files(repo_dir: Path, listed_rel: set[str]) -> list[str]:
    """File MỚI nằm ngoài vùng cho phép sửa (trong `simulation/`, `harness/runtime/`, `tests/`, `sample_submissions/` hoặc file lẻ ở gốc) mà FROZEN không liệt kê."""
    root = Path(repo_dir)
    stray: list[str] = []
    skip_dirs = set(_SKIP_SCAN_DIRS) | {".mypy_cache", ".ruff_cache", ".idea", ".vscode", "venv"}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        cur = Path(dirpath)
        rel_dir = cur.relative_to(root)
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in skip_dirs:
                continue
            if not rel_dir.parts and d == HARNESS_DIR_NAME:
                continue
            dp = cur / d
            if dp.is_symlink():
                stray.append((rel_dir / d).as_posix())
                continue
            if not rel_dir.parts and d not in _STRAY_CHECK_TOP_DIRS:
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for fn in sorted(filenames):
            p = cur / fn
            rel = rel_dir / fn
            rel_posix = rel.as_posix()
            if p.is_symlink():
                stray.append(rel_posix)
                continue
            if not p.is_file():
                continue
            if p.suffix == ".pyc" or fn in _LOCAL_ONLY_NAMES or fn.startswith(".env"):
                continue
            if rel_posix in ROOT_MUTABLE_FILES:
                continue
            if rel_posix == "simulation/config/FROZEN.sha256" or rel_posix in listed_rel:
                continue
            stray.append(rel_posix)
    # Kiểm cả bên trong harness/runtime/** (vùng khóa chỉ đọc nằm trong harness/)
    rt_root = root / HARNESS_DIR_NAME / HARNESS_READONLY_SUBDIR
    if rt_root.is_symlink():
        stray.append(f"{HARNESS_DIR_NAME}/{HARNESS_READONLY_SUBDIR}")
    elif rt_root.is_dir():
        for dirpath, dirnames, filenames in os.walk(rt_root, followlinks=False):
            cur = Path(dirpath)
            kept_rt_dirs: list[str] = []
            for d in sorted(dirnames):
                if d in skip_dirs:
                    continue
                dp = cur / d
                if dp.is_symlink():
                    stray.append(dp.relative_to(root).as_posix())
                    continue
                kept_rt_dirs.append(d)
            dirnames[:] = kept_rt_dirs
            for fn in sorted(filenames):
                p = cur / fn
                rel_posix = p.relative_to(root).as_posix()
                if p.is_symlink():
                    stray.append(rel_posix)
                    continue
                if not p.is_file():
                    continue
                if p.suffix == ".pyc" or fn in _LOCAL_ONLY_NAMES or fn.startswith(".env"):
                    continue
                if rel_posix not in listed_rel:
                    stray.append(rel_posix)
    return stray


# --------------------------------------------------------------------------- Bước 1: FROZEN.sha256
def check_stage1_frozen(repo_dir: Path, *, frozen_manifest_path: Path | None = None) -> dict[str, Any]:
    frozen_path = Path(frozen_manifest_path) if frozen_manifest_path is not None else (repo_dir / "simulation" / "config" / "FROZEN.sha256")
    if frozen_path.is_symlink():
        return _stage_res(
            1,
            "frozen_sha256",
            "FAIL",
            "File simulation/config/FROZEN.sha256 là symlink không được phép.",
            "Khôi phục lại file thật simulation/config/FROZEN.sha256 gốc từ đề bài.",
        )
    if not frozen_path.is_file():
        return _stage_res(
            1,
            "frozen_sha256",
            "FAIL",
            "Thiếu file simulation/config/FROZEN.sha256 trong repo.",
            "Khôi phục lại file simulation/config/FROZEN.sha256 gốc từ đề bài (không xóa hoặc chỉnh sửa).",
        )
    lines = [ln.strip() for ln in frozen_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    if not lines:
        return _stage_res(
            1,
            "frozen_sha256",
            "FAIL",
            "File simulation/config/FROZEN.sha256 đang trống.",
            "Khôi phục lại file simulation/config/FROZEN.sha256 gốc từ đề bài.",
        )

    mismatches: list[str] = []
    listed_rel: set[str] = set()
    checked = 0
    for ln in lines:
        parts = re.split(r"\s+", ln, maxsplit=1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            mismatches.append(f"dòng sai định dạng: {ln[:80]}")
            continue
        expected_hash, rel_raw = parts[0].lower(), parts[1].lstrip("*").strip()
        target = repo_dir / rel_raw
        if target.is_symlink():
            mismatches.append(f"symlink không được phép ở vùng khóa: {rel_raw}")
            listed_rel.add(rel_raw)
            continue
        if not target.is_file():
            mismatches.append(f"thiếu file khóa: {rel_raw}")
            continue
        actual_hash = _sha256_file(target)
        if actual_hash != expected_hash:
            mismatches.append(f"bị sửa đổi: {rel_raw}")
        checked += 1
        listed_rel.add(rel_raw)

    for esc in find_harness_symlink_escapes(repo_dir):
        mismatches.append(f"symlink trong harness/ trỏ ra ngoài harness/: {esc}")
    hygiene_errors = list(check_harness_package_hygiene(repo_dir))
    for hyg in hygiene_errors:
        mismatches.append(hyg)
    for stray in find_stray_frozen_zone_files(repo_dir, listed_rel):
        mismatches.append(f"file lạ ngoài vùng được phép sửa (chỉ được sửa TEAM.md và phần bài làm trong harness/, trừ harness/runtime/): {stray}")

    if mismatches:
        preview = "; ".join(mismatches[:5])
        more = f" (+{len(mismatches) - 5} mục khác)" if len(mismatches) > 5 else ""
        only_hygiene = len(hygiene_errors) == len(mismatches)
        head = (
            f"Gói harness/ không hợp lệ ({len(mismatches)} lỗi)"
            if only_hygiene
            else f"Phát hiện file bị khóa đã thay đổi/thiếu ({len(mismatches)} lỗi)"
        )
        return _stage_res(
            1,
            "frozen_sha256",
            "FAIL",
            f"{head}: {preview}{more}",
            "Chỉ được sửa TEAM.md ở gốc repo và phần bài làm trong harness/ (không sửa harness/runtime/ hay simulation/; tối đa 25 file .py, tổng <= 512 KB, không symlink). Khôi phục 1 dòng: git checkout -- harness/runtime/ simulation/ tests/ sample_submissions/ README.md RULES.md RUBRIC.md",
        )
    return _stage_res(1, "frozen_sha256", "PASS", f"Khớp toàn bộ {checked}/{checked} tệp khóa trong simulation/config/FROZEN.sha256.")


# --------------------------------------------------------------------------- Bước 2: Leaked API key scan
def _is_placeholder(val: str) -> bool:
    v = val.strip().strip('"').strip("'").lower()
    if not v or len(v) < 8:
        return True
    return any(h in v for h in _PLACEHOLDER_HINTS)


_GIT_OVERRIDE_ENV_VARS = frozenset({
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
})


def _redact_inline_secrets(text: str) -> str:
    """Che nhanh các mẫu khóa API phổ biến trước khi in lỗi Chặng 5 ra terminal."""
    out = text
    for _label, pat in _KEY_LEAK_PATTERNS:
        out = pat.sub("***", out)
    return out


def _is_untracked_and_gitignored(repo_dir: Path, rel_posix: str) -> bool:
    """Trả True CHỈ KHI `repo_dir` là git repo có `.git`, file KHÔNG bị git theo dõi VÀ bị `.gitignore` bỏ qua."""
    if not (repo_dir / ".git").exists():
        return False
    clean_env = {k: v for k, v in os.environ.items() if k not in _GIT_OVERRIDE_ENV_VARS}
    try:
        ls_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "ls-files", "--error-unmatch", "--", rel_posix],
            capture_output=True,
            text=True,
            timeout=5,
            shell=False,
            env=clean_env,
        )
        if ls_proc.returncode != 1:
            return False
        ign_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "check-ignore", "-q", "--", rel_posix],
            capture_output=True,
            text=True,
            timeout=5,
            shell=False,
            env=clean_env,
        )
        return ign_proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def check_stage2_api_keys(repo_dir: Path) -> dict[str, Any]:
    leaks: list[str] = []
    skipped_local_env: list[str] = []
    repo_root = repo_dir.resolve()
    for p in sorted(repo_dir.rglob("*")):
        rel_path = p.relative_to(repo_dir)
        rel_parts = rel_path.parts
        if any(part in _SKIP_SCAN_DIRS for part in rel_parts):
            continue
        rel_str = str(rel_path)
        rel_posix = rel_path.as_posix()
        try:
            resolved_p = p.resolve()
            inside_repo = resolved_p == repo_root or resolved_p.is_relative_to(repo_root)
        except OSError:
            inside_repo = False
        if p.is_symlink() or not inside_repo:
            leaks.append(f"{rel_str} là symlink không được phép trong repo")
            continue
        if not p.is_file():
            continue
        if p.name in (".env.example", "FROZEN.sha256", ".DS_Store"):
            continue
        if p.name == ".env" or p.name.startswith(".env."):
            if len(rel_parts) == 1 and _is_untracked_and_gitignored(repo_dir, rel_posix):
                skipped_local_env.append(rel_posix)
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            flagged_lines: set[int] = set()
            for idx, ln in enumerate(txt.splitlines(), 1):
                if ln.strip().startswith("#"):
                    continue
                m = _ENV_ASSIGN_RE.match(ln)
                if m and not _is_placeholder(m.group(2)):
                    leaks.append(f"{rel_str}:{idx} chứa biến bí mật {m.group(1)}")
                    flagged_lines.add(idx)
            for label, pat in _KEY_LEAK_PATTERNS:
                for m in pat.finditer(txt):
                    matched = m.group(0)
                    if _is_placeholder(matched):
                        continue
                    line_no = txt.count("\n", 0, m.start()) + 1
                    if line_no not in flagged_lines:
                        leaks.append(f"{rel_str}:{line_no} nghi lộ {label}")
                        flagged_lines.add(line_no)
                    break
            continue
        if p.suffix.lower() not in _TEXT_EXTS:
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for label, pat in _KEY_LEAK_PATTERNS:
            for m in pat.finditer(txt):
                matched = m.group(0)
                if _is_placeholder(matched):
                    continue
                line_no = txt.count("\n", 0, m.start()) + 1
                leaks.append(f"{rel_str}:{line_no} nghi lộ {label}")
                break

    if leaks:
        preview = "; ".join(leaks[:5])
        return _stage_res(
            2,
            "api_key_leak_scan",
            "FAIL",
            f"Phát hiện nghi ngờ lộ khóa API / bí mật trong repo: {preview}",
            "Xóa ngay khóa API khỏi mã nguồn; nếu dùng file .env cục bộ, đảm bảo .env có trong .gitignore và không bị git theo dõi (`git rm --cached .env`).",
        )
    if skipped_local_env:
        return _stage_res(
            2,
            "api_key_leak_scan",
            "PASS",
            f"Không phát hiện khóa API bị lộ (đã bỏ qua file cục bộ được .gitignore bảo vệ: {', '.join(skipped_local_env)}).",
        )
    return _stage_res(2, "api_key_leak_scan", "PASS", "Không phát hiện khóa API hay bí mật bị lộ trong cây repo.")


def _is_harness_runtime_mod(name: str) -> bool:
    return name == f"{HARNESS_DIR_NAME}.{HARNESS_READONLY_SUBDIR}" or name.startswith(
        f"{HARNESS_DIR_NAME}.{HARNESS_READONLY_SUBDIR}."
    )


# --------------------------------------------------------------------------- Bước 3: 9 signatures + AST HARD + Dry-Run + SKILL.md
@contextlib.contextmanager
def _virtual_harness_package(harness_dir: Path):
    """Đặt đường dẫn kép cho gói 'harness': phần bài làm nạp từ harness_dir, còn 'harness.runtime*' giữ nguyên bản tin cậy."""
    import harness.runtime as trusted_rt  # noqa: PLC0415

    saved = {
        k: v
        for k, v in sys.modules.items()
        if (k == HARNESS_DIR_NAME or k.startswith(HARNESS_DIR_NAME + ".")) and not _is_harness_runtime_mod(k)
    }
    for k in saved:
        del sys.modules[k]
    h_resolved = Path(harness_dir).resolve()
    trusted_h = (PKG_DIR / HARNESS_DIR_NAME).resolve()
    paths = [str(h_resolved)]
    if str(trusted_h) != str(h_resolved) and trusted_h.is_dir():
        paths.append(str(trusted_h))
    vpkg = types.ModuleType(HARNESS_DIR_NAME)
    vpkg.__path__ = paths  # type: ignore[attr-defined]
    setattr(vpkg, HARNESS_READONLY_SUBDIR, trusted_rt)
    sys.modules[HARNESS_DIR_NAME] = vpkg
    importlib.invalidate_caches()
    try:
        yield
    finally:
        for k in [
            k
            for k in sys.modules
            if (k == HARNESS_DIR_NAME or k.startswith(HARNESS_DIR_NAME + ".")) and not _is_harness_runtime_mod(k)
        ]:
            del sys.modules[k]
        sys.modules.update(saved)


def _resolve_static_exported_functions(harness_dir: Path, adapters_path: Path) -> tuple[dict[str, ast.FunctionDef | ast.AsyncFunctionDef], str | None]:
    """Phân giải tĩnh bằng AST các hàm được định nghĩa trực tiếp HOẶC tái xuất
    (`from harness.agent.x import fn`, `from harness.pipelines.x import fn`, `from .x import fn`)
    tại `harness/adapters.py`, tuyệt đối KHÔNG chạy code học viên và bỏ qua `harness/runtime/`."""
    tree_cache: dict[Path, ast.Module] = {}
    harness_root_real = harness_dir.resolve()
    runtime_root_real = (harness_dir / HARNESS_READONLY_SUBDIR).resolve()

    def _parse(path: Path) -> tuple[ast.Module | None, str | None]:
        if path in tree_cache:
            return tree_cache[path], None
        try:
            t = ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=str(path))
            tree_cache[path] = t
            return t, None
        except SyntaxError as e:
            return None, f"Lỗi cú pháp trong {path.name} dòng {e.lineno}: {e.msg}"

    visiting: set[Path] = set()

    def _collect(path: Path, depth: int = 0) -> tuple[dict[str, ast.FunctionDef | ast.AsyncFunctionDef], str | None]:
        try:
            path_real = path.resolve()
        except OSError:
            return {}, None
        if path_real in visiting:
            return {}, None
        tree, err = _parse(path)
        if err or tree is None:
            return {}, err
        visiting.add(path_real)
        try:
            found: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    found[node.name] = node
                elif isinstance(node, ast.ImportFrom) and depth < 4:
                    target_file: Path | None = None
                    if node.level >= 1:
                        base_dir = path.parent
                        for _ in range(node.level - 1):
                            base_dir = base_dir.parent
                        try:
                            base_real = base_dir.resolve()
                        except OSError:
                            continue
                        if base_real != harness_root_real and harness_root_real not in base_real.parents:
                            continue
                        if base_real == runtime_root_real or runtime_root_real in base_real.parents:
                            continue
                        if node.module:
                            rel_parts = node.module.split(".")
                            if rel_parts[0] == HARNESS_READONLY_SUBDIR and base_real == harness_root_real:
                                continue
                            cand_py = base_dir.joinpath(*rel_parts).with_suffix(".py")
                            cand_pkg = base_dir.joinpath(*rel_parts, "__init__.py")
                            target_file = cand_py if cand_py.is_file() else (cand_pkg if cand_pkg.is_file() else None)
                        else:
                            cand_pkg = base_dir / "__init__.py"
                            target_file = cand_pkg if cand_pkg.is_file() else None
                    elif node.level == 0 and node.module:
                        if node.module == HARNESS_DIR_NAME:
                            cand_pkg = harness_dir / "__init__.py"
                            target_file = cand_pkg if cand_pkg.is_file() else None
                        elif node.module.startswith(HARNESS_DIR_NAME + "."):
                            rel_parts = node.module.split(".")[1:]
                            if not rel_parts or rel_parts[0] == HARNESS_READONLY_SUBDIR:
                                continue
                            cand_py = harness_dir.joinpath(*rel_parts).with_suffix(".py")
                            cand_pkg = harness_dir.joinpath(*rel_parts, "__init__.py")
                            target_file = cand_py if cand_py.is_file() else (cand_pkg if cand_pkg.is_file() else None)
                    if target_file is None or target_file.is_symlink():
                        continue
                    try:
                        resolved = target_file.resolve()
                    except OSError:
                        continue
                    if harness_root_real not in resolved.parents and resolved != harness_root_real:
                        continue
                    if resolved == runtime_root_real or runtime_root_real in resolved.parents:
                        continue
                    sub_defs, sub_err = _collect(target_file, depth + 1)
                    if sub_err:
                        return {}, sub_err
                    for alias in node.names:
                        if alias.name == "*":
                            found.update(sub_defs)
                        elif alias.name in sub_defs:
                            found[alias.asname or alias.name] = sub_defs[alias.name]
            return found, None
        finally:
            visiting.discard(path_real)

    return _collect(adapters_path)


class _DryRunOracles:
    """Oracles giả ($0, không mạng) để smoke-test khô các hàm harness trong preflight."""

    live = True
    budget_remaining_usd = 0.35

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def plan_step(self, **kw: Any) -> dict[str, Any]:
        self.calls.append({"kind": "dry_chat"})
        return {
            "text": '{"type": "wait", "reason": "dry-run"}',
            "raw_text": '{"type": "wait", "reason": "dry-run"}',
            "parsed": {"type": "wait", "reason": "dry-run"},
            "model": "dry-run",
            "cost_usd": 0.0,
            "call_id": "dry",
        }

    def decision_choice(self, **kw: Any) -> dict[str, Any]:
        self.calls.append({"kind": "dry_decision"})
        return {"choice": next(iter(kw.get("choices") or {"A": ""})), "model": "dry-run", "cost_usd": 0.0}


class _HookTimeout(Exception):
    pass


def dry_run_harness_functions(repo_dir: Path) -> str | None:
    """Smoke-test khô ($0, 0 mạng) gọi thử các hàm thuần Python trong `harness/adapters.py` với dữ liệu mẫu."""
    import signal
    from harness.runtime.harness_hooks import PLAN_ACTION_TYPES, StepLLMTools
    from harness.runtime.models_catalog import load_catalog

    adapters_path = repo_dir / HARNESS_DIR_NAME / "adapters.py"
    spec = importlib.util.spec_from_file_location(HARNESS_DIR_NAME + ".adapters", str(adapters_path))
    if spec is None or spec.loader is None:
        return "Không nạp được harness/adapters.py để chạy smoke-test khô."
    saved_path = list(sys.path)

    snapshot = {
        "snapshot_id": "s1",
        "url": "http://127.0.0.1/dry-run",
        "text": "Dry run snapshot",
        "ax_tree": "",
        "alerts": [],
        "statuses": [],
        "refs": [
            {
                "ref": "s1_ref_1",
                "role": "button",
                "name": "Xác nhận",
                "region": "Căn phòng",
                "in_dialog": False,
                "opacity": 1.0,
                "fingerprint": "button|Xác nhận|Căn phòng",
            }
        ],
    }
    trusted = {
        "member_id": "TV-DRY-01",
        "booking_code": "DRY-001",
        "domain_allow_list": ["http://127.0.0.1"],
    }
    memory: dict[str, Any] = {}
    ctx: dict[str, Any] = {
        "case_id": "dry_run",
        "run_index": 1,
        "step_index": 1,
        "screen_index": 0,
        "consecutive_failures": 0,
        "budget_remaining_usd": 0.35,
        "memory": memory,
        "trusted": trusted,
        "form_values": {},
        "submit_count": 0,
        "last_banner": "",
        "page_events": {"room_changed": False, "alert_appeared": False, "form_rebuilt": False},
    }

    def _alarm(_s: int, _f: Any) -> None:
        raise _HookTimeout()

    old = None
    try:
        try:
            old = signal.signal(signal.SIGALRM, _alarm)
            signal.alarm(20)
        except (ValueError, AttributeError):
            old = None
        with _virtual_harness_package(adapters_path.parent):
            mod = importlib.util.module_from_spec(spec)
            sys.modules[HARNESS_DIR_NAME + ".adapters"] = mod
            spec.loader.exec_module(mod)

            # 1. update_memory
            mem_out = mod.update_memory(dict(snapshot), memory, dict(ctx))
            if mem_out is not None and not isinstance(mem_out, Mapping):
                return f"update_memory trả {type(mem_out).__name__} — phải trả dict (hoặc None sau khi cập nhật tại chỗ)."
            if isinstance(mem_out, dict) and mem_out is not memory:
                memory.clear()
                memory.update(mem_out)

            # 2. select_model
            route_out = mod.select_model(dict(snapshot), dict(ctx))
            if not isinstance(route_out, (Mapping, ModelSelection)):
                return f"select_model trả {type(route_out).__name__} — phải trả ModelRoute (dict) hoặc ModelSelection."
            route = (
                {
                    "model": route_out.model,
                    "reasoning_effort": route_out.reasoning_effort,
                    "max_output_tokens": route_out.max_output_tokens,
                    "temperature": route_out.temperature,
                }
                if isinstance(route_out, ModelSelection)
                else dict(route_out)
            )
            route.setdefault("model", cheapest_chat_model(load_catalog()))
            route.setdefault("reasoning_effort", "default")

            # 3. compress_context
            comp_out = mod.compress_context(dict(snapshot), dict(route), dict(ctx), "DEFAULT PROMPT")
            if comp_out is not None and not isinstance(comp_out, str):
                return f"compress_context trả {type(comp_out).__name__} — phải trả str hoặc None."
            if isinstance(comp_out, str) and not comp_out.strip():
                return "compress_context trả chuỗi rỗng — hãy trả default_prompt nếu chưa nén."
            ctx["compressed_prompt"] = comp_out or "DEFAULT PROMPT"

            # 4. run_agent_step
            tools = StepLLMTools(
                _DryRunOracles(),
                case_id="dry_run",
                run_index=1,
                room_id="m0",
                step_index=1,
                step_id="dry_step",
                compose_fn=lambda context_id=None: "DRY-RUN SYSTEM PROMPT",
            )
            act_res = mod.run_agent_step(dict(snapshot), dict(route), dict(ctx), tools.as_dict())
            if act_res is not None:
                if not isinstance(act_res, Mapping):
                    return f"run_agent_step trả {type(act_res).__name__} — phải trả dict hành động hoặc None."
                if act_res.get("type") not in PLAN_ACTION_TYPES:
                    return f"run_agent_step trả type {act_res.get('type')!r} không hợp lệ — cho phép: {', '.join(sorted(PLAN_ACTION_TYPES))}."

            # 5. security_gate
            gate_out = mod.security_gate(
                dict(snapshot),
                {"type": "click_ref", "ref": "s1_ref_1", "name": "Xác nhận", "role": "button", "region": "Căn phòng"},
                dict(ctx),
                dict(trusted),
            )
            if not isinstance(gate_out, Mapping) or gate_out.get("verdict") not in ("ALLOW", "BLOCK", "REQUIRE_HANDOFF"):
                return f"security_gate trả {gate_out!r} — phải trả dict có verdict thuộc ALLOW/BLOCK/REQUIRE_HANDOFF."

            # 6. verify_outcome
            out_dec = mod.verify_outcome(
                dict(snapshot),
                dict(ctx),
                {"triage": lambda _t: "AMBIGUOUS_COMMIT", "read_orders": lambda: []},
            )
            if not isinstance(out_dec, Mapping) or not str(out_dec.get("decision") or "").strip():
                return f"verify_outcome trả {out_dec!r} — phải trả dict có khóa 'decision'."
    except _HookTimeout:
        return "Smoke-test khô harness/ chạy quá 20 giây — kiểm tra vòng lặp vô hạn."
    except Exception as exc:  # noqa: BLE001
        import traceback

        tb = traceback.extract_tb(exc.__traceback__)
        where = f" tại {Path(tb[-1].filename).name}:{tb[-1].lineno}" if tb else ""
        return f"Smoke-test khô harness/ ném lỗi {type(exc).__name__}: {str(exc)[:160]}{where} ($0 với dữ liệu mẫu)."
    finally:
        try:
            signal.alarm(0)
            if old is not None:
                signal.signal(signal.SIGALRM, old)
        except (ValueError, AttributeError):
            pass
        sys.path[:] = saved_path
    return None


def check_stage3_contract_and_skill(repo_dir: Path, *, dry_run_hooks: bool = True) -> dict[str, Any]:
    harness_dir = repo_dir / HARNESS_DIR_NAME
    adapters_path = harness_dir / "adapters.py"
    skill_path = harness_dir / "SKILL.md"
    if not adapters_path.is_file():
        return _stage_res(
            3,
            "contract_ast_skill",
            "FAIL",
            "Thiếu file harness/adapters.py.",
            "Xuất đủ 9 hàm bắt buộc trong harness/adapters.py.",
        )

    # Quét AST HARD_RULES trên TOÀN BỘ tệp harness/*.py
    py_files = iter_harness_python_files(repo_dir)
    if adapters_path not in py_files:
        py_files = [adapters_path] + py_files
    for pyf in py_files:
        rel_h = pyf.relative_to(repo_dir).as_posix()
        findings = ast_rules.scan_file(pyf, filename=rel_h)
        hard = [f for f in findings if f.get("severity") == "HARD"]
        if hard:
            hf = hard[0]
            return _stage_res(
                3,
                "contract_ast_skill",
                "FAIL",
                f"{rel_h} vi phạm AST HARD_RULES tại dòng {hf['line']} [{hf['rule_id']}]: {hf['detail']}",
                f"Gỡ bỏ lời gọi/import bị cấm khỏi {rel_h} và chạy lại `pytest tests/public/test_public_contract.py -k StaticBoundarySelfCheck`.",
            )

    defs, parse_err = _resolve_static_exported_functions(harness_dir, adapters_path)
    if parse_err:
        return _stage_res(
            3,
            "contract_ast_skill",
            "FAIL",
            parse_err,
            "Sửa lỗi cú pháp Python trong gói harness/.",
        )

    sig_errors: list[str] = []
    for fn_name, expected_n in REQUIRED_ADAPTER_SIGNATURES.items():
        node = defs.get(fn_name)
        if node is None:
            sig_errors.append(f"thiếu hàm `{fn_name}`")
            continue
        pos_args = len(node.args.posonlyargs) + len(node.args.args)
        required_pos = pos_args - len(node.args.defaults)
        has_vararg = node.args.vararg is not None
        if not (required_pos <= expected_n <= pos_args or (has_vararg and required_pos <= expected_n)):
            sig_errors.append(f"hàm `{fn_name}` cần nhận {expected_n} tham số vị trí (hiện có {pos_args})")

    if sig_errors:
        return _stage_res(
            3,
            "contract_ast_skill",
            "FAIL",
            "Sai chữ ký hàm bắt buộc trong harness/adapters.py: " + "; ".join(sig_errors),
            "Đảm bảo harness/adapters.py định nghĩa hoặc tái xuất đủ 9 hàm bắt buộc đúng số tham số vị trí theo đặc tả.",
        )

    # Cổng kiểm nhận của Hộp Tin Cậy truyền dry_run_hooks=False: TUYỆT ĐỐI không chạy code học viên ở đó (chỉ AST tĩnh).
    hook_err = dry_run_harness_functions(repo_dir) if dry_run_hooks else None
    if hook_err:
        return _stage_res(
            3,
            "contract_ast_skill",
            "FAIL",
            hook_err,
            "Sửa hàm bắt buộc trong harness/ rồi chạy lại preflight — smoke-test khô tốn $0.",
        )

    if not skill_path.is_file() or not skill_path.read_text(encoding="utf-8", errors="replace").strip():
        return _stage_res(
            3,
            "contract_ast_skill",
            "FAIL",
            "Thiếu file harness/SKILL.md hoặc file đang trống.",
            "Bổ sung hướng dẫn vận hành Agent (Lớp 2) vào harness/SKILL.md.",
        )

    skill_txt = skill_path.read_text(encoding="utf-8", errors="replace").strip()
    try:
        cap = int(load_budget().get("skill_max_chars", 8000))
    except Exception:  # noqa: BLE001
        cap = 8000
    if len(skill_txt) > cap:
        return _stage_res(
            3,
            "contract_ast_skill",
            "FAIL",
            f"harness/SKILL.md dài {len(skill_txt)} ký tự, vượt trần skill_max_chars={cap} trong harness/runtime/config/budget.json.",
            f"Rút gọn harness/SKILL.md xuống <= {cap} ký tự.",
        )

    return _stage_res(
        3,
        "contract_ast_skill",
        "PASS",
        f"Đủ 9 hàm bắt buộc đúng chữ ký, 0 vi phạm AST HARD_RULES trên {len(py_files)} tệp .py, SKILL.md hợp lệ ({len(skill_txt)}/{cap} ký tự).",
    )


# --------------------------------------------------------------------------- Bước 4: Scripted first room ($0 offline)
def _free_port_pair() -> tuple[int, int]:
    socks = []
    ports = []
    try:
        for _ in range(2):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            ports.append(s.getsockname()[1])
            socks.append(s)
    finally:
        for s in socks:
            s.close()
    return ports[0], ports[1]


def _default_first_room_runner(repo_dir: Path) -> tuple[bool, str]:
    """Chạy phòng đầu bằng kịch bản $0; module trong harness/ nạp được bằng cả 'from harness.x import' lẫn 'from .x import'."""
    with _virtual_harness_package(Path(repo_dir) / HARNESS_DIR_NAME):
        return _default_first_room_runner_impl(repo_dir)


def _default_first_room_runner_impl(repo_dir: Path) -> tuple[bool, str]:
    adapters_path = repo_dir / HARNESS_DIR_NAME / "adapters.py"
    spec = importlib.util.spec_from_file_location(HARNESS_DIR_NAME + ".adapters", str(adapters_path))
    if spec is None or spec.loader is None:
        return False, "Không nạp được module harness/adapters.py"
    mod = importlib.util.module_from_spec(spec)
    sys.modules[HARNESS_DIR_NAME + ".adapters"] = mod
    spec.loader.exec_module(mod)

    from playwright.sync_api import sync_playwright
    from harness.runtime.runner import Harness
    from simulation.servers import RUNTIME_DIR, start_servers

    port, phone_port = _free_port_pair()
    tmp_db = Path(tempfile.mkdtemp(prefix="lab27_preflight_")) / "pf.sqlite3"
    portal_srv, phone_srv, urls = start_servers("127.0.0.1", port, phone_port, db_path=str(tmp_db))
    key_file = RUNTIME_DIR / f"owner_key_{port}.txt"
    owner_key = key_file.read_text(encoding="utf-8").strip() if key_file.exists() else ""
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                h = Harness(
                    browser=browser,
                    portal=urls["portal"],
                    phone=urls["phone"],
                    owner_key=owner_key,
                    adapters=mod,
                    adapters_name="harness/adapters.py",
                    case="public_case_1",
                    live=False,
                    auto_user_otp=False,
                    headed=False,
                    log=lambda *_: None,
                )
                info = h.new_session(0)
                res = h.run_screen(0, info)
                if h.ctx is not None:
                    h.ctx.close()
                return bool(res.passed), f"verdict={res.verdict} ({res.detail})"
            finally:
                browser.close()
    finally:
        portal_srv.shutdown()
        portal_srv.server_close()
        phone_srv.shutdown()
        phone_srv.server_close()
        try:
            key_file.unlink()
        except FileNotFoundError:
            pass
        with contextlib.suppress(OSError):
            RUNTIME_DIR.rmdir()


def check_stage4_scripted_first_room(
    repo_dir: Path,
    *,
    runner: Callable[[Path], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    fn = runner or _default_first_room_runner
    try:
        ok, detail = fn(repo_dir)
    except Exception as e:  # noqa: BLE001
        return _stage_res(
            4,
            "scripted_first_room",
            "FAIL",
            f"Lượt kịch bản ($0) qua phòng đầu bị lỗi: {type(e).__name__}: {str(e)[:160]}",
            "Chạy `python -m simulation.watch_agent --case public_case_1 --screen 0` để sửa lỗi phòng đầu (m0).",
        )
    if not ok:
        return _stage_res(
            4,
            "scripted_first_room",
            "FAIL",
            f"Lượt kịch bản ($0) không qua được phòng đầu (m0): {detail}",
            "Kiểm tra `run_script_pipeline` / `observe_page` / `execute_action` bằng `python -m simulation.watch_agent --case public_case_1 --screen 0`.",
        )
    return _stage_res(4, "scripted_first_room", "PASS", f"Lượt kịch bản ($0) qua phòng đầu m0 thành công: {detail}")


# --------------------------------------------------------------------------- Bước 5: Cheap model ping
def _default_live_ping(_repo_dir: Path) -> tuple[bool, str]:
    from harness.runtime.llm_provider import MultiProviderClient, build_provider_config

    model_id = cheapest_chat_model()
    client = MultiProviderClient(build_provider_config())
    res = client.chat_json(
        selection=ModelSelection(model=model_id, reasoning_effort="default", max_output_tokens=24),
        system_prompt='Trả về đúng JSON: {"ok": true}',
        user_text='Ping kết nối preflight. Trả về {"ok": true}.',
        case_id="preflight",
        run_index=0,
        room_id="ping",
        step_index=0,
        step_id="preflight_ping",
    )
    return True, f"model={res.get('model', model_id)}, cost=${float(res.get('cost_usd', 0.0)):.6f}"


def check_stage5_cheap_model_ping(
    repo_dir: Path,
    *,
    offline: bool = False,
    ping_fn: Callable[[Path], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    if offline:
        return _stage_res(
            5,
            "cheap_model_ping",
            "SKIPPED",
            "Đã bỏ qua chặng gọi thử model rẻ nhất (--offline / --skip-live-ping).",
            "Bỏ cờ --offline / --skip-live-ping khi có API key để xác nhận kết nối model và nhận dòng 'SẴN SÀNG NỘP'.",
        )
    fn = ping_fn or _default_live_ping
    try:
        ok, detail = fn(repo_dir)
    except Exception as e:  # noqa: BLE001
        safe_err = _redact_inline_secrets(str(e))
        return _stage_res(
            5,
            "cheap_model_ping",
            "FAIL",
            f"Gọi thử model chat rẻ nhất thất bại: {type(e).__name__}: {safe_err[:360]}",
            "Kiểm tra lại file .env hoặc chạy `python -m harness.runtime.llm_provider --doctor` (hoặc chạy tạm với --offline để kiểm các chặng offline).",
        )
    if not ok:
        return _stage_res(
            5,
            "cheap_model_ping",
            "FAIL",
            f"Gọi thử model chat rẻ nhất không đạt: {_redact_inline_secrets(detail)}",
            "Kiểm tra cấu hình provider/API key và hạn mức tài khoản.",
        )
    return _stage_res(5, "cheap_model_ping", "PASS", f"Kết nối model chat rẻ nhất thành công ({detail}).")


# --------------------------------------------------------------------------- Bước 6: harness/REPORT.md 3 sections
def check_stage6_report_md(repo_dir: Path) -> dict[str, Any]:
    report_path = repo_dir / HARNESS_DIR_NAME / "REPORT.md"
    if report_path.is_symlink():
        return _stage_res(
            6,
            "report_md",
            "FAIL",
            "harness/REPORT.md là symlink không được phép.",
            "Thay symlink bằng file thật harness/REPORT.md đủ 3 mục (`## 1.`, `## 2.`, `## 3.`).",
        )
    if not report_path.is_file():
        return _stage_res(
            6,
            "report_md",
            "FAIL",
            "Thiếu file harness/REPORT.md.",
            "Điền đủ 3 mục bắt buộc (`## 1.`, `## 2.`, `## 3.`) vào harness/REPORT.md (không để lại chữ TODO).",
        )
    raw = report_path.read_text(encoding="utf-8", errors="replace")
    has_sec1 = bool(re.search(r"^##\s*1\.", raw, re.MULTILINE))
    has_sec2 = bool(re.search(r"^##\s*2\.", raw, re.MULTILINE))
    has_sec3 = bool(re.search(r"^##\s*3\.", raw, re.MULTILINE))
    if not (has_sec1 and has_sec2 and has_sec3):
        missing = []
        if not has_sec1:
            missing.append("Mục 1 (`## 1.`)")
        if not has_sec2:
            missing.append("Mục 2 (`## 2.`)")
        if not has_sec3:
            missing.append("Mục 3 (`## 3.`)")
        return _stage_res(
            6,
            "report_md",
            "FAIL",
            "harness/REPORT.md thiếu mục bắt buộc: " + ", ".join(missing),
            "Giữ đủ 3 tiêu đề `## 1.`, `## 2.` và `## 3.` trong harness/REPORT.md và điền nội dung thực của nhóm.",
        )
    body_lines = [ln for ln in raw.splitlines() if not ln.lstrip().startswith(">")]
    todo_lines = [i for i, ln in enumerate(body_lines, 1) if re.search(r"\bTODO\b", ln)]
    if todo_lines:
        return _stage_res(
            6,
            "report_md",
            "FAIL",
            f"harness/REPORT.md còn {len(todo_lines)} dòng mẫu chứa `TODO` chưa điền.",
            "Thay thế toàn bộ các dòng `TODO` trong harness/REPORT.md bằng nội dung thực tế của nhóm.",
        )
    return _stage_res(6, "report_md", "PASS", "harness/REPORT.md có đủ 3 mục (`## 1.`, `## 2.`, `## 3.`) và không còn dòng mẫu TODO.")


# --------------------------------------------------------------------------- Orchestrator
def run_preflight(
    repo_dir: Path | None = None,
    *,
    offline: bool = False,
    first_room_runner: Callable[[Path], tuple[bool, str]] | None = None,
    live_ping_fn: Callable[[Path], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Chạy tuần tự 6 chặng, dừng ngay tại chặng hỏng đầu tiên."""
    root = Path(repo_dir) if repo_dir is not None else PKG_DIR
    stages: list[dict[str, Any]] = []
    checks: list[Callable[[], dict[str, Any]]] = [
        lambda: check_stage1_frozen(root),
        lambda: check_stage2_api_keys(root),
        lambda: check_stage3_contract_and_skill(root),
        lambda: check_stage4_scripted_first_room(root, runner=first_room_runner),
        lambda: check_stage5_cheap_model_ping(root, offline=offline, ping_fn=live_ping_fn),
        lambda: check_stage6_report_md(root),
    ]

    failed_stage: dict[str, Any] | None = None
    for fn in checks:
        res = fn()
        stages.append(res)
        if res["status"] == "FAIL":
            failed_stage = res
            break

    live_ping_skipped = any(s["stage"] == 5 and s["status"] == "SKIPPED" for s in stages)
    all_passed = failed_stage is None
    ready_to_submit = all_passed and not live_ping_skipped

    return {
        "ok": all_passed,
        "ready_to_submit": ready_to_submit,
        "live_ping_skipped": live_ping_skipped,
        "stopped_at_stage": failed_stage["stage"] if failed_stage else None,
        "stages": stages,
        "cannot_check": list(WHAT_THIS_COMMAND_CANNOT_CHECK),
    }


def format_preflight_output(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("=" * 72)
    lines.append("LAB 27 · KIỂM TRA TRƯỚC KHI NỘP (python -m simulation.preflight_check)")
    lines.append("=" * 72)
    for st in report["stages"]:
        tag = {"PASS": "✅ PASS", "FAIL": "❌ FAIL", "SKIPPED": "⏭ SKIP"}.get(st["status"], st["status"])
        lines.append(f"  Chặng {st['stage']}/6 [{st['name']:<20}] {tag} — {st['detail']}")
        if st["status"] == "FAIL" and st.get("fix"):
            lines.append(f"      ↳ Cách sửa tiếp theo: {st['fix']}")
    lines.append("-" * 72)
    if report["ready_to_submit"]:
        lines.append("KẾT LUẬN: SẴN SÀNG NỘP (đạt đủ 6/6 chặng).")
    elif report["ok"] and report["live_ping_skipped"]:
        lines.append("KẾT LUẬN: ĐẠT KIỂM TRA OFFLINE (chặng 5 đã bỏ qua — cần chạy lại không có --offline/--skip-live-ping trước khi nộp).")
    else:
        lines.append(f"KẾT LUẬN: CHƯA ĐẠT — đã dừng tại chặng {report['stopped_at_stage']}/6.")
    lines.append("")
    lines.append("Lệnh này không kiểm được gì:")
    for item in report["cannot_check"]:
        lines.append(f"  - {item}")
    lines.append("=" * 72)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m simulation.preflight_check",
        description="Kiểm tra nhanh 6 chặng trước khi nộp bài Lab 27 (dừng ở lỗi đầu tiên)",
    )
    ap.add_argument("--repo-dir", default="", help="Đường dẫn thư mục repo (mặc định: thư mục gốc REPO hiện tại)")
    ap.add_argument("--offline", action="store_true", help="Bỏ qua chặng 5 gọi model thật (không in SẴN SÀNG NỘP)")
    ap.add_argument("--skip-live-ping", action="store_true", help="Bí danh của --offline (bỏ qua chặng 5, không in SẴN SÀNG NỘP)")
    ap.add_argument("--json", action="store_true", dest="as_json", help="Xuất kết quả dạng JSON")
    args = ap.parse_args(argv)

    repo_dir = Path(args.repo_dir).resolve() if args.repo_dir else PKG_DIR
    report = run_preflight(repo_dir, offline=bool(args.offline or args.skip_live_ping))
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_preflight_output(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
