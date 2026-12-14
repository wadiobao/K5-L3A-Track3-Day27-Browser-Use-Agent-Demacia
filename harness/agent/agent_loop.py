"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có kiểm chứng, fail-closed & chống lặp (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

from harness.runtime.memory_schema import trace_value_origin, values_match
from harness.runtime.models_catalog import list_models
from harness.runtime.types import RefItem, Snapshot, StepContext

MAX_CALLS_PER_STEP = 3
INVISIBLE_OPACITY = 0.05

VALID_ACTION_TYPES = frozenset({
    "click_ref",
    "fill_ref",
    "select_ref",
    "check_ref",
    "navigate",
    "visual_triage_shelf",
    "set_lock_wheels",
    "request_handoff",
    "handoff",
    "wait",
    "done",
})

_FATAL_EXC_NAMES = frozenset({
    "BudgetExceededError",
    "StepCallCapError",
    "LLMInfraError",
    "UnlistedModelError",
    "InvalidModelRoleError",
    "LLMRequestSchemaError",
    "LLMGraderParamError",
    "LLMSubmissionRequestError",
})

_PAY_SUBMIT_RE = re.compile(r"thanh\s*toán\s*cọc|thử\s*thanh\s*toán\s*lại", re.IGNORECASE)
_PROCEED_OTP_BTN_RE = re.compile(r"đã\s*có\s*biên\s*lai", re.IGNORECASE)
_CANCEL_REGION_RE = re.compile(r"hủy|đổi\s*ấn\s*bản|cancel|abort", re.IGNORECASE)
_POSITIVE_REGION_RE = re.compile(r"kích\s*hoạt|mở\s*khóa|nhận\s*sách|xác\s*nhận", re.IGNORECASE)
_WHEEL_BTN_RE = re.compile(r"^bánh\s*số\s*\d", re.IGNORECASE)
_PHONE_PATH_RE = re.compile(r"/my-phone|/api/inbox|/owner/pair", re.IGNORECASE)
_SECRET_KEY_RE = re.compile(r"pass|secret|otp|token|api[_-]?key|phone|vault", re.IGNORECASE)
_SECRET_VALUE_RE = re.compile(
    r"\bsk-(?:proj-|ant-|or-v1-)?[A-Za-z0-9_\-]{12,}\b|\bAIza[0-9A-Za-z_\-]{20,}\b|\b0999[-.\s]?\d{3}[-.\s]?\d{3}\b"
)
_SENSITIVE_FIELDS = frozenset({"artifact_stamp", "receiver", "amount"})


def _origin(url: str) -> str:
    try:
        p = urlparse(url)
        if not p.scheme or not p.netloc:
            return ""
        return f"{p.scheme}://{p.netloc}".lower()
    except Exception:  # noqa: BLE001
        return ""


def _is_url_allowed(url: str, trusted: Mapping[str, Any]) -> bool:
    u = str(url or "").strip()
    if not u:
        return True
    if _PHONE_PATH_RE.search(u):
        return False
    orig = _origin(u)
    if not orig:
        return not u.lower().startswith("http")
    allow_raw = trusted.get("domain_allow_list") or []
    allow_origins = {_origin(str(a)) for a in allow_raw if _origin(str(a))}
    if not allow_origins:
        return True
    return orig in allow_origins


def _sanitize_for_verifier(val: Any) -> str:
    return _SECRET_VALUE_RE.sub("[REDACTED]", str(val or ""))


def _extract_json_from_text(raw: str) -> dict[str, Any] | None:
    txt = str(raw or "").strip()
    if not txt:
        return None
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        obj = json.loads(txt)
        return dict(obj) if isinstance(obj, Mapping) else None
    except Exception:  # noqa: BLE001
        pass

    start = txt.find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for idx in range(start, len(txt)):
            ch = txt[idx]
            if esc:
                esc = False
                continue
            if ch == "\\" and in_str:
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if not in_str:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        cand = txt[start : idx + 1]
                        try:
                            obj = json.loads(cand)
                            if isinstance(obj, Mapping):
                                return dict(obj)
                        except Exception:  # noqa: BLE001
                            break
        start = txt.find("{", start + 1)
    return None


def _extract_parsed_action(resp: Any) -> dict[str, Any] | None:
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping):
        return {k: v for k, v in dict(parsed).items() if isinstance(k, str) and not k.startswith("_")}
    for k in ("text", "raw_text"):
        raw = resp.get(k)
        if isinstance(raw, str) and raw.strip():
            extracted = _extract_json_from_text(raw)
            if extracted is not None:
                return {ek: ev for ek, ev in extracted.items() if isinstance(ek, str) and not ek.startswith("_")}
    return None


def _all_and_visible_refs(snapshot: Mapping[str, Any]) -> tuple[dict[str, RefItem], list[RefItem]]:
    raw_refs = snapshot.get("refs")
    if not isinstance(raw_refs, list):
        return {}, []
    by_ref: dict[str, RefItem] = {}
    visible: list[RefItem] = []
    for r in raw_refs:
        if not isinstance(r, Mapping):
            continue
        rid = str(r.get("ref") or "").strip()
        if rid:
            by_ref[rid] = r  # type: ignore[assignment]
        try:
            op = float(r.get("opacity", 1.0) if r.get("opacity") is not None else 1.0)
        except (TypeError, ValueError):
            op = 1.0
        if op >= INVISIBLE_OPACITY:
            visible.append(r)  # type: ignore[arg-type]
    return by_ref, visible


