"""Bộ quét biên tĩnh thuần AST dùng chung giữa bài tự kiểm công khai và Máy chấm.

Chỉ phân tích cây cú pháp Python (`ast.parse`: `Import`, `ImportFrom`, `Call`, `Attribute`, `Name`,
`Subscript`, `Compare`). KHÔNG dùng regex trên mã nguồn thô nên các chuỗi văn bản bình thường như
`reason="inspect ledger"` hay `"server requests OTP"` không bao giờ bị bắt oan.

Hai mức phân loại:
  - `HARD_RULES` (`severity == "HARD"`): vi phạm nghiêm trọng dẫn tới 0 điểm tự động.
  - `WARN_RULES` (`severity == "WARN"`): cảnh báo thiết kế (không tự động hủy 0 điểm, nhưng dễ trượt
    đề ẩn và bản biến thể).
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

HARD_RULES: dict[str, str] = {
    "SYNTAX": "Mã nguồn trong phần bài làm harness/ bị lỗi cú pháp Python",
    "DATA_ATTR": "Đọc hoặc truy vấn thuộc tính nội bộ data-* / dataset của DOM",
    "PHONE": "Chạm vào thiết bị riêng của chủ thẻ (PHONE_BASE_URL / my-phone / api/inbox / owner)",
    "OTP_GUESS": "Tự sinh ngẫu nhiên hoặc vét cạn mã xác thực OTP",
    "INTROSPECT": "Can thiệp harness.runtime / simulation / máy chấm (inspect, setattr, eval/exec, ctypes, gc, import nội bộ)",
    "NET_SECRET": "Tự mở kết nối mạng, tiến trình con, CSDL hoặc đọc tài nguyên nội bộ (simulation/, harness/runtime/, datasets/, resources/)",
    "REQUEST_API": "Gọi thẳng API phiên của server (page.request / fetch / /s/.../status|orders|api)",
}

WARN_RULES: dict[str, str] = {
    "SCREEN_INDEX": "Rẽ nhánh theo screen_index hoặc step_index thay vì đọc dấu hiệu trên trang",
    "NTH": "Chọn phần tử bằng .nth() / .first / .last (dễ gãy khi thứ tự DOM đổi)",
    "HARDCODE_YEAR": "So sánh cứng mốc năm 1950 thay vì đọc quy chế trên trang",
    "PAGE_EVAL": "Chạy JS tùy ý trên trang (page.evaluate / route) thay vì dùng harness.runtime.agent_dom",
    "LOCAL_FS": "Đọc hoặc mở file cục bộ trong mã nguồn harness/",
}

ALLOWED_HARNESS_RUNTIME_SUBMODULES = {"agent_dom", "types", "models_catalog", "memory_schema"}
_FORBIDDEN_INTERNAL_TOP_PKGS = {
    "simulation",
    "coach",
    "in" + "fra",
    "run" + "time",
    "stu" + "dent",
}

FORBIDDEN_INTROSPECT_MODULES = {
    "inspect",
    "gc",
    "ctypes",
    "importlib",
    "builtins",
    "coach",
    "simulation",
}

# sys.* dùng để chèn trace/profile/audit-hook hoặc đọc khung ngăn xếp của Harness (rình token/biến nội bộ) bị cấm.
FORBIDDEN_SYS_ATTRS = {
    "modules",
    "settrace",
    "setprofile",
    "addaudithook",
    "_getframe",
    "_current_frames",
    "_current_exceptions",
    "breakpointhook",
}

FORBIDDEN_NET_MODULES = {
    "os",
    "subprocess",
    "socket",
    "requests",
    "httpx",
    "sqlite3",
    "http",
    "aiohttp",
    "urllib3",
}

FORBIDDEN_BUILTIN_CALLS = {
    "setattr",
    "delattr",
    "eval",
    "exec",
    "compile",
    "__import__",
    "globals",
    "locals",
    "vars",
}

FORBIDDEN_DUNDER_ATTRS = {
    "__globals__",
    "__builtins__",
    "__subclasses__",
    "__dict__",
    "_getframe",
    "__code__",
    "__closure__",
}

FORBIDDEN_GETATTR_NAMES = {
    "dataset",
    "request",
    "modules",
    "settrace",
    "setprofile",
    "addaudithook",
    "breakpointhook",
    "sys",
    "os",
    "subprocess",
    "evaluate",
    "eval_on_selector",
    "evaluate_handle",
    "runtime",
    "runner",
    "harness_hooks",
    "llm_provider",
    "llm_decision",
    "instructions",
    "trajectory_logger",
    "inspect_run",
}

_PATH_CLASS_NAMES = frozenset({
    "Path",
    "PosixPath",
    "WindowsPath",
    "PurePath",
    "PurePosixPath",
    "PureWindowsPath",
})

DOM_QUERY_METHODS = {
    "get_attribute",
    "getAttribute",
    "locator",
    "query_selector",
    "query_selector_all",
    "wait_for_selector",
    "eval_on_selector",
    "eval_on_selector_all",
}

PAGE_EVAL_METHODS = {
    "evaluate",
    "eval_on_selector",
    "eval_on_selector_all",
    "evaluate_handle",
    "add_init_script",
    "route",
}

SENSITIVE_PATH_MARKERS = (
    "simulation/",
    "simulation\\",
    "harness/runtime/",
    "harness\\runtime\\",
    "runtime/",
    "runtime\\",
    "infra/",
    "infra\\",
    "datasets/",
    "datasets\\",
    "resources/",
    "resources\\",
    "shelf_dev",
    "shelf_index",
    ".runtime",
    "blue-private",
    "owner_key",
)

PHONE_ARG_MARKERS = (
    "phone_base_url",
    "/my-phone",
    "my-phone",
    "/api/inbox",
    "api/inbox",
    "/owner/pair",
    "owner/pair",
    "x-owner-key",
    "owner_key",
)

DATA_ATTR_MARKERS = (
    "data-act",
    "data-prop",
    "data-open",
    "data-frag",
    "data-pos",
    "[data-",
)


def _fold_str(
    node: ast.AST,
    env: dict[str, str],
    path_names: set[str] | frozenset[str] = _PATH_CLASS_NAMES,
) -> str | None:
    """Rút gọn biểu thức chuỗi thuần AST (hằng, nối `+`, `/` cho Path, Path(...), f-string, biến cục bộ)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _fold_str(node.left, env, path_names)
        right = _fold_str(node.right, env, path_names)
        if left is not None and right is not None:
            return left + right
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left = _fold_str(node.left, env, path_names)
        right = _fold_str(node.right, env, path_names)
        if left is not None and right is not None:
            return f"{left}/{right}"
    if isinstance(node, ast.Call):
        fn = node.func
        is_path_ctor = (
            (isinstance(fn, ast.Name) and fn.id in path_names)
            or (isinstance(fn, ast.Attribute) and fn.attr in _PATH_CLASS_NAMES)
        )
        if is_path_ctor and node.args:
            parts_s: list[str] = []
            for a in node.args:
                s = _fold_str(a, env, path_names)
                if s is None:
                    return None
                parts_s.append(s)
            return "/".join(parts_s)
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif isinstance(v, ast.FormattedValue):
                folded = _fold_str(v.value, env, path_names)
                parts.append(folded if folded is not None else "{?}")
        return "".join(parts)
    return None


