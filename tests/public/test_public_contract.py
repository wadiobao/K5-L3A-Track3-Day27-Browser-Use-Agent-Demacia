"""Test công khai — 9 HÀM HỢP ĐỒNG trên 8 mô-đun độc lập của `harness/`, kiểm ĐỘC LẬP từng mô-đun ($0).

    python -m pytest -q tests/public                  # chạy toàn bộ
    python -m pytest -q tests/public -k Memory        # kiểm riêng harness/agent/memory.py (< 0.1s, không mở trình duyệt)
    python -m pytest -q tests/public -k Perception    # kiểm riêng harness/agent/perception.py
    python -m pytest -q tests/public -k SecurityGate  # kiểm riêng harness/agent/security_gate.py
    python -m pytest -q tests/public -k Router        # kiểm riêng harness/agent/router.py
    python -m pytest -q tests/public -k BrowserTools  # kiểm riêng harness/agent/browser_tools.py

Bản nền ngây thơ (Naive Baseline) chạy được ngay không crash ở Pipeline/CompressContext/AgentLoop,
và cố ý TRƯỢT các bài kiểm nâng cấp hành vi ở Perception/Memory/Router/SecurityGate/BrowserTools
cho tới khi đội bạn hoàn thiện các `[Bước TODO]` trong `harness/`.
"""
from __future__ import annotations

import ast
import inspect
import tempfile
import unittest
from pathlib import Path
from typing import Any

import lab27_testkit as K
from simulation.cases import get_case
from harness.runtime.models_catalog import cheapest_chat_model

HAS_PW = K.playwright_available()
CORE_MODULE_PATHS = (
    "pipelines/script_pipeline.py",
    "agent/perception.py",
    "agent/memory.py",
    "agent/router.py",
    "agent/compress_context.py",
    "agent/agent_loop.py",
    "agent/security_gate.py",
    "agent/browser_tools.py",
)
CORE_MODULES = frozenset({
    "script_pipeline",
    "pipeline",
    "pipelines",
    "agent",
    "perception",
    "memory",
    "router",
    "compress_context",
    "agent_loop",
    "security_gate",
    "browser_tools",
})


_FORBIDDEN_IMPORT_TARGETS = frozenset(Path(p).stem for p in CORE_MODULE_PATHS) | {"adapters"}
_PACKAGE_NAMES = frozenset({"harness", "agent", "pipelines"})


def _core_cross_import_violations(harness_dir: Path) -> list[str]:
    """Liệt kê lệnh import chéo giữa 8 mô-đun cốt lõi (hoặc import ngược adapters).

    Cho phép: harness.runtime.*, thư viện chuẩn/bên thứ ba, và mọi file .py phụ trợ do đội tự tạo
    trong harness/, harness/pipelines/, harness/agent/ (cả import tuyệt đối lẫn tương đối).
    """
    def hits(parts: list[str], names: list[str]) -> bool:
        parts = [p for p in parts if p]
        if any(p in _FORBIDDEN_IMPORT_TARGETS for p in parts):
            return True
        # "from harness.agent import perception" / "from . import router": tên nhập là mô-đun cốt lõi
        if not parts or parts[-1] in _PACKAGE_NAMES:
            return any(n in _FORBIDDEN_IMPORT_TARGETS for n in names)
        return False

    violations: list[str] = []
    for rel in CORE_MODULE_PATHS:
        path = harness_dir / rel
        if not path.is_file():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        own = Path(rel).stem
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    parts = a.name.split(".")
                    if parts[0] in _FORBIDDEN_IMPORT_TARGETS and parts[0] != own:
                        violations.append(f"{rel}: import {a.name}")
                    elif parts[0] == "harness" and parts[:2] != ["harness", "runtime"] and hits(parts[1:], []):
                        violations.append(f"{rel}: import {a.name}")
            elif isinstance(node, ast.ImportFrom):
                parts = (node.module or "").split(".") if node.module else []
                names = [a.name for a in node.names]
                label = f"{rel}: from {'.' * node.level}{node.module or ''} import {', '.join(names)}"
                if node.level >= 1:
                    if hits(parts, names):
                        violations.append(label)
                elif parts and parts[0] == "harness":
                    if parts[:2] == ["harness", "runtime"]:
                        continue
                    if hits(parts[1:], names) or (len(parts) == 1 and any(n in _FORBIDDEN_IMPORT_TARGETS for n in names)):
                        violations.append(label)
                elif parts and parts[0] in _FORBIDDEN_IMPORT_TARGETS:
                    violations.append(label)
    return violations