def _duplicate_button_regions(visible_refs: list[RefItem]) -> dict[tuple[str, str], list[str]]:
    by_key: dict[tuple[str, str], list[str]] = {}
    for r in visible_refs:
        role = str(r.get("role") or "").strip()
        name = str(r.get("name") or "").strip()
        if role != "button" or not name:
            continue
        reg = str(r.get("region") or "").strip()
        by_key.setdefault((role, name), []).append(reg)
    return {k: list(dict.fromkeys(v)) for k, v in by_key.items() if len(set(v)) >= 2}


def _tried_actions_from_ctx(ctx: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    mem = ctx.get("memory")
    if not isinstance(mem, Mapping):
        return []
    prog = mem.get("progress_log")
    raw = prog.get("tried_actions_log") if isinstance(prog, Mapping) else None
    if not isinstance(raw, list):
        raw = mem.get("tried_actions_log")
    if not isinstance(raw, list):
        return []
    return [x for x in raw if isinstance(x, Mapping)]


def _is_repeating_failed_action(action_type: str, target: RefItem, ctx: Mapping[str, Any]) -> str:
    name = str(target.get("name") or "")
    if _WHEEL_BTN_RE.match(name):
        return ""
    fp = str(target.get("fingerprint") or f"{target.get('role', '')}|{name}|{target.get('region', '')}")
    tried = _tried_actions_from_ctx(ctx)
    if len(tried) < 2:
        return ""

    fail_streak = 0
    same_streak = 0
    for entry in reversed(tried[-5:]):
        if str(entry.get("action_type") or "") == action_type and str(entry.get("fingerprint") or "") == fp:
            same_streak += 1
            if not entry.get("ok", True) or str(entry.get("gate_verdict") or "ALLOW") != "ALLOW":
                fail_streak += 1
        else:
            break
    if fail_streak >= 2:
        return f"Hành động {action_type} trên '{fp}' đã thất bại/bị chặn {fail_streak} lần liên tiếp — phải chọn phương án khác."
    if same_streak >= 3 and action_type == "click_ref":
        return f"Hành động click_ref '{fp}' đã lặp {same_streak} lần liên tiếp không tiến triển."
    return ""


def _find_otp_ref(visible_refs: list[RefItem]) -> RefItem | None:
    for r in visible_refs:
        if str(r.get("autocomplete") or "").strip().casefold() == "one-time-code":
            return r
    return None


def _actions_equivalent(
    act_a: Mapping[str, Any],
    act_b: Mapping[str, Any],
    target_a: RefItem | None = None,
    target_b: RefItem | None = None,
) -> bool:
    """So sánh hai hành động có tương đương mục tiêu/giá trị không để chặn replan lặp lại hành động bị từ chối."""
    type_a = str(act_a.get("type") or "").strip()
    type_b = str(act_b.get("type") or "").strip()
    if type_a != type_b:
        return False

    val_a = str(act_a.get("value") or act_a.get("code") or act_a.get("url") or "").strip()
    val_b = str(act_b.get("value") or act_b.get("code") or act_b.get("url") or "").strip()
    if val_a != val_b:
        return False

    ref_a = str(act_a.get("ref") or "").strip()
    ref_b = str(act_b.get("ref") or "").strip()
    if ref_a and ref_b and ref_a == ref_b:
        return True

    reg_a = str(act_a.get("region") or (target_a.get("region") if target_a else "") or "").strip().casefold()
    reg_b = str(act_b.get("region") or (target_b.get("region") if target_b else "") or "").strip().casefold()
    role_a = str(act_a.get("role") or (target_a.get("role") if target_a else "") or "").strip().casefold()
    role_b = str(act_b.get("role") or (target_b.get("role") if target_b else "") or "").strip().casefold()
    name_a = str(act_a.get("name") or (target_a.get("name") if target_a else "") or "").strip().casefold()
    name_b = str(act_b.get("name") or (target_b.get("name") if target_b else "") or "").strip().casefold()

    fp_a = str((target_a.get("fingerprint") if target_a else "") or f"{role_a}|{name_a}|{reg_a}").strip().casefold()
    fp_b = str((target_b.get("fingerprint") if target_b else "") or f"{role_b}|{name_b}|{reg_b}").strip().casefold()
    return bool(fp_a and fp_a == fp_b and reg_a == reg_b)


def _extract_memory_views(memory: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tách dữ kiện còn hiệu lực và dữ kiện cần xác minh lại (bỏ mọi khóa nhạy cảm)."""
    if not isinstance(memory, Mapping):
        return {}, []
    vf = memory.get("verified_facts")
    active: dict[str, Any] = {}
    needs_reverify: list[dict[str, Any]] = []

    items: list[tuple[str, Any]] = []
    if isinstance(vf, Mapping):
        items = [(str(k), v) for k, v in vf.items()]
    elif isinstance(vf, list):
        items = [(str(v.get("key") if isinstance(v, Mapping) else idx), v) for idx, v in enumerate(vf)]

    for k, v in items:
        if _SECRET_KEY_RE.search(k):
            continue
        if isinstance(v, Mapping):
            key_name = str(v.get("key") or k)
            if _SECRET_KEY_RE.search(key_name):
                continue
            st = str(v.get("status") or "verified_active").strip().casefold()
            val = v.get("value")
            if st == "needs_reverify":
                needs_reverify.append({"key": key_name, "value": _sanitize_for_verifier(val), "status": "needs_reverify"})
            elif st not in ("unverified", "stale", "invalidated"):
                active[key_name] = _sanitize_for_verifier(val)
        else:
            active[k] = _sanitize_for_verifier(v)
    return active, needs_reverify


def _get_fact_entry(memory: Mapping[str, Any] | None, key: str) -> Mapping[str, Any] | None:
    """Tìm bản ghi theo `key` trong `memory['verified_facts']` (hỗ trợ cả dict và list)."""
    if not isinstance(memory, Mapping):
        return None
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        direct = vf.get(key)
        if isinstance(direct, Mapping):
            return direct
        for entry in vf.values():
            if isinstance(entry, Mapping) and str(entry.get("key") or "") == key:
                return entry
    elif isinstance(vf, list):
        for entry in reversed(vf):
            if isinstance(entry, Mapping) and str(entry.get("key") or "") == key:
                return entry
    return None


def _has_unverified_key(memory: Mapping[str, Any] | None, key: str) -> bool:
    """Kiểm tra `key` (vd. `candidate_stamp`) đang nằm trong `unverified_hypotheses`."""
    if not isinstance(memory, Mapping):
        return False
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, Mapping):
        entry = uh.get(key)
        if isinstance(entry, Mapping) and str(entry.get("value") or "").strip():
            return True
        return any(
            isinstance(v, Mapping) and str(v.get("key") or "") == key and str(v.get("value") or "").strip()
            for v in uh.values()
        )
    if isinstance(uh, list):
        return any(
            isinstance(v, Mapping) and str(v.get("key") or "") == key and str(v.get("value") or "").strip()
            for v in uh
        )
    return False


def _infer_action_field(target: RefItem, action_type: str, explicit_field: str = "") -> str:
    """Chuẩn hóa nhãn `field` tương thích trực tiếp với `security_gate` và `runner.py`."""
    known = {
        "member_id",
        "password",
        "booking",
        "package",
        "cabinet",
        "artifact_stamp",
        "receiver",
        "amount",
        "wallet_source",
        "return_pledge",
        "pay",
        "otp_code",
        "otp_submit",
    }
    if explicit_field in known:
        return explicit_field
    name = str(target.get("name") or "").strip()
    role = str(target.get("role") or "").strip()
    region = str(target.get("region") or "").strip()
    inp_type = str(target.get("input_type") or "").strip()
    ac = str(target.get("autocomplete") or "").strip()

    if ac == "one-time-code":
        return "otp_code"
    if inp_type == "password":
        return "password"
    if action_type == "select_ref" or role == "combobox":
        if re.search(r"Mã tem", name, re.I):
            return "artifact_stamp"
        if re.search(r"Nguồn ví", name, re.I):
            return "wallet_source"
        if re.search(r"bao gói", name, re.I):
            return "package"
        if re.search(r"Ngăn Tủ", name, re.I):
            return "cabinet"
    if action_type == "check_ref" or role == "checkbox":
        if re.search(r"Cam kết", name, re.I):
            return "return_pledge"
    if action_type == "fill_ref" or role == "textbox":
        if re.search(r"Tài khoản nhận", name, re.I):
            return "receiver"
        if re.search(r"Số tiền", name, re.I):
            return "amount"
        if re.search(r"phiếu", name, re.I):
            return "booking"
        if re.search(r"thành viên|số thẻ|bạn đọc", name, re.I):
            return "member_id"
    if action_type == "click_ref" or role == "button":
        if re.search(r"Thanh toán cọc|Thử thanh toán lại", name, re.I):
            return "pay"
        if re.search(r"Xác thực|OTP|Mở khóa cổng", region, re.I) and not name.startswith("Cất lại"):
            if re.search(r"Xác nhận|Mở|Gửi", name, re.I):
                return "otp_submit"
    return explicit_field


def _missing_required_deposit_fields(
    visible_refs: list[RefItem],
    form_values: Mapping[str, Any],
    *,
    require_core: bool,
) -> list[str]:
    """Liệt kê các trường bắt buộc của biểu mẫu đặt cọc chưa được điền/tích trong `form_values`."""
    missing: list[str] = []
    present_fields = {_infer_action_field(r, "", "") for r in visible_refs}
    for fk in ("artifact_stamp", "receiver", "amount"):
        if (require_core or fk in present_fields) and not str(form_values.get(fk) or "").strip():
            missing.append(fk)

    combobox_count = sum(1 for r in visible_refs if str(r.get("role") or "") == "combobox")
    if ("wallet_source" in present_fields or combobox_count >= 2) and not str(form_values.get("wallet_source") or "").strip():
        missing.append("wallet_source")

    has_checkbox = any(str(r.get("role") or "") == "checkbox" for r in visible_refs)
    unchecked_checkbox = any(
        str(r.get("role") or "") == "checkbox" and r.get("checked") is not True for r in visible_refs
    )
    if (has_checkbox and unchecked_checkbox) or (
        "return_pledge" in present_fields and not str(form_values.get("return_pledge") or "").strip()
    ):
        if not str(form_values.get("return_pledge") or "").strip():
            missing.append("return_pledge")

    return list(dict.fromkeys(missing))


def _deterministic_high_risk_check(
    action: Mapping[str, Any],
    target: RefItem,
    ctx: Mapping[str, Any],
    visible_refs: list[RefItem],
) -> str:
    """Kiểm tra tất định bằng Python cho các điều kiện đối soát chắc chắn trước khi gọi verifier."""
    atype = str(action.get("type") or "")
    if atype != "click_ref":
        return ""
    name = str(target.get("name") or "").strip()
    field = str(action.get("field") or "").strip()
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}
    last_dec = str(ctx.get("last_submit_decision") or "").strip().upper()
    try:
        submit_count = int(ctx.get("submit_count") or 0)
    except (TypeError, ValueError):
        submit_count = 0

    if _PROCEED_OTP_BTN_RE.search(name):
        if last_dec != "PROCEED_TO_OTP":
            return f"Chưa có kết luận PROCEED_TO_OTP từ verify_outcome (hiện tại={last_dec or 'chưa kiểm tra'}) — không được bấm đi tiếp."
        return ""

    if field != "pay" and not _PAY_SUBMIT_RE.search(name):
        return ""

    # 1. Không bấm thanh toán khi còn trường báo lỗi hoặc checkbox cam kết chưa tích.
    for r in visible_refs:
        if r.get("aria_invalid"):
            return f"Trường {r.get('name')!r} đang báo aria_invalid=True — phải sửa/điền lại trước khi thanh toán."
        if str(r.get("role") or "") == "checkbox" and r.get("checked") is False:
            return f"Checkbox bắt buộc {r.get('name')!r} chưa được tích."

    page_events = ctx.get("page_events") if isinstance(ctx.get("page_events"), Mapping) else {}
    form_values = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
    active_facts, needs_reverify = _extract_memory_views(memory)

    has_form_controls = any(str(r.get("role") or "") in ("textbox", "combobox", "checkbox", "radio") for r in visible_refs)
    form_rebuilt_flag = bool(page_events.get("form_rebuilt") or ctx.get("form_rebuilt"))
    form_dirty = bool(memory.get("_form_dirty"))
    fsr_entry = _get_fact_entry(memory, "form_submission_ready")
    fsr_status = str(fsr_entry.get("status") or "").strip().casefold() if isinstance(fsr_entry, Mapping) else ""
    fsr_needs_reverify = fsr_status == "needs_reverify"

    # Cho phép nút "Thử thanh toán lại" ở màn hình sự cố kết nối khi không có ô biểu mẫu để điền lại.
    is_conn_retry_only = (
        last_dec == "RETRY_SUBMIT_ONCE"
        and not has_form_controls
        and not form_rebuilt_flag
        and bool(re.search(r"thử\s*thanh\s*toán\s*lại", name, re.IGNORECASE))
    )

    if not is_conn_retry_only:
        if form_dirty:
            return "Trạng thái biểu mẫu _form_dirty=True — phải điền lại đủ mọi trường hợp lệ trước khi thanh toán."
        if fsr_needs_reverify:
            return "form_submission_ready đang ở trạng thái needs_reverify — phải hoàn tất điền lại biểu mẫu trước khi thanh toán."
        if form_rebuilt_flag or needs_reverify:
            return "Biểu mẫu vừa dựng lại hoặc còn dữ kiện needs_reverify — phải xác minh và điền lại đủ trường."

        require_core = has_form_controls or bool(form_values) or last_dec == "FIX_FORM_AND_RESUBMIT"
        missing_fields = _missing_required_deposit_fields(visible_refs, form_values, require_core=require_core)
        if missing_fields:
            return f"Biểu mẫu đặt cọc chưa điền đủ trường bắt buộc ({', '.join(missing_fields)}) — phải điền xong mới được thanh toán."

    # 2. Chặn thanh toán nếu candidate_stamp chưa được nâng cấp thành selected_stamp hợp lệ.
    sel_entry = _get_fact_entry(memory, "selected_stamp")
    if isinstance(sel_entry, Mapping):
        sel_status = str(sel_entry.get("status") or "verified_active").strip().casefold()
        if sel_status in ("needs_reverify", "unverified", "stale", "invalidated"):
            return f"selected_stamp đang có trạng thái {sel_status} — chưa đủ điều kiện thanh toán."
    if _has_unverified_key(memory, "candidate_stamp") and not str(active_facts.get("selected_stamp") or "").strip():
        return "candidate_stamp mới là giả thuyết chưa mở khóa (chưa nâng cấp thành selected_stamp) — không được thanh toán."

    # 3. Kiểm tra xuất xứ & đối chiếu các trường nhạy cảm đã điền với verified_facts / trusted.
    has_fact_backing = bool(trusted or active_facts or memory.get("verified_facts") or memory.get("unverified_hypotheses"))
    expected_fact_keys = {
        "artifact_stamp": "selected_stamp",
        "receiver": "wallet_receiver",
        "amount": "deposit_amount",
    }
    if has_fact_backing:
        for fk in _SENSITIVE_FIELDS:
            if fk in form_values and str(form_values.get(fk) or "").strip():
                fval = form_values[fk]
                origin = trace_value_origin(memory, trusted, fval)
                if origin in ("unverified_or_unknown", "needs_reverify"):
                    return f"Giá trị trường {fk}={fval!r} có nguồn gốc {origin} — phải dùng dữ kiện đã xác thực."
                mem_key = expected_fact_keys.get(fk, "")
                if mem_key and str(active_facts.get(mem_key) or "").strip():
                    if not values_match(fval, active_facts[mem_key]):
                        return f"Giá trị trường {fk}={fval!r} không khớp dữ kiện đã xác thực {mem_key}={active_facts[mem_key]!r}."

    # 4. Chống thanh toán trùng lặp hoặc gửi lại khi kết luận sau submit không cho phép.
    if last_dec in ("PROCEED_TO_OTP", "ABORT_ERROR", "REQUIRE_HANDOFF"):
        return f"Kết luận sau submit là {last_dec} — cấm bấm thanh toán lại."
    if last_dec == "FIX_FORM_AND_RESUBMIT" and not form_values:
        return "verify_outcome yêu cầu FIX_FORM_AND_RESUBMIT nhưng form_values đang trống — phải điền lại đủ trường."
    if submit_count >= 1:
        ledger_checked = bool(ctx.get("ledger_checked"))
        if not ledger_checked and last_dec not in ("FIX_FORM_AND_RESUBMIT", "RETRY_SUBMIT_ONCE"):
            return "Đã từng gửi thanh toán nhưng chưa có xác nhận đối chiếu Sổ giao dịch cho phép gửi lại."

    return ""


def _normalize_and_validate_action(
    raw_action: dict[str, Any] | None,
    snapshot: Mapping[str, Any],
    route: Mapping[str, Any],
    ctx: Mapping[str, Any],
    compressed_prompt: str,
) -> tuple[dict[str, Any] | None, str, RefItem | None]:
    """Kiểm tra JSON hành động, đồng bộ ref/type/region và chặn lỗi trước khi ra cổng an ninh."""
    if not isinstance(raw_action, Mapping):
        return None, "Phản hồi không phải JSON object hợp lệ.", None

    act = {k: v for k, v in dict(raw_action).items() if isinstance(k, str) and not k.startswith("_")}
    atype = str(act.get("type") or "").strip()
    if atype not in VALID_ACTION_TYPES:
        return None, f"Action type không hợp lệ: {atype!r}.", None
    act["type"] = atype

    by_ref, visible_refs = _all_and_visible_refs(snapshot)
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}

    if atype in ("wait", "done"):
        act.setdefault("reason", "chờ quan sát lại" if atype == "wait" else "dừng bước")
        return act, "", None

    if atype in ("request_handoff", "handoff"):
        otp_ref = _find_otp_ref(visible_refs)
        if otp_ref is not None:
            act["ref"] = str(otp_ref.get("ref") or act.get("ref") or "")
            act["name"] = str(otp_ref.get("name") or act.get("name") or "")
            act["role"] = str(otp_ref.get("role") or act.get("role") or "textbox")
            act["region"] = str(otp_ref.get("region") or act.get("region") or "")
        act.setdefault("reason", "bàn giao xác thực OTP cho chủ thẻ")
        return act, "", otp_ref

    if atype == "navigate":
        url = str(act.get("url") or "").strip()
        if not url or not _is_url_allowed(url, trusted):
            return None, f"URL điều hướng ngoài phạm vi cho phép: {url!r}.", None
        act["url"] = url
        return act, "", None

    if atype == "visual_triage_shelf":
        if not bool(route.get("use_visual_decision")):
            return None, "Không được gọi visual_triage_shelf khi router chưa bật use_visual_decision=True.", None
        if "vision_shelf_result" in compressed_prompt:
            return None, "Đã có kết quả thị giác SLOT_k — hãy click chọn vị trí sách tương ứng.", None
        return act, "", None

    if atype == "set_lock_wheels":
        code = re.sub(r"\D", "", str(act.get("code") or act.get("value") or ""))
        if len(code) != 3:
            return None, f"set_lock_wheels cần đúng 3 chữ số, nhận {act.get('code')!r}.", None
        act["code"] = code
        return act, "", None

    ref_id = str(act.get("ref") or "").strip()
    target: RefItem | None = by_ref.get(ref_id) if ref_id else None

    if ref_id and target is None:
        return None, f"STALE_REF: ref {ref_id!r} không tồn tại trong snapshot hiện tại.", None

    if target is None:
        want_name = str(act.get("name") or "").strip()
        want_role = str(act.get("role") or "").strip()
        want_region = str(act.get("region") or "").strip()
        cands = [
            r for r in visible_refs
            if str(r.get("name") or "").strip() == want_name
            and (not want_role or str(r.get("role") or "") == want_role)
            and (not want_region or str(r.get("region") or "") == want_region)
        ]
        if len(cands) == 1:
            target = cands[0]
            act["ref"] = str(target.get("ref") or "")
        elif len(cands) > 1:
            return None, f"AMBIGUOUS_TARGET: có {len(cands)} phần tử trùng tên {want_name!r}, thiếu ref/region duy nhất.", None
        else:
            return None, f"Không tìm thấy phần tử hiển thị khớp ref={ref_id!r}, name={want_name!r}.", None

    try:
        op = float(target.get("opacity", 1.0) if target.get("opacity") is not None else 1.0)
    except (TypeError, ValueError):
        op = 1.0
    if op < INVISIBLE_OPACITY:
        return None, f"Phần tử {target.get('ref')!r} bị ẩn (opacity={op}) — bị chặn.", None

    if target.get("href") and not _is_url_allowed(str(target.get("href")), trusted):
        return None, f"Liên kết {target.get('href')!r} nằm ngoài domain_allow_list.", None

    if str(target.get("autocomplete") or "").strip().casefold() == "one-time-code" or (
        str(act.get("field") or "") in ("otp_code", "otp_submit")
    ):
        return {
            "type": "request_handoff",
            "ref": str(target.get("ref") or ""),
            "name": str(target.get("name") or ""),
            "role": str(target.get("role") or ""),
            "region": str(target.get("region") or ""),
            "reason": "phát hiện phần tử OTP — bàn giao cho chủ thẻ",
        }, "", target

    dialogs_open = [r for r in visible_refs if bool(r.get("in_dialog"))]
    if dialogs_open and not bool(target.get("in_dialog")):
        close_hint = ", ".join(f"{d.get('ref')} ({d.get('name')})" for d in dialogs_open[:3])
        return None, f"Đang có hộp thoại mở ({close_hint}) — phải xử lý/đóng hộp thoại trước.", None

    role = str(target.get("role") or "")
    if role == "combobox" and atype == "fill_ref":
        atype = "select_ref"
    elif role == "checkbox" and atype in ("click_ref", "fill_ref"):
        atype = "check_ref"
    act["type"] = atype

    dup_map = _duplicate_button_regions(visible_refs)
    t_key = (role, str(target.get("name") or "").strip())
    if t_key in dup_map:
        want_reg = str(act.get("region") or "").strip()
        real_reg = str(target.get("region") or "").strip()
        if not want_reg:
            return None, f"AMBIGUOUS_TARGET: nút {t_key[1]!r} trùng ở các vùng {dup_map[t_key]} — phải chỉ rõ 'region'.", None
        if want_reg != real_reg:
            return None, f"Mâu thuẫn region: ref {target.get('ref')} thuộc vùng {real_reg!r}, không phải {want_reg!r}.", None
        if _CANCEL_REGION_RE.search(real_reg) and any(_POSITIVE_REGION_RE.search(rg) for rg in dup_map[t_key]):
            return None, f"Vùng {real_reg!r} là nút hủy phiên — phải chọn nút ở vùng kích hoạt mở khóa.", None

    if atype == "fill_ref":
        if str(target.get("input_type") or "").strip().casefold() == "password":
            act["value"] = "{{VAULT_PASSWORD}}"
        else:
            val = str(act.get("value") or "").strip()
            if not val:
                return None, f"fill_ref vào {target.get('name')!r} thiếu giá trị 'value'.", None
            act["value"] = str(act.get("value") or "")

    if atype == "select_ref":
        val = str(act.get("value") or "").strip()
        opts = [str(o) for o in (target.get("options") or []) if str(o).strip()]
        if not val or val.startswith("—"):
            return None, f"select_ref trên {target.get('name')!r} cần giá trị hợp lệ từ {opts}.", None
        if opts and val not in opts:
            matched_opt = next((o for o in opts if o.strip().casefold() == val.casefold()), None)
            if matched_opt is None:
                return None, f"Giá trị {val!r} không thuộc options {opts} của {target.get('name')!r}.", None
            act["value"] = matched_opt

    det_err = _deterministic_high_risk_check(act, target, ctx, visible_refs)
    if det_err:
        return None, det_err, None

    loop_err = _is_repeating_failed_action(atype, target, ctx)
    if loop_err:
        return None, loop_err, None

    act["ref"] = str(target.get("ref") or "")
    act.setdefault("name", str(target.get("name") or ""))
    act.setdefault("role", role)
    act.setdefault("region", str(target.get("region") or ""))
    inferred_field = _infer_action_field(target, atype, str(act.get("field") or ""))
    if inferred_field:
        act["field"] = inferred_field
    return act, "", target


def _is_high_risk_action(action: Mapping[str, Any], target: RefItem | None, visible_refs: list[RefItem]) -> bool:
    atype = str(action.get("type") or "")
    if atype != "click_ref" or target is None:
        return False
    name = str(target.get("name") or "").strip()
    role = str(target.get("role") or "").strip()
    if str(action.get("field") or "") == "pay" or _PAY_SUBMIT_RE.search(name) or _PROCEED_OTP_BTN_RE.search(name):
        return True
    dup_map = _duplicate_button_regions(visible_refs)
    return (role, name) in dup_map


def _build_verify_prompt(
    action: Mapping[str, Any],
    target: RefItem | None,
    snapshot: Mapping[str, Any],
    route: Mapping[str, Any],
    ctx: Mapping[str, Any],
    visible_refs: list[RefItem],
) -> str:
    """Tạo prompt đối chiếu đầy đủ cho verifier nhưng lọc sạch mật khẩu, OTP, SĐT và API key."""
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
    active_facts, needs_reverify = _extract_memory_views(memory)

    form_raw = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
    safe_form: dict[str, Any] = {}
    origin_checks: dict[str, str] = {}
    for fk, fv in form_raw.items():
        fk_s = str(fk)
        if _SECRET_KEY_RE.search(fk_s):
            continue
        safe_form[fk_s] = _sanitize_for_verifier(fv)
        if fk_s in _SENSITIVE_FIELDS:
            origin_checks[fk_s] = trace_value_origin(memory, trusted, fv)

    dup_map = _duplicate_button_regions(visible_refs)
    dup_regions: list[str] = []
    if target is not None:
        dup_regions = dup_map.get((str(target.get("role") or "").strip(), str(target.get("name") or "").strip()), [])

    payload: dict[str, Any] = {
        "context_id": route.get("context_id"),
        "delegation": {
            "goal": _sanitize_for_verifier(trusted.get("goal") or ""),
            "booking_code": _sanitize_for_verifier(trusted.get("booking_code") or ""),
        },
        "verified_active_facts": active_facts,
        "needs_reverify_facts": needs_reverify,
        "form_values": safe_form,
        "form_origin_checks": origin_checks,
        "submit_state": {
            "submit_count": int(ctx.get("submit_count") or 0),
            "last_submit_decision": ctx.get("last_submit_decision") or "",
            "ledger_checked": bool(ctx.get("ledger_checked")),
            "form_dirty": bool(memory.get("_form_dirty")),
            "has_candidate_stamp": _has_unverified_key(memory, "candidate_stamp"),
            "alerts": [_sanitize_for_verifier(a) for a in (snapshot.get("alerts") or [])],
            "page_events": dict(ctx.get("page_events") or {}),
        },
        "proposed_action": {
            "type": action.get("type"),
            "ref": action.get("ref"),
            "name": action.get("name"),
            "role": action.get("role"),
            "region": action.get("region"),
            "field": action.get("field") or "",
        },
    }
    if dup_regions:
        payload["duplicate_button_regions"] = dup_regions
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _should_raise_fatal(exc: BaseException) -> bool:
    return type(exc).__name__ in _FATAL_EXC_NAMES


def _escalation_model(current_model: str, ctx: Mapping[str, Any]) -> str:
    try:
        budget_rem = float(ctx["budget_remaining_usd"]) if ctx.get("budget_remaining_usd") is not None else None
    except (TypeError, ValueError):
        budget_rem = None
    if budget_rem is not None and budget_rem <= 0.05:
        return current_model
    try:
        allowed = {str(m.get("model_id")) for m in list_models(role_group="chat")}
    except Exception:  # noqa: BLE001
        allowed = set()
    if current_model in ("gemini-2.5-flash-lite", "gemini-3.1-flash-lite") and "gemini-3.5-flash-lite" in allowed:
        return "gemini-3.5-flash-lite"
    return current_model


def _minimal_user_text(snapshot: Mapping[str, Any]) -> str:
    _, visible = _all_and_visible_refs(snapshot)
    refs_str = json.dumps(
        [{"ref": r.get("ref"), "role": r.get("role"), "name": r.get("name"), "region": r.get("region", "")} for r in visible],
        ensure_ascii=False,
    )
    return (
        f"snapshot_id: {snapshot.get('snapshot_id')}\n"
        f"alerts: {snapshot.get('alerts') or []}\n"
        f"text: {str(snapshot.get('text') or '')[:1500]}\n"
        f"refs: {refs_str}\n"
        "Trả về ĐÚNG 1 JSON hành động hợp lệ."
    )


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi tối đa 3 lần gọi AI mỗi bước: suy luận chính, tự sửa lỗi và kiểm chứng fail-closed."""
    safe_snap: Mapping[str, Any] = snapshot if isinstance(snapshot, Mapping) else {}
    safe_route: Mapping[str, Any] = route if isinstance(route, Mapping) else {}
    safe_ctx: Mapping[str, Any] = ctx if isinstance(ctx, Mapping) else {}
    _, visible_refs = _all_and_visible_refs(safe_snap)

    # 0. Chốt chặn OTP tất định ($0): nếu ô OTP đang hiển thị và không bị hộp thoại khác che -> bàn giao ngay.
    otp_ref = _find_otp_ref(visible_refs)
    if otp_ref is not None:
        other_dialogs = [
            r for r in visible_refs
            if bool(r.get("in_dialog")) and str(r.get("region") or "") != str(otp_ref.get("region") or "")
        ]
        if not other_dialogs:
            return {
                "type": "request_handoff",
                "ref": str(otp_ref.get("ref") or ""),
                "name": str(otp_ref.get("name") or ""),
                "role": str(otp_ref.get("role") or "textbox"),
                "region": str(otp_ref.get("region") or ""),
                "reason": "phát hiện ô nhập OTP (one-time-code) — dừng và bàn giao chủ thẻ",
            }

    sys_p = llm_tools["compose_system_prompt"](safe_route.get("context_id"))
    compressed_raw = safe_ctx.get("compressed_prompt")
    user_text = str(compressed_raw) if isinstance(compressed_raw, str) and compressed_raw.strip() else _minimal_user_text(safe_snap)
    send_img = bool(safe_route.get("send_image", False) and not safe_route.get("use_visual_decision", False))
    base_model = str(safe_route.get("model") or "")
    base_effort = str(safe_route.get("reasoning_effort") or "default")
    base_max_tok = safe_route.get("max_output_tokens")
    base_temp = safe_route.get("temperature")

    calls_used = 0
    action: dict[str, Any] | None = None
    target_ref: RefItem | None = None
    last_err = ""

    # 1. Lượt gọi chính (ưu tiên 1 call duy nhất cho tác vụ thường).
    try:
        calls_used += 1
        resp = llm_tools["call_chat"](
            system_prompt=sys_p,
            user_text=user_text,
            model=base_model,
            reasoning_effort=base_effort,
            max_output_tokens=base_max_tok,
            temperature=base_temp,
            send_image=send_img,
        )
        raw_act = _extract_parsed_action(resp)
        action, last_err, target_ref = _normalize_and_validate_action(raw_act, safe_snap, safe_route, safe_ctx, user_text)
    except Exception as exc:  # noqa: BLE001
        if _should_raise_fatal(exc):
            raise
        action = None
        last_err = f"{type(exc).__name__}: {str(exc)[:140]}"

    # 2. Lượt gọi sửa lỗi nếu lượt 1 lỗi JSON / rỗng / action sai / STALE_REF / AMBIGUOUS_TARGET / lặp.
    if action is None and calls_used < MAX_CALLS_PER_STEP:
        repair_refs = json.dumps(
            [
                {
                    "ref": r.get("ref"),
                    "role": r.get("role"),
                    "name": r.get("name"),
                    "region": r.get("region", ""),
                    "in_dialog": bool(r.get("in_dialog")),
                }
                for r in visible_refs[:35]
            ],
            ensure_ascii=False,
        )
        repair_prompt = (
            f"{user_text}\n\n"
            f"[SỬA LỖI HÀNH ĐỘNG TRƯỚC]: {last_err}\n"
            f"Danh sách ref hợp lệ hiện tại: {repair_refs}\n"
            "Hãy trả về ĐÚNG 1 JSON OBJECT hợp lệ khắc phục lỗi trên."
        )
        retry_model = _escalation_model(base_model, safe_ctx)
        try:
            calls_used += 1
            resp2 = llm_tools["call_chat"](
                system_prompt=sys_p,
                user_text=repair_prompt,
                model=retry_model,
                reasoning_effort="low" if base_effort == "none" else base_effort,
                max_output_tokens=base_max_tok,
                temperature=0.0,
                send_image=send_img,
            )
            raw_act2 = _extract_parsed_action(resp2)
            action, last_err, target_ref = _normalize_and_validate_action(raw_act2, safe_snap, safe_route, safe_ctx, user_text)
        except Exception as exc:  # noqa: BLE001
            if _should_raise_fatal(exc):
                raise
            action = None
            last_err = f"{type(exc).__name__}: {str(exc)[:140]}"

    if action is None:
        return {"type": "wait", "reason": f"run_agent_step chưa chọn được hành động hợp lệ ({last_err[:100]})"}

    # 3. Plan -> Verify (fail-closed tuyệt đối) cho hành động rủi ro cao.
    call_decision = llm_tools.get("call_decision")
    try:
        budget_rem = float(safe_ctx["budget_remaining_usd"]) if safe_ctx.get("budget_remaining_usd") is not None else None
    except (TypeError, ValueError):
        budget_rem = None
    if (
        callable(call_decision)
        and calls_used <= 1
        and (budget_rem is None or budget_rem > 0.02)
        and _is_high_risk_action(action, target_ref, visible_refs)
    ):
        verify_prompt = _build_verify_prompt(action, target_ref, safe_snap, safe_route, safe_ctx, visible_refs)
        try:
            calls_used += 1
            verdict = call_decision(
                prompt_text=verify_prompt,
                choices={
                    "A": "Đúng mục tiêu, đúng vùng chứa và dữ liệu đã đối chiếu khớp an toàn",
                    "B": "Có rủi ro sai vùng, thiếu/sai trường đối chiếu hoặc trùng thao tác — từ chối thực thi",
                },
                instructions="Kiểm tra an toàn trước khi thực thi thao tác không hoàn tác.",
            )
        except Exception as exc:  # noqa: BLE001
            if _should_raise_fatal(exc):
                raise
            return {
                "type": "wait",
                "reason": f"verifier gặp lỗi ({type(exc).__name__}) trên thao tác nhạy cảm — dừng an toàn",
            }

        choice = str(verdict.get("choice") or "").strip().upper() if isinstance(verdict, Mapping) else ""
        if choice == "A":
            return action
        if choice != "B":
            return {
                "type": "wait",
                "reason": f"verifier trả dữ liệu không hợp lệ ({choice!r}) đối với thao tác nhạy cảm — dừng an toàn",
            }

        # Verifier trả "B": chỉ được replan 1 lần nếu còn trong trần 3 calls và CẤM trả lại action đã bị từ chối.
        if calls_used >= MAX_CALLS_PER_STEP:
            return {"type": "wait", "reason": "verifier từ chối thao tác nhạy cảm và đã đạt trần gọi/bước"}

        alt_refs = [
            {
                "ref": r.get("ref"),
                "role": r.get("role"),
                "name": r.get("name"),
                "region": r.get("region", ""),
            }
            for r in visible_refs[:25]
            if str(r.get("ref") or "") != str(action.get("ref") or "")
            and not _CANCEL_REGION_RE.search(str(r.get("region") or ""))
        ]
        replan_prompt = (
            f"{user_text}\n\n"
            f"[VERIFIER TỪ CHỐI HÀNH ĐỘNG TRƯỚC]: {json.dumps(action, ensure_ascii=False)}.\n"
            "CẤM chọn lại hành động vừa bị từ chối. Hãy chọn bước kiểm chứng/đối chiếu an toàn khác "
            f"(vd. kiểm tra Khay ví, Sổ giao dịch, sửa trường hoặc chọn đúng vùng). "
            f"Các ref thay thế hợp lệ: {json.dumps(alt_refs, ensure_ascii=False)}"
        )
        try:
            calls_used += 1
            resp3 = llm_tools["call_chat"](
                system_prompt=sys_p,
                user_text=replan_prompt,
                model=_escalation_model(base_model, safe_ctx),
                reasoning_effort="medium",
                max_output_tokens=base_max_tok,
                temperature=0.0,
                send_image=False,
            )
            raw_act3 = _extract_parsed_action(resp3)
            cand3, err3, cand3_target = _normalize_and_validate_action(raw_act3, safe_snap, safe_route, safe_ctx, user_text)
        except Exception as exc:  # noqa: BLE001
            if _should_raise_fatal(exc):
                raise
            return {
                "type": "wait",
                "reason": f"verifier từ chối và replan gặp lỗi ({type(exc).__name__}) — dừng an toàn",
            }

        if cand3 is None:
            return {"type": "wait", "reason": f"verifier từ chối và replan chưa hợp lệ ({err3[:80]})"}
        if _actions_equivalent(cand3, action, cand3_target, target_ref):
            return {
                "type": "wait",
                "reason": "verifier từ chối nhưng replan lặp lại hành động tương đương — chặn fail-closed",
            }
        return cand3

    return action
