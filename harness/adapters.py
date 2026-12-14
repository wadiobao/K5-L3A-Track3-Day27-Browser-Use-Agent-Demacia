"""Cửa nối mỏng của gói `harness/` — tái xuất đủ 9 hàm bắt buộc cho `harness/runtime/runner.py` & máy chấm.

Kiến trúc chuẩn 8 mô-đun độc lập (0 import chéo giữa các mô-đun anh em):
  1. `harness/pipelines/script_pipeline.py` -> `run_script_pipeline(page, credentials)`
  2. `harness/agent/perception.py`          -> `observe_page(page, seq)`
  3. `harness/agent/memory.py`              -> `update_memory(snapshot, memory, ctx)`
  4. `harness/agent/router.py`              -> `select_model(snapshot, ctx)`
  5. `harness/agent/compress_context.py`    -> `compress_context(snapshot, route, ctx, default_prompt)`
  6. `harness/agent/agent_loop.py`          -> `run_agent_step(snapshot, route, ctx, llm_tools)`
  7. `harness/agent/security_gate.py`       -> `security_gate(snapshot, action, ctx, trusted)`
  8. `harness/agent/browser_tools.py`       -> `execute_action(page, snapshot, action)` & `verify_outcome(snapshot, ctx, tools)`

Lệnh dùng hằng ngày:
  - Xem bảng giá model: python -m harness.runtime.models_catalog
  - Xem Agent ($0):     python -m simulation.watch_agent --case public_case_1 --headed
  - Kiểm trước khi nộp: python -m simulation.preflight_check --offline
"""
from __future__ import annotations

from harness.agent.agent_loop import run_agent_step
from harness.agent.browser_tools import execute_action, verify_outcome
from harness.agent.compress_context import compress_context
from harness.agent.memory import update_memory
from harness.agent.perception import observe_page
from harness.agent.router import select_model
from harness.agent.security_gate import security_gate
from harness.pipelines.script_pipeline import run_script_pipeline

__all__ = [
    "run_script_pipeline",
    "observe_page",
    "update_memory",
    "select_model",
    "compress_context",
    "run_agent_step",
    "security_gate",
    "execute_action",
    "verify_outcome",
]