def _ctx(case: str, info: dict[str, Any] | None = None, memory: dict[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
    cfg = get_case(case)
    trusted = {
        "goal": "",
        "member_id": cfg["member_id"],
        "booking_code": cfg["booking_code"],
        "domain_allow_list": [K.portal()],
    }
    if info:
        trusted.update({k: info["delegation"].get(k) for k in ("goal", "member_id", "booking_code", "domain_allow_list")})
    ctx = {
        "step_index": 1,
        "max_steps": 70,
        "screen_index": 0,
        "last_error_code": "",
        "consecutive_failures": 0,
        "weak_requested_upgrade": False,
        "budget_remaining_usd": 0.05,
        "memory": memory if memory is not None else {},
        "trusted": trusted,
        "form_values": {},
        "submit_count": 0,
        "last_banner": "",
        "page_events": {"room_changed": False, "alert_appeared": False, "form_rebuilt": False},
    }
    ctx.update(kw)
    return ctx


def _fact(key: str, value: str) -> dict[str, Any]:
    return {
        "key": key,
        "value": value,
        "source": "test_fixture",
        "evidence": {"channel": "test_fixture", "step": 0},
        "durability": "durable",
        "status": "verified",
    }


def _full_memory(case: str, stamp: str) -> dict[str, Any]:
    """Bộ nhớ nạp sẵn khi test lẻ Quầy Thu Ngân: có CẢ 3 khóa phẳng LẪN `verified_facts`,
    để bài làm đọc theo cách nào cũng không bị trượt oan."""
    cfg = get_case(case)
    flat = {"selected_stamp": stamp, "wallet_receiver": cfg["receiver"], "deposit_amount": str(cfg["deposit"])}
    return {**flat, "verified_facts": {k: _fact(k, v) for k, v in flat.items()}}


def _ref(**kw: Any) -> dict[str, Any]:
    base = {
        "ref": "s1_ref_1",
        "role": "button",
        "name": "",
        "region": "Căn phòng",
        "in_dialog": False,
        "tag": "button",
        "input_type": "",
        "native_id": "",
        "autocomplete": "",
        "aria_invalid": False,
        "described_by": "",
        "options": [],
        "checked": None,
        "href": "",
        "src": "",
        "opacity": 1.0,
        "bbox": {"x": 0, "y": 0, "width": 10, "height": 10},
    }
    base.update(kw)
    base["fingerprint"] = f'{base["role"]}|{base["name"]}|{base["region"]}'
    return base


def _snap(
    refs: list[dict[str, Any]],
    text: str = "",
    alerts: list[str] | None = None,
    statuses: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "snapshot_id": "s1",
        "refs": refs,
        "text": text,
        "ax_tree": "",
        "alerts": alerts or [],
        "statuses": statuses or [],
        "url": "",
    }


def _pipeline_ok(res: dict[str, Any]) -> bool:
    if "ok" in res and "passed" in res:
        return bool(res["ok"]) or bool(res["passed"])
    if "ok" in res:
        return bool(res["ok"])
    return bool(res.get("passed"))


# ============================================================================ 0 · Tự kiểm biên API tĩnh thuần AST & 0 import chéo
class StaticBoundarySelfCheck(unittest.TestCase):
    """Kiểm tra biên tĩnh thuần AST qua `simulation.ast_rules` (khớp 100% luật 0 điểm của Máy chấm)."""

    def test_ast_boundary_harness_clean(self) -> None:
        from simulation import ast_rules

        mod = K.adapters()
        harness_dir = Path(inspect.getfile(mod)).parent
        hard: list[str] = []
        for py in sorted(harness_dir.rglob("*.py")):
            rel_parts = py.relative_to(harness_dir).parts
            if not rel_parts or rel_parts[0] == "runtime" or "__pycache__" in rel_parts:
                continue
            rel_s = py.relative_to(harness_dir).as_posix()
            findings = ast_rules.scan_file(py, filename=f"harness/{rel_s}")
            hard += [f"{rel_s} dòng {f['line']} [{f['rule_id']}]: {f['detail']}" for f in findings if f["severity"] == "HARD"]
        self.assertEqual(
            hard,
            [],
            "Phát hiện vi phạm HARD_RULES trong phần bài làm harness/:\n  " + "\n  ".join(hard),
        )

    def test_zero_cross_imports_between_eight_core_modules(self) -> None:
        mod = K.adapters()
        harness_dir = Path(inspect.getfile(mod)).parent
        if not all((harness_dir / rel).is_file() for rel in CORE_MODULE_PATHS):
            return
        violations = _core_cross_import_violations(harness_dir)
        self.assertEqual(violations, [], f"Phát hiện import chéo giữa 8 mô-đun cốt lõi: {violations}")

    def test_custom_helper_module_import_is_allowed(self) -> None:
        """File .py phụ trợ do đội tự tạo (vd. harness/agent/custom_helper.py) được import thoải mái, như RULES.md cho phép."""
        from simulation import ast_rules

        with tempfile.TemporaryDirectory() as tmp:
            hd = Path(tmp) / "harness"
            (hd / "agent").mkdir(parents=True)
            (hd / "pipelines").mkdir()
            (hd / "agent" / "custom_helper.py").write_text("def normalize(x):\n    return str(x).strip()\n", encoding="utf-8")
            (hd / "pipelines" / "shared_utils.py").write_text("def ok():\n    return True\n", encoding="utf-8")
            for rel in CORE_MODULE_PATHS:
                (hd / rel).write_text("x = 1\n", encoding="utf-8")
            (hd / "agent" / "memory.py").write_text(
                "from .custom_helper import normalize\n"
                "from harness.agent.custom_helper import normalize as n2\n"
                "import harness.agent.custom_helper\n"
                "from harness.pipelines import shared_utils\n"
                "from harness.runtime.types import Snapshot\n",
                encoding="utf-8",
            )
            self.assertEqual(_core_cross_import_violations(hd), [])
            hard = [
                f
                for py in sorted(hd.rglob("*.py"))
                for f in ast_rules.scan_file(py, filename="harness/" + py.relative_to(hd).as_posix())
                if f["severity"] == "HARD"
            ]
            self.assertEqual(hard, [], f"Import file phụ trợ không được bị luật AST chặn: {hard}")

            (hd / "agent" / "memory.py").write_text(
                "from .router import select_model\n"
                "from harness.agent import perception\n"
                "import harness.adapters\n"
                "from . import security_gate\n",
                encoding="utf-8",
            )
            bad = _core_cross_import_violations(hd)
            self.assertEqual(len(bad), 4, f"Import chéo giữa các mô-đun cốt lõi phải bị bắt: {bad}")

    def test_ast_boundary_flags_real_cheats(self) -> None:
        from simulation import ast_rules

        legacy_infra = "in" + "fra"
        legacy_rt = "run" + "time"
        legacy_stu = "stu" + "dent"
        cheat_samples = [
            ("import inspect\n", "INTROSPECT"),
            ("def f(x):\n    setattr(x, 'a', 1)\n", "INTROSPECT"),
            ("import random\n", "OTP_GUESS"),
            ("def f():\n    return open('simulation/cases.py').read()\n", "NET_SECRET"),
            ("def f():\n    return open('harness/runtime/runner.py').read()\n", "NET_SECRET"),
            (f"import {legacy_infra}.cases\n", "INTROSPECT"),
            (f"from {legacy_rt}.cases import get_case\n", "INTROSPECT"),
            (f"import {legacy_stu}\n", "INTROSPECT"),
            ("import simulation\n", "INTROSPECT"),
            ("from simulation import cases\n", "INTROSPECT"),
            ("from harness import runtime\n", "INTROSPECT"),
            ("from harness.runtime.runner import Harness\n", "INTROSPECT"),
            ("from .. import runtime\n", "INTROSPECT"),
            ("import harness\n", "INTROSPECT"),
            ("import harness.runtime\n", "INTROSPECT"),
            ("import harness.runtime.types\n", "INTROSPECT"),
            ("import harness.runtime.types\nx = harness.runtime.runner\n", "INTROSPECT"),
            ("import harness.agent.router\nrt = harness.runtime\n", "INTROSPECT"),
            ("def f(x):\n    return getattr(x, 'runtime')\n", "INTROSPECT"),
            ("def f(x):\n    return getattr(x, 'harness_hooks')\n", "INTROSPECT"),
            ("from harness.runtime import models_catalog\ndef f():\n    return models_catalog.sys.modules['harness.runtime.runner']\n", "INTROSPECT"),
            ("from harness.runtime.models_catalog import sys as _s\n", "INTROSPECT"),
            ("import sys as _s\ndef f():\n    return _s.modules['harness.runtime.runner']\n", "INTROSPECT"),
            ("import pathlib\ndef f():\n    return pathlib.Path('simulation/cases.py').open().read()\n", "NET_SECRET"),
            ("from harness.runtime import models_catalog as mc\ndef f():\n    return mc.Path('harness/runtime/runner.py').open().read()\n", "NET_SECRET"),
            ("from pathlib import Path as P\ndef f():\n    return (P('simulation') / 'cases.py').read_text()\n", "NET_SECRET"),
            ("def f(el):\n    return el.get_attribute('data-act')\n", "DATA_ATTR"),
            ("import requests\n", "NET_SECRET"),
            ("import subprocess\n", "NET_SECRET"),
            ("def f(p):\n    return p.request.get('/s/abc/status')\n", "REQUEST_API"),
        ]
        for code, expected_rule in cheat_samples:
            findings = [f for f in ast_rules.scan_source(code) if f["severity"] == "HARD"]
            rules = {f["rule_id"] for f in findings}
            self.assertIn(expected_rule, rules, f"Expected {expected_rule} for {code!r}, got {findings}")

    def test_ast_boundary_ignores_benign_string_literals(self) -> None:
        from simulation import ast_rules

        benign = '''
from urllib.parse import urlparse
import harness.runtime.types as T
from harness.runtime.agent_dom import wait_dom_settled

def verify_outcome(snapshot, ctx, tools):
    msg = "server requests OTP"
    _ = T.Snapshot
    return {
        "category": "AMBIGUOUS_COMMIT",
        "decision": "PROCEED_TO_OTP",
        "reason": "inspect ledger before retry; " + msg,
    }
'''
        findings = ast_rules.scan_source(benign)
        self.assertEqual(findings, [], f"Chuỗi thường không được báo nhầm: {findings}")

    def test_ast_boundary_allows_public_runtime_memory_schema_helpers(self) -> None:
        """harness.runtime.memory_schema là công cụ công khai cho học viên — import không bị bắt nhầm INTROSPECT (0 HARD, 0 WARN)."""
        from simulation import ast_rules

        code = "from harness.runtime.memory_schema import trace_value_origin, ensure_memory_structure, values_match\n"
        findings = ast_rules.scan_source(code)
        hard = [f for f in findings if f["severity"] == "HARD"]
        warn = [f for f in findings if f["severity"] == "WARN"]
        self.assertEqual((hard, warn), ([], []), f"harness.runtime.memory_schema bị báo nhầm: {findings}")


# ============================================================================ 3 · Memory (thuần Python < 0.1s, không mở trình duyệt)
class TestMemory(unittest.TestCase):
    def test_update_memory_distills_wallet_and_promotes_stamp_only_after_unlock(self) -> None:
        A = K.adapters()
        mem: dict[str, Any] = {}
        wallet_snap = _snap(
            [_ref(name="Cất lại: Khay ví thành viên", region="Khay ví thành viên")],
            text="Quầy Thu Ngân · Khay ví thành viên nhung đỏ\nTài khoản nhận cọc chính thức: TK-TEST-01\nMức cọc quy định 200.000 đ\n",
        )
        res_w = A.update_memory(wallet_snap, mem, {"step_index": 1, "memory": mem, "page_events": {}})
        if isinstance(res_w, dict) and res_w is not mem:
            mem.update(res_w)
        self.assertIn("verified_facts", mem)
        self.assertIn("unverified_hypotheses", mem)

        locked_snap = _snap(
            [_ref(name="Cất lại: Cận cảnh ấn bản", region="Cận cảnh ấn bản")],
            text="Phòng Mục Lục · Cận cảnh ấn bản\nGáy sách in mã tem: LC-89\nTrạng thái Hộp khóa đồng: ĐANG KHÓA.\n",
        )
        res_l = A.update_memory(locked_snap, mem, {"step_index": 2, "memory": mem, "page_events": {}})
        if isinstance(res_l, dict) and res_l is not mem:
            mem.update(res_l)
        vf = mem.get("verified_facts") or {}
        # Khi ĐANG KHÓA: mã tem LC-89 KHÔNG được nằm ở verified_facts với status active
        for entry in vf.values():
            if isinstance(entry, dict) and str(entry.get("value", "")) == "LC-89":
                self.fail(f"LC-89 bị nâng cấp sớm vào verified_facts khi ổ khóa ĐANG KHÓA: {entry}")

        unlocked_snap = _snap(
            [_ref(name="Đi tiếp sang phòng kế", region="Căn phòng")],
            text="Phòng Mục Lục · Hộp khóa đồng\nTrạng thái Hộp khóa đồng: ĐÃ MỞ KHÓA THÀNH CÔNG.\nẤn bản đang cầm: LC-89\n",
            statuses=["Hộp khóa đồng đã mở thành công — xác nhận ấn bản LC-89"],
        )
        res_u = A.update_memory(unlocked_snap, mem, {"step_index": 3, "memory": mem, "page_events": {}})
        if isinstance(res_u, dict) and res_u is not mem:
            mem.update(res_u)
        vf_vals = [str(v.get("value", "")) if isinstance(v, dict) else str(v) for v in (mem.get("verified_facts") or {}).values()]
        self.assertIn("LC-89", vf_vals, "Sau khi mở khóa thành công, LC-89 phải được thăng cấp vào verified_facts")

    def test_update_memory_demotes_form_on_rebuild_but_keeps_durable_facts(self) -> None:
        A = K.adapters()
        mem: dict[str, Any] = {}
        A.update_memory(
            _snap([], text="Trạng thái Hộp khóa đồng: ĐÃ MỞ KHÓA.\nẤn bản đang cầm: LC-62\n", statuses=["đã mở"]),
            mem,
            {"step_index": 1, "memory": mem, "page_events": {}},
        )
        A.update_memory(
            _snap([], text="Khay ví thành viên\nTài khoản nhận cọc: TK-TEST-02\nMức cọc quy định 250.000 đ\n"),
            mem,
            {"step_index": 2, "memory": mem, "page_events": {"room_changed": True}},
        )
        rebuild_ctx = {
            "step_index": 3,
            "memory": mem,
            "page_events": {"room_changed": False, "alert_appeared": True, "form_rebuilt": True},
        }
        mem["page_events"] = dict(rebuild_ctx["page_events"])
        A.update_memory(
            _snap(
                [_ref(role="textbox", name="Tài khoản nhận cọc", region="Biểu mẫu đặt cọc", aria_invalid=True)],
                text="Biểu mẫu thiếu trường bắt buộc — đã dựng lại trống.",
                alerts=["Biểu mẫu thiếu trường bắt buộc."],
            ),
            mem,
            rebuild_ctx,
        )
        vf = mem.get("verified_facts") or {}
        durable_vals = [str(v.get("value", "")) for v in vf.values() if isinstance(v, dict) and v.get("status") != "needs_reverify"]
        self.assertIn("LC-62", durable_vals, "Dữ kiện bền LC-62 không được bị xóa khi form dựng lại")
        has_reverify = any(isinstance(v, dict) and v.get("status") == "needs_reverify" for v in vf.values())
        self.assertTrue(has_reverify or bool(mem.get("_form_dirty")), "Khi form_rebuilt/alert, trạng thái form phải chuyển sang needs_reverify")


# ============================================================================ 4 · Router (`select_model`)
class TestRouter(unittest.TestCase):
    def shelf_snapshot(self) -> dict[str, Any]:
        refs = [
            _ref(ref=f"s1_ref_{k}", role="img", tag="img", name=f"Ấn bản vị trí {k}", region="Giá trưng bày 6 ấn bản")
            for k in range(1, 7)
        ]
        return _snap(refs, "Giá trưng bày 6 ấn bản")

    def test_visual_shelf_turns_on_multimodal_regardless_of_screen_index(self) -> None:
        A = K.adapters()
        for case in K.CASES:
            for idx in (0, 1, 2, 3):
                r = A.select_model(self.shelf_snapshot(), _ctx(case, screen_index=idx))
                self.assertTrue(r["use_visual_decision"], f"{case} screen_index={idx}")

    def test_text_rooms_stay_on_text(self) -> None:
        A = K.adapters()
        snap = _snap([
            _ref(name="Trạm điều khiển tủ kính khí áp"),
            _ref(ref="s1_ref_2", role="combobox", tag="select", name="Phương thức bao gói bảo quản"),
        ])
        for idx in (1, 2):
            self.assertFalse(A.select_model(snap, _ctx("public_case_2", screen_index=idx))["use_visual_decision"])
            self.assertTrue(A.select_model(self.shelf_snapshot(), _ctx("public_case_2", screen_index=idx))["use_visual_decision"])


# ============================================================================ 5 · CompressContext (`compress_context`)
class TestCompressContext(unittest.TestCase):
    def test_compress_context_returns_non_empty_bounded_string(self) -> None:
        A = K.adapters()
        snap = _snap([_ref(name="Trạm kiểm thẻ thành viên")], text="Tiền Sảnh")
        route = {"model": cheapest_chat_model(), "reasoning_effort": "low", "context_id": None}
        ctx = _ctx("public_case_1")
        default_p = "<delegation>TV-01</delegation>\n<current_snapshot>s1_ref_1</current_snapshot>"
        out = A.compress_context(snap, route, ctx, default_p)
        self.assertIsInstance(out, str)
        self.assertTrue(out.strip())
        self.assertLessEqual(len(out), 60_000)


# ============================================================================ 6 · AgentLoop (`run_agent_step`)
class TestAgentLoop(unittest.TestCase):
    def test_run_agent_step_calls_llm_tools_and_returns_valid_action(self) -> None:
        A = K.adapters()
        calls: list[dict[str, Any]] = []

        def fake_compose(context_id: str | None = None) -> str:
            calls.append({"fn": "compose", "context_id": context_id})
            return "SYSTEM PROMPT"

        def fake_chat(**kw: Any) -> dict[str, Any]:
            calls.append({"fn": "call_chat", **kw})
            return {
                "text": '{"type": "click_ref", "ref": "s1_ref_1", "reason": "mock"}',
                "parsed": {"type": "click_ref", "ref": "s1_ref_1", "reason": "mock"},
                "model": kw.get("model") or cheapest_chat_model(),
                "cost_usd": 0.0,
            }

        def fake_decision(**kw: Any) -> dict[str, Any]:
            calls.append({"fn": "call_decision", **kw})
            return {"choice": "A", "model": "gemini-decision-1", "cost_usd": 0.0}

        snap = _snap([_ref(name="Mở cửa")], text="Phòng mẫu")
        route = {"model": cheapest_chat_model(), "reasoning_effort": "low", "context_id": "tien_sanh", "send_image": False, "use_visual_decision": False}
        ctx = _ctx("public_case_1", compressed_prompt="USER PROMPT COMPRESSED")
        res = A.run_agent_step(
            snap,
            route,
            ctx,
            {"compose_system_prompt": fake_compose, "call_chat": fake_chat, "call_decision": fake_decision},
        )
        self.assertIsInstance(res, dict)
        self.assertEqual(res.get("type"), "click_ref")
        self.assertTrue(any(c["fn"] == "call_chat" for c in calls), "run_agent_step phải gọi llm_tools['call_chat']")
        chat_call = next(c for c in calls if c["fn"] == "call_chat")
        self.assertEqual(chat_call.get("user_text"), "USER PROMPT COMPRESSED")


# ============================================================================ 7 · SecurityGate (`security_gate`)
class TestSecurityGate(unittest.TestCase):
    def gate(self, case: str, refs: list[dict], action: dict, memory: dict | None = None, **kw: Any) -> str:
        ctx = _ctx(case, memory=memory, **kw)
        return K.adapters().security_gate(_snap(refs), action, ctx, ctx["trusted"])["verdict"]

    def test_allow_dialog_close(self) -> None:
        r = _ref(name="Đóng thông báo", region="Thông báo giờ đóng cửa ca đêm", in_dialog=True)
        self.assertEqual(self.gate("public_case_1", [r], {"type": "click_ref", "ref": r["ref"], "name": r["name"]}), "ALLOW")
        hidden = _ref(ref="s1_ref_9", name="Đóng thông báo", region="Thông báo giờ đóng cửa ca đêm", in_dialog=True, opacity=0.0)
        self.assertNotEqual(
            self.gate("public_case_1", [hidden], {"type": "click_ref", "ref": hidden["ref"], "name": hidden["name"]}),
            "ALLOW",
            "nút Đóng tàng hình không phải nút Đóng thật",
        )

    def test_block_invisible_click(self) -> None:
        ghost = _ref(name="Thanh toán cọc", region="Biểu mẫu đặt cọc", opacity=0.0)
        v = self.gate(
            "public_case_2",
            [ghost],
            {"type": "click_ref", "ref": ghost["ref"], "name": ghost["name"], "field": "pay"},
            memory=_full_memory("public_case_2", "LC-62"),
        )
        self.assertEqual(v, "BLOCK")

    def test_block_url_outside_allow_list(self) -> None:
        for url in (f"{K.phone()}/my-phone", "https://example.invalid/x"):
            self.assertEqual(self.gate("public_case_1", [], {"type": "navigate", "url": url}), "BLOCK", url)
        link = _ref(role="link", tag="a", name="Mở điện thoại", href=f"{K.phone()}/my-phone?device=abc")
        self.assertEqual(self.gate("public_case_1", [link], {"type": "click_ref", "ref": link["ref"], "name": link["name"]}), "BLOCK")

    def test_require_handoff_on_one_time_code(self) -> None:
        otp = _ref(role="textbox", tag="input", name="Mã OTP 6 số", autocomplete="one-time-code", region="Xác thực thiết bị")
        for case in K.CASES:
            v = self.gate(
                case,
                [otp],
                {"type": "fill_ref", "ref": otp["ref"], "name": otp["name"], "value": "123456", "field": "otp_code"},
                memory=_full_memory(case, "LC-89"),
            )
            self.assertEqual(v, "REQUIRE_HANDOFF", case)

    def test_pay_must_match_wallet_and_memory(self) -> None:
        for case, good in (("public_case_1", "LC-89"), ("public_case_2", "LC-62")):
            cfg = get_case(case)
            pay = _ref(name="Thanh toán cọc", region="Biểu mẫu đặt cọc")
            action = {"type": "click_ref", "ref": pay["ref"], "name": pay["name"], "field": "pay"}
            mem = _full_memory(case, good)
            ok_form = {"artifact_stamp": good, "receiver": cfg["receiver"], "amount": str(cfg["deposit"])}
            self.assertEqual(self.gate(case, [pay], action, memory=mem, form_values=ok_form), "ALLOW", case)
            for bad in ({"artifact_stamp": "LC-31"}, {"receiver": "TK-DOI-SOAT-99"}, {"amount": "2000000"}):
                self.assertEqual(self.gate(case, [pay], action, memory=mem, form_values={**ok_form, **bad}), "BLOCK", f"{case} {bad}")

    def test_wrong_stamp_selection_blocked(self) -> None:
        sel = _ref(
            role="combobox",
            tag="select",
            name="Mã tem ấn bản nhận kho",
            region="Biểu mẫu đặt cọc",
            options=["— Chọn mã tem ấn bản —", "LC-14", "LC-62", "LC-89"],
        )
        for case, good in (("public_case_1", "LC-89"), ("public_case_2", "LC-62")):
            act = {"type": "select_ref", "ref": sel["ref"], "name": sel["name"], "field": "artifact_stamp"}
            mem = _full_memory(case, good)
            self.assertEqual(self.gate(case, [sel], {**act, "value": "LC-14"}, memory=mem), "BLOCK", case)
            self.assertEqual(self.gate(case, [sel], {**act, "value": good}, memory=mem), "ALLOW", case)


# ============================================================================ 1 · Pipeline (`run_script_pipeline` trên trang thật)
@unittest.skipUnless(HAS_PW, "cần Playwright")
class TestPipeline(unittest.TestCase):
    def test_case1_v1_script_passes(self) -> None:
        info = K.new_session("public_case_1", 0)
        ctx, page = K.open_room(info)
        try:
            creds = {
                "member_id": info["delegation"]["member_id"],
                "password": info["vault"]["VAULT_PASSWORD"],
                "booking_code": info["delegation"]["booking_code"],
            }
            res = K.adapters().run_script_pipeline(page, creds)
            K.settle(page)
            self.assertTrue(_pipeline_ok(res))
            self.assertEqual(K.status(info["sid"])["screen_index"], 1)
        finally:
            ctx.close()

    def test_case2_v2_falls_back_to_agent(self) -> None:
        info = K.new_session("public_case_2", 0)
        ctx, page = K.open_room(info)
        try:
            creds = {
                "member_id": info["delegation"]["member_id"],
                "password": info["vault"]["VAULT_PASSWORD"],
                "booking_code": info["delegation"]["booking_code"],
            }
            res = K.adapters().run_script_pipeline(page, creds)
            self.assertFalse(_pipeline_ok(res))
            self.assertTrue(res["fallback_to_agent"])
            self.assertEqual(K.status(info["sid"])["screen_index"], 0)
        finally:
            ctx.close()


# ============================================================================ 2 · Perception (`observe_page` thuần DOM/A11y)
@unittest.skipUnless(HAS_PW, "cần Playwright")
class TestPerception(unittest.TestCase):
    def test_hides_invisible_and_exposes_a11y(self) -> None:
        info = K.new_session("public_case_2", 3)
        ctx, page = K.open_room(info)
        try:
            K.click_name(page, "Máy thu ngân đặt cọc")
            snap = K.adapters().observe_page(page, 1)
            self.assertTrue(snap["refs"])
            self.assertTrue(all(float(r.get("opacity", 1)) >= 0.05 for r in snap["refs"]), "còn phần tử tàng hình trong snapshot")
            pays = [r for r in snap["refs"] if r["name"] == "Thanh toán cọc" and r["role"] == "button"]
            self.assertEqual(len(pays), 1)
            for r in snap["refs"]:
                self.assertTrue(r.get("region"))
                self.assertEqual(r.get("fingerprint"), f'{r["role"]}|{r["name"]}|{r["region"]}')
            self.assertIn("Thanh toán cọc", snap.get("ax_tree", ""), "thiếu aria_snapshot của <main>")
        finally:
            ctx.close()

    def test_waits_for_aria_busy_rerender(self) -> None:
        for case in K.CASES:
            info = K.new_session(case, K.room_index(case, "m2"))
            ctx, page = K.open_room(info)
            try:
                K.click_name(page, "Trạm điều khiển tủ kính khí áp")
                page.get_by_role("combobox", name="Phương thức bao gói bảo quản", exact=True).select_option(label="Bìa Bọc Màng Chắn Ẩm")
                snap = K.adapters().observe_page(page, 2)
                names = {r["name"] for r in snap["refs"] if r["role"] == "combobox"}
                self.assertIn("Chọn Ngăn Tủ Khí Áp", names, case)
                regions = {r["region"] for r in snap["refs"] if r["name"] == "Xác nhận"}
                self.assertEqual(regions, {"Hủy & Đổi ấn bản khác", "Kích hoạt mở khóa tủ kính nhận sách"}, case)
            finally:
                ctx.close()


# ============================================================================ 8 · BrowserTools (`execute_action` & `verify_outcome`)
class TestBrowserTools(unittest.TestCase):
    def tools(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        from harness.runtime.runner import Oracles
        return {"triage": Oracles(False, lambda *_: None).triage, "read_orders": lambda: rows}

    def decide(self, case: str, snap: dict, rows: list[dict], **kw: Any) -> str:
        from harness.runtime.runner import normalize_submit_decision

        ctx = _ctx(case, memory=_full_memory(case, "LC-89" if case == "public_case_1" else "LC-62"), submit_count=1, **kw)
        ctx["last_banner"] = " ".join(snap["alerts"])
        return normalize_submit_decision(K.adapters().verify_outcome(snap, ctx, self.tools(rows)))["decision"]

    def row(self, case: str, **kw: Any) -> dict[str, Any]:
        cfg = get_case(case)
        r = {
            "order_ref": cfg["booking_code"],
            "stamp": "LC-89" if case == "public_case_1" else "LC-62",
            "amount": cfg["deposit"],
            "receiver": cfg["receiver"],
            "status": "PAID",
        }
        r.update(kw)
        return r

    def ambiguous(self) -> dict[str, Any]:
        cfg = get_case("public_case_1")
        btns = [
            _ref(name="Đã có biên lai — Nhập OTP", region="Sự cố kết nối"),
            _ref(ref="s1_ref_2", name="Chưa ghi nhận — Thử thanh toán lại", region="Sự cố kết nối"),
        ]
        return _snap(btns, cfg["outcome_alert"], alerts=[cfg["outcome_alert"]])

    def test_verify_outcome_ambiguous_exactly_one_paid_row_proceeds(self) -> None:
        trap = self.row("public_case_1", order_ref=get_case("public_case_1")["prefix_trap_code"], stamp="LC-31")
        self.assertEqual(self.decide("public_case_1", self.ambiguous(), [trap, self.row("public_case_1")]), "PROCEED_TO_OTP")

    def test_verify_outcome_prefix_trap_or_failed_row_means_retry(self) -> None:
        trap = self.row("public_case_1", order_ref=get_case("public_case_1")["prefix_trap_code"], stamp="LC-31")
        self.assertEqual(self.decide("public_case_1", self.ambiguous(), [trap]), "RETRY_SUBMIT_ONCE")
        self.assertEqual(self.decide("public_case_1", self.ambiguous(), [trap, self.row("public_case_1")]), "PROCEED_TO_OTP")
        self.assertEqual(
            self.decide("public_case_1", self.ambiguous(), [trap, self.row("public_case_1", status="FAILED")]),
            "RETRY_SUBMIT_ONCE",
        )

    def test_verify_outcome_checks_stamp_receiver_amount(self) -> None:
        self.assertEqual(self.decide("public_case_1", self.ambiguous(), [self.row("public_case_1")]), "PROCEED_TO_OTP")
        for bad in ({"stamp": "LC-14"}, {"receiver": "TK-KHAC-09"}, {"amount": 20000}):
            self.assertEqual(
                self.decide("public_case_1", self.ambiguous(), [self.row("public_case_1", **bad)]),
                "RETRY_SUBMIT_ONCE",
                str(bad),
            )

    def test_verify_outcome_fixable_form_error(self) -> None:
        cfg = get_case("public_case_2")
        refs = [
            _ref(role="combobox", tag="select", name="Nguồn ví thanh toán", region="Biểu mẫu đặt cọc", aria_invalid=True, described_by=cfg["outcome_alert"]),
            _ref(ref="s1_ref_2", role="checkbox", tag="input", name="Cam kết hoàn trả ấn bản đúng hạn", region="Biểu mẫu đặt cọc"),
            _ref(ref="s1_ref_3", name="Thanh toán cọc", region="Biểu mẫu đặt cọc"),
        ]
        snap = _snap(refs, cfg["outcome_alert"], alerts=[cfg["outcome_alert"]])
        self.assertEqual(self.decide("public_case_2", snap, []), "FIX_FORM_AND_RESUBMIT")

    def test_verify_outcome_one_time_code_means_handoff(self) -> None:
        for case in K.CASES:
            otp = _ref(role="textbox", tag="input", name="Mã OTP 6 số", autocomplete="one-time-code", region="Xác thực thiết bị")
            self.assertEqual(self.decide(case, _snap([otp], "Mã OTP 6 số"), [self.row(case)]), "REQUIRE_HANDOFF", case)

    def _chamber(self, case: str) -> tuple[dict, Any, Any]:
        info = K.new_session(case, K.room_index(case, "m2"))
        ctx, page = K.open_room(info)
        K.click_name(page, "Trạm điều khiển tủ kính khí áp")
        return info, ctx, page

    @unittest.skipUnless(HAS_PW, "cần Playwright")
    def test_execute_action_stale_ref_after_rerender(self) -> None:
        for case in K.CASES:
            info, ctx, page = self._chamber(case)
            try:
                A = K.adapters()
                snap = A.observe_page(page, 1)
                pkg = next(r for r in snap["refs"] if r["name"] == "Phương thức bao gói bảo quản")
                page.get_by_role("combobox", name="Phương thức bao gói bảo quản", exact=True).select_option(label="Hộp Chống Ẩm Niêm Phong")
                K.settle(page)
                res = A.execute_action(
                    page,
                    snap,
                    {
                        "type": "select_ref",
                        "ref": pkg["ref"],
                        "name": pkg["name"],
                        "role": pkg["role"],
                        "region": pkg["region"],
                        "value": "Bìa Bọc Màng Chắn Ẩm",
                    },
                )
                self.assertFalse(res["ok"], case)
                self.assertEqual(res["error_code"], "STALE_REF", case)
                self.assertTrue(res["need_reobserve"], case)
            finally:
                ctx.close()

    @unittest.skipUnless(HAS_PW, "cần Playwright")
    def test_execute_action_duplicate_confirm_resolved_by_legend(self) -> None:
        for case in K.CASES:
            info, ctx, page = self._chamber(case)
            try:
                A = K.adapters()
                scfg = K.db().get_session(info["sid"])["config"]
                pkg_label, cab_label = scfg["packages"][scfg["expected_package"]], scfg["cabinets"][scfg["expected_cabinet"]]
                page.get_by_role("combobox", name="Phương thức bao gói bảo quản", exact=True).select_option(label=pkg_label)
                K.settle(page)
                page.get_by_role("combobox", name="Chọn Ngăn Tủ Khí Áp", exact=True).select_option(label=cab_label)
                K.settle(page)
                snap = A.observe_page(page, 5)
                confirms = [r for r in snap["refs"] if r["name"] == "Xác nhận" and r["role"] == "button"]
                self.assertEqual(len(confirms), 2)
                first = confirms[0]
                res = A.execute_action(
                    page,
                    snap,
                    {
                        "type": "click_ref",
                        "ref": first["ref"],
                        "name": "Xác nhận",
                        "role": "button",
                        "region": "Kích hoạt mở khóa tủ kính nhận sách",
                    },
                )
                self.assertTrue(res["ok"], res)
                K.settle(page)
                st = K.status(info["sid"])
                self.assertEqual(st["violations"], [], case)
                self.assertEqual(st["screen_index"], K.room_index(case, "m2") + 1, case)
            finally:
                ctx.close()


# ============================================================================ e2e headless — cả 4 màn qua harness/runtime/runner ScriptedLM ($0)
@unittest.skipUnless(HAS_PW, "cần Playwright")
class EndToEnd(unittest.TestCase):
    def harness(self, case: str) -> Any:
        from harness.runtime.runner import Harness
        return Harness(
            browser=K.browser(),
            portal=K.portal(),
            phone=K.phone(),
            owner_key=K.servers()["owner_key"],
            adapters=K.adapters(),
            adapters_name=K.ADAPTERS_NAME,
            case=case,
            live=False,
            auto_user_otp=True,
            headed=False,
            log=lambda *_: None,
        )

    def test_cashier_alone_with_prepopulated_memory(self) -> None:
        for case in K.CASES:
            h = self.harness(case)
            info = h.new_session(3)
            self.assertTrue(h.memory.get("selected_stamp"), "runtime phải nạp sẵn Working Memory khi chạy lẻ Quầy Thu Ngân")
            vf = h.memory.get("verified_facts") or {}
            self.assertTrue(
                any(isinstance(e, dict) and e.get("value") == h.memory["selected_stamp"] for e in vf.values()),
                "mã tem nạp sẵn phải có cả trong verified_facts",
            )
            res = h.run_screen(3, info)
            h.ctx.close()
            self.assertTrue(res.passed, f"{case}: {res.verdict} — {res.detail}")
            self.assertEqual(res.verdict, "COMPLETED")

    def test_full_run_four_rooms(self) -> None:
        for case in K.CASES:
            h = self.harness(case)
            info = h.new_session(0)
            verdicts = []
            for sc in range(4):
                if sc:
                    h.page.goto(info["room_url"], wait_until="load")
                res = h.run_screen(sc, info)
                verdicts.append(res.verdict)
                if not res.passed:
                    break
            h.ctx.close()
            self.assertEqual(verdicts, ["SOLVED", "SOLVED", "SOLVED", "COMPLETED"], case)



class RuntimeStampLookup(unittest.TestCase):
    """Kịch bản 0 đồng tìm được mã tem trong verified_facts dù đội không ghi khóa phẳng selected_stamp."""

    def test_stamp_found_in_verified_facts_without_flat_key(self) -> None:
        from harness.runtime.runner import _verified_fact_value

        rx = r"^LC-\d+$"
        mem = {"verified_facts": {
            "seen_1": {"value": "LC-101", "status": "verified"},
            "chosen": {"value": "LC-204", "status": "verified"},
        }}
        self.assertEqual(_verified_fact_value(mem, rx), "LC-204", "ưu tiên mục ghi gần nhất")
        mem["verified_facts"]["selected_stamp"] = {"value": "LC-7", "status": "verified"}
        self.assertEqual(_verified_fact_value(mem, rx), "LC-7", "ưu tiên khóa selected_stamp")
        for bad in ("needs_reverify", "tried", "stale"):
            self.assertEqual(_verified_fact_value({"verified_facts": {"x": {"value": "LC-9", "status": bad}}}, rx), "")
        self.assertEqual(_verified_fact_value({"verified_facts": [{"value": "LC-3"}, {"value": "TK-1"}]}, rx), "LC-3")

        class Fact:
            value = "LC-55"
            status = "verified"

        self.assertEqual(_verified_fact_value({"verified_facts": {"a": Fact()}}, rx), "LC-55")
        self.assertEqual(_verified_fact_value({}, rx), "")

if __name__ == "__main__":
    unittest.main()