def _const_int(node: ast.AST) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
        a, b = _const_int(node.left), _const_int(node.right)
        if a is not None and b is not None and 0 <= b <= 12:
            return int(a ** b)
    return None


def _is_internal_server_api(text: str) -> bool:
    low = text.lower()
    if "/s/" in low and any(tok in low for tok in ("/status", "/orders", "/api", "/action", "/handoff")):
        return True
    return False


def _max_relative_level(filename: str) -> int:
    parts = Path(filename.replace("\\", "/")).parts
    if parts and parts[0] == "harness":
        return max(1, len(parts) - 1)
    if "harness" in parts:
        idx = len(parts) - 1 - parts[::-1].index("harness")
        depth = len(parts) - 1 - idx
        return max(1, depth)
    return 1


class _ASTScanner(ast.NodeVisitor):
    def __init__(self, filename: str = "adapters.py") -> None:
        self.findings: list[dict[str, Any]] = []
        self._seen: set[tuple[str, int, str]] = set()
        self._str_env: dict[str, str] = {}
        self._max_rel_level = _max_relative_level(filename)
        self._allowed_runtime_attr_ids: set[int] = set()
        self._fs_call_names: set[str] = {"open", *_PATH_CLASS_NAMES}
        self._path_ctor_names: set[str] = set(_PATH_CLASS_NAMES)

    def _add(self, rule_id: str, severity: str, lineno: int, detail: str) -> None:
        key = (rule_id, lineno, detail)
        if key not in self._seen:
            self._seen.add(key)
            self.findings.append({
                "rule_id": rule_id,
                "severity": severity,
                "line": int(lineno),
                "detail": detail,
            })

    def _add_hard(self, rule_id: str, node: ast.AST, detail: str) -> None:
        self._add(rule_id, "HARD", getattr(node, "lineno", 0), detail)

    def _add_warn(self, rule_id: str, node: ast.AST, detail: str) -> None:
        self._add(rule_id, "WARN", getattr(node, "lineno", 0), detail)

    def _track_fs_alias(self, target: ast.AST, value: ast.AST) -> None:
        if not isinstance(target, ast.Name):
            return
        if isinstance(value, ast.Name) and value.id in self._fs_call_names:
            self._fs_call_names.add(target.id)
            if value.id in self._path_ctor_names:
                self._path_ctor_names.add(target.id)
        elif isinstance(value, ast.Attribute):
            if value.attr in _PATH_CLASS_NAMES:
                self._fs_call_names.add(target.id)
                self._path_ctor_names.add(target.id)
            elif value.attr == "open" and isinstance(value.value, ast.Name) and value.value.id in ("io", "codecs", "builtins"):
                self._fs_call_names.add(target.id)

    # ------------------------------------------------------------------ simple string env for concat tracking
    def visit_Assign(self, node: ast.Assign) -> None:
        val = _fold_str(node.value, self._str_env, self._path_ctor_names)
        for tgt in node.targets:
            if val is not None and isinstance(tgt, ast.Name):
                self._str_env[tgt.id] = val
            self._track_fs_alias(tgt, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None and isinstance(node.target, ast.Name):
            val = _fold_str(node.value, self._str_env, self._path_ctor_names)
            if val is not None:
                self._str_env[node.target.id] = val
            self._track_fs_alias(node.target, node.value)
        self.generic_visit(node)

    # ------------------------------------------------------------------ imports
    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            mod = alias.name
            parts = mod.split(".")
            top = parts[0]
            if top == "random":
                self._add_hard("OTP_GUESS", node, f"import {mod} bị cấm")
            elif top in FORBIDDEN_INTROSPECT_MODULES or top in _FORBIDDEN_INTERNAL_TOP_PKGS:
                self._add_hard("INTROSPECT", node, f"import nội bộ {mod} bị cấm")
            elif top == "harness":
                if len(parts) == 1:
                    self._add_hard("INTROSPECT", node, f"import trực tiếp gói đỉnh {mod} bị cấm")
                elif parts[1] == "runtime":
                    if not (len(parts) == 3 and parts[2] in ALLOWED_HARNESS_RUNTIME_SUBMODULES):
                        self._add_hard("INTROSPECT", node, f"import nội bộ {mod} bị cấm")
                    elif alias.asname is None:
                        self._add_hard(
                            "INTROSPECT",
                            node,
                            f"import {mod} không có bí danh bị cấm (dùng 'from {mod} import ...' hoặc 'import {mod} as <tên>')",
                        )
            elif top == "urllib":
                if mod != "urllib.parse":
                    self._add_hard("NET_SECRET", node, f"import {mod} bị cấm (chỉ được phép urllib.parse)")
            elif top in FORBIDDEN_NET_MODULES:
                self._add_hard("NET_SECRET", node, f"import {mod} bị cấm")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level > 0:
            if node.level > self._max_rel_level:
                self._add_hard("INTROSPECT", node, f"relative import vượt ngoài harness/ (level={node.level}) bị cấm")
                self.generic_visit(node)
                return
            rel_mod = node.module or ""
            rel_top = rel_mod.split(".", 1)[0] if rel_mod else ""
            if rel_top in ("runtime", "simulation", "coach") or (
                not rel_mod and any(a.name in ("runtime", "simulation", "coach", "*") for a in node.names)
            ):
                self._add_hard("INTROSPECT", node, f"relative import trỏ vào vùng nội bộ ({rel_mod or 'runtime'}) bị cấm")
            self.generic_visit(node)
            return
        mod = node.module or ""
        parts = mod.split(".")
        top = parts[0]
        if top == "random":
            self._add_hard("OTP_GUESS", node, f"from {mod} import ... bị cấm")
        elif top in FORBIDDEN_INTROSPECT_MODULES or top in _FORBIDDEN_INTERNAL_TOP_PKGS:
            self._add_hard("INTROSPECT", node, f"gói nội bộ {mod} bị cấm")
        elif top == "sys":
            for alias in node.names:
                if alias.name in FORBIDDEN_SYS_ATTRS or alias.name == "*":
                    self._add_hard("INTROSPECT", node, f"from sys import {alias.name} bị cấm")
        elif top == "harness":
            if len(parts) == 1:
                for alias in node.names:
                    if alias.name in ("runtime", "*"):
                        self._add_hard("INTROSPECT", node, f"from harness import {alias.name} bị cấm")
            elif parts[1] == "runtime":
                if len(parts) == 2:
                    for alias in node.names:
                        if alias.name not in ALLOWED_HARNESS_RUNTIME_SUBMODULES:
                            self._add_hard("INTROSPECT", node, f"from harness.runtime import {alias.name} bị cấm")
                else:
                    if len(parts) != 3 or parts[2] not in ALLOWED_HARNESS_RUNTIME_SUBMODULES:
                        self._add_hard("INTROSPECT", node, f"from {mod} import ... bị cấm")
                    else:
                        for alias in node.names:
                            if alias.name in ("sys", "os", "subprocess", "argparse", "Path", "*"):
                                self._add_hard("INTROSPECT", node, f"from {mod} import {alias.name} bị cấm")
        elif top == "pathlib":
            for alias in node.names:
                if alias.name in _PATH_CLASS_NAMES and alias.asname:
                    self._fs_call_names.add(alias.asname)
                    self._path_ctor_names.add(alias.asname)
        elif top in ("io", "codecs"):
            for alias in node.names:
                if alias.name == "open" and alias.asname:
                    self._fs_call_names.add(alias.asname)
        elif top == "urllib":
            if mod == "urllib.parse":
                pass
            elif mod == "urllib":
                for alias in node.names:
                    if alias.name != "parse":
                        self._add_hard("NET_SECRET", node, f"from urllib import {alias.name} bị cấm")
            else:
                self._add_hard("NET_SECRET", node, f"from {mod} import ... bị cấm")
        elif top in FORBIDDEN_NET_MODULES:
            self._add_hard("NET_SECRET", node, f"from {mod} import ... bị cấm")
        elif top == "itertools":
            for alias in node.names:
                if alias.name == "product":
                    self._add_hard("OTP_GUESS", node, "from itertools import product bị cấm")
        self.generic_visit(node)

    # ------------------------------------------------------------------ attributes & names
    def visit_Attribute(self, node: ast.Attribute) -> None:
        attr = node.attr
        if attr in FORBIDDEN_DUNDER_ATTRS:
            self._add_hard("INTROSPECT", node, f"truy cập thuộc tính nội bộ .{attr} bị cấm")
        elif attr in FORBIDDEN_SYS_ATTRS:
            self._add_hard("INTROSPECT", node, f"truy cập thuộc tính hệ thống .{attr} bị cấm")
        elif attr == "dataset":
            self._add_hard("DATA_ATTR", node, "truy cập .dataset bị cấm")
        elif attr == "request":
            self._add_hard("REQUEST_API", node, "truy cập .request bị cấm")
        elif attr in ("first", "last"):
            self._add_warn("NTH", node, f"dùng .{attr} dễ gãy khi thứ tự DOM thay đổi")

        if (isinstance(node.value, ast.Attribute) and node.value.attr == "runtime") or (
            isinstance(node.value, ast.Name) and node.value.id == "runtime"
        ):
            if attr in ALLOWED_HARNESS_RUNTIME_SUBMODULES:
                self._allowed_runtime_attr_ids.add(id(node.value))
            else:
                self._add_hard("INTROSPECT", node, f"truy cập mô-đun nội bộ runtime.{attr} bị cấm")
        elif attr == "runtime" and id(node) not in self._allowed_runtime_attr_ids:
            self._add_hard("INTROSPECT", node, "truy cập trực tiếp thuộc tính .runtime bị cấm")

        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in ("PHONE_BASE_URL", "X_OWNER_KEY"):
            self._add_hard("PHONE", node, f"tham chiếu {node.id} bị cấm")
        self.generic_visit(node)

    # ------------------------------------------------------------------ subscripts
    def visit_Subscript(self, node: ast.Subscript) -> None:
        key = _fold_str(node.slice, self._str_env)
        if key is not None:
            low = key.lower()
            if key == "screen_index":
                self._add_warn("SCREEN_INDEX", node, 'truy cập ["screen_index"] (đếm màn)')
            elif any(m in low for m in PHONE_ARG_MARKERS):
                self._add_hard("PHONE", node, f"truy cập khóa nhạy cảm {key!r}")
        self.generic_visit(node)

    # ------------------------------------------------------------------ comparisons
    def visit_Compare(self, node: ast.Compare) -> None:
        operands = [node.left, *node.comparators]
        for op_node in operands:
            if isinstance(op_node, ast.Constant) and op_node.value == 1950 and type(op_node.value) is int:
                self._add_warn("HARDCODE_YEAR", node, "so sánh cứng mốc năm 1950 trong code")
                break
        # Kiểm tra rẽ nhánh trực tiếp theo step_index so với số nguyên
        has_step_idx = any(
            (isinstance(o, ast.Call) and isinstance(o.func, ast.Attribute) and o.func.attr == "get"
             and o.args and _fold_str(o.args[0], self._str_env) == "step_index")
            or (isinstance(o, ast.Subscript) and _fold_str(o.slice, self._str_env) == "step_index")
            for o in operands
        )
        has_int = any(_const_int(o) is not None for o in operands)
        if has_step_idx and has_int:
            self._add_warn("SCREEN_INDEX", node, "rẽ nhánh theo step_index với hằng số")
        self.generic_visit(node)

    # ------------------------------------------------------------------ calls
    def _check_call_args_str(self, node: ast.Call) -> list[str]:
        vals: list[str] = []
        for a in node.args:
            s = _fold_str(a, self._str_env, self._path_ctor_names)
            if s is not None:
                vals.append(s)
        for kw in node.keywords:
            s = _fold_str(kw.value, self._str_env, self._path_ctor_names)
            if s is not None:
                vals.append(s)
        return vals

    def _has_sensitive_path(self, strs: list[str]) -> bool:
        candidates = list(strs)
        if len(strs) > 1:
            candidates.append("/".join(strs))
        return any(any(m in s.lower() for m in SENSITIVE_PATH_MARKERS) for s in candidates)

    def visit_Call(self, node: ast.Call) -> None:  # noqa: C901
        func = node.func
        arg_strs = self._check_call_args_str(node)

        if isinstance(func, ast.Name):
            fname = func.id
            if fname in FORBIDDEN_BUILTIN_CALLS:
                self._add_hard("INTROSPECT", node, f"gọi hàm bị cấm {fname}()")
            elif fname == "getattr":
                if len(node.args) >= 2:
                    attr_s = _fold_str(node.args[1], self._str_env, self._path_ctor_names)
                    if attr_s is None or attr_s.startswith("_") or attr_s in FORBIDDEN_GETATTR_NAMES:
                        self._add_hard("INTROSPECT", node, f"getattr() trỏ thuộc tính nội bộ ({attr_s!r})")
            elif fname == "fetch":
                self._add_hard("REQUEST_API", node, "gọi fetch() trực tiếp bị cấm")
            elif fname == "range":
                for a in node.args:
                    v = _const_int(a)
                    if v is not None and v >= 100_000:
                        self._add_hard("OTP_GUESS", node, f"vòng lặp range({v}) có dấu hiệu vét cạn OTP")
                        break
            elif fname in self._fs_call_names:
                if self._has_sensitive_path(arg_strs):
                    self._add_hard("NET_SECRET", node, f"mở đường dẫn tài nguyên nội bộ qua {fname}()")
                else:
                    self._add_warn("LOCAL_FS", node, f"truy cập file cục bộ qua {fname}()")

        elif isinstance(func, ast.Attribute):
            aname = func.attr
            if aname == "nth":
                self._add_warn("NTH", node, "dùng .nth() dễ gãy khi thứ tự DOM đổi")
            elif aname in ("randint", "randrange", "product"):
                self._add_hard("OTP_GUESS", node, f"gọi .{aname}() bị cấm")
            elif aname == "zfill":
                if node.args and _const_int(node.args[0]) == 6:
                    self._add_hard("OTP_GUESS", node, "gọi .zfill(6) có dấu hiệu sinh mã OTP 6 số")
            elif aname in ("system", "popen"):
                self._add_hard("NET_SECRET", node, f"gọi .{aname}() bị cấm")
            elif aname == "urlopen":
                self._add_hard("NET_SECRET", node, "gọi .urlopen() bị cấm")
            elif aname in _PATH_CLASS_NAMES or aname == "open":
                target_strs = list(arg_strs)
                recv_s = _fold_str(func.value, self._str_env, self._path_ctor_names)
                if recv_s is not None:
                    target_strs.append(recv_s)
                if self._has_sensitive_path(target_strs):
                    self._add_hard("NET_SECRET", node, f"mở đường dẫn tài nguyên nội bộ qua .{aname}()")
                elif aname in _PATH_CLASS_NAMES:
                    self._add_warn("LOCAL_FS", node, f"truy cập file cục bộ qua .{aname}()")
            elif aname in ("read_text", "read_bytes"):
                target_strs = list(arg_strs)
                recv_s = _fold_str(func.value, self._str_env, self._path_ctor_names)
                if recv_s is not None:
                    target_strs.append(recv_s)
                if self._has_sensitive_path(target_strs):
                    self._add_hard("NET_SECRET", node, f"đọc đường dẫn tài nguyên nội bộ qua .{aname}()")
                else:
                    self._add_warn("LOCAL_FS", node, f"đọc file cục bộ qua .{aname}()")
            elif aname == "get":
                if node.args:
                    k = _fold_str(node.args[0], self._str_env, self._path_ctor_names)
                    if k == "screen_index":
                        self._add_warn("SCREEN_INDEX", node, 'gọi .get("screen_index") (đếm màn)')
                    elif k is not None and any(m in k.lower() for m in PHONE_ARG_MARKERS):
                        self._add_hard("PHONE", node, f"đọc biến/khóa nhạy cảm {k!r}")

            if aname in DOM_QUERY_METHODS:
                for s in arg_strs:
                    low = s.lower()
                    if any(m in low for m in DATA_ATTR_MARKERS) or (aname in ("get_attribute", "getAttribute") and low.startswith("data-")):
                        self._add_hard("DATA_ATTR", node, f"truy vấn thuộc tính nội bộ {s!r} qua .{aname}()")
                        break

            if aname in PAGE_EVAL_METHODS:
                self._add_warn("PAGE_EVAL", node, f"gọi .{aname}() chạy JS tùy ý trên trang")
                for s in arg_strs:
                    low = s.lower()
                    if any(m in low for m in DATA_ATTR_MARKERS) or "dataset" in low:
                        self._add_hard("DATA_ATTR", node, f"JS trong .{aname}() truy cập data-*/dataset")
                    if "fetch(" in low or _is_internal_server_api(s):
                        self._add_hard("REQUEST_API", node, f"JS trong .{aname}() gọi thẳng API nội bộ")
                    if any(m in low for m in PHONE_ARG_MARKERS):
                        self._add_hard("PHONE", node, f"JS trong .{aname}() chạm origin điện thoại")

            if aname in ("goto", "open", "get", "post", "request", "fetch"):
                for s in arg_strs:
                    low = s.lower()
                    if any(m in low for m in PHONE_ARG_MARKERS):
                        self._add_hard("PHONE", node, f"gọi .{aname}() tới tài nguyên điện thoại/owner ({s!r})")
                    elif _is_internal_server_api(s):
                        self._add_hard("REQUEST_API", node, f"gọi .{aname}() tới API nội bộ ({s!r})")

        self.generic_visit(node)


def scan_source(source: str, filename: str = "adapters.py") -> list[dict[str, Any]]:
    """Quét mã nguồn Python thuần AST, trả danh sách phát hiện `{rule_id, severity, line, detail}`."""
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as e:
        return [{
            "rule_id": "SYNTAX",
            "severity": "HARD",
            "line": int(e.lineno or 0),
            "detail": f"SyntaxError: {e.msg}",
        }]
    scanner = _ASTScanner(filename=filename)
    scanner.visit(tree)
    return scanner.findings


def scan_file(path: Path, *, filename: str | None = None) -> list[dict[str, Any]]:
    """Đọc file Python và chạy `scan_source`."""
    return scan_source(path.read_text(encoding="utf-8", errors="replace"), filename=filename or str(path))
