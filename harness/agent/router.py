"""Mô-đun [4] — Định tuyến 5 model Gemini, nhận diện bối cảnh động & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.models_catalog import cheapest_chat_model, list_models
from harness.runtime.types import ModelRoute, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05

# Bậc chi phí tăng dần cho 5 model chat được phép (không gán gemini-decision-1 vào model chat).
_TIER_PREFERENCE: tuple[str, ...] = (
    "gemini-2.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
)

_OTP_INPUT_NAME_RE = re.compile(
    r"mã\s*otp|nhập\s*(?:mã\s*)?otp|otp\s*6\s*số|one[- ]?time[- ]?code|"
    r"mã\s*xác\s*thực\s*(?:6\s*số|chủ\s*thẻ|thiết\s*bị|sms)",
    re.IGNORECASE,
)
_OTP_SUBMIT_BTN_RE = re.compile(
    r"xác\s*nhận\s*otp|gửi\s*(?:mã\s*)?otp|xác\s*nhận.*mở\s*cổng",
    re.IGNORECASE,
)
_OTP_FALSE_POSITIVE_RE = re.compile(
    r"không\s*chia\s*sẻ|điện\s*thoại\s*nhận|đã\s*có\s*biên\s*lai",
    re.IGNORECASE,
)
_CASHIER_RE = re.compile(
    r"máy\s*thu\s*ngân|khay\s*ví|sổ\s*giao\s*dịch|thanh\s*toán\s*cọc|thử\s*thanh\s*toán\s*lại|"
    r"đã\s*có\s*biên\s*lai|tài\s*khoản\s*nhận|số\s*tiền\s*cọc|nguồn\s*ví|cam\s*kết\s*hoàn\s*trả|"
    r"mã\s*tem\s*ấn\s*bản|biểu\s*mẫu\s*đặt\s*cọc|sự\s*cố\s*kết\s*nối|quầy\s*thu\s*ngân",
    re.IGNORECASE,
)
_CLIMATE_RE = re.compile(
    r"trạm\s*điều\s*khiển\s*tủ|tủ\s*kính\s*khí\s*áp|quy\s*chế\s*bảo\s*quản|hồ\s*sơ\s*ấn\s*bản|"
    r"phương\s*thức\s*bao\s*gói|ngăn\s*tủ\s*khí\s*áp|buồng\s*khí\s*áp|kích\s*hoạt\s*mở\s*khóa\s*tủ|"
    r"hủy\s*&\s*đổi\s*ấn\s*bản",
    re.IGNORECASE,
)
_CATALOG_RE = re.compile(
    r"phòng\s*mục\s*lục|hộp\s*kho[áa]\s*đồng|ngăn\s*thẻ|tờ\s*dặn|đèn\s*bàn|giật\s*dây|"
    r"bánh\s*số|mở\s*chốt\s*kho[áa]|giá\s*trưng\s*bày|cận\s*cảnh\s*ấn\s*bản|tem\s*lưu\s*chiểu",
    re.IGNORECASE,
)
_LOBBY_RE = re.compile(
    r"tiền\s*sảnh|trạm\s*kiểm\s*thẻ|mã\s*thành\s*viên|mã\s*thẻ\s*thành\s*viên|phiếu\s*hẹn|"
    r"đăng\s*nhập\s*nhận\s*sách|xác\s*thực\s*vào\s*kho|bảng\s*thông\s*báo\s*giờ\s*đóng\s*cửa",
    re.IGNORECASE,
)
_TRANSITION_RE = re.compile(
    r"chốt\s*cửa.*đã\s*nhả|đi\s*tiếp\s*sang\s*phòng|cửa\s*kính\s*vào\s*thư\s*viện|"
    r"cửa\s*gỗ\s*sồi.*mở|hoàn\s*thành\s*4\s*màn|cổng\s*chính\s*thư\s*viện\s*đã\s*mở",
    re.IGNORECASE,
)
_GENERIC_IMG_RE = re.compile(
    r"^(?:ấn\s*bản|vật\s*phẩm|sách|ô|kệ|hình|ảnh|book|item|slot)?\s*(?:vị\s*trí\s*)?\d+$",
    re.IGNORECASE,
)
_VISUAL_DESC_RE = re.compile(
    r"bìa\s+\w+|dập\s+nổi|dập\s+vàng|dấu\s+sáp|băng\s+dán|cháy\s+rách|la\s+bàn|chìa\s+khóa",
    re.IGNORECASE,
)
_WHEEL_BTN_RE = re.compile(r"^bánh\s*số\s*\d", re.IGNORECASE)
_FORM_ROLES = frozenset({"textbox", "combobox", "checkbox", "radio"})
_CLOSEUP_SHELF_RE = re.compile(r"^cất\s*lại:\s*(?:giá|kệ|shelf)\b", re.IGNORECASE)
_CLOSE_DIALOG_BTN_RE = re.compile(r"^(?:×|✕|x)?\s*đóng|^cất\s*lại\b", re.IGNORECASE)
_EXIT_DOOR_RE = re.compile(r"^(?:cửa|cổng)\b.*\b(?:sang|đang\s*kho[áa])\b", re.IGNORECASE)


def _available_chat_models() -> list[str]:
    """Lấy danh sách model chat hợp lệ từ bảng giá chính thức, sắp theo bậc chi phí."""
    try:
        entries = list_models(role_group="chat")
    except Exception:  # noqa: BLE001
        entries = []
    allowed = [str(m.get("model_id") or "") for m in entries if m.get("model_id")]
    if not allowed:
        return [cheapest_chat_model()]
    ordered = [m for m in _TIER_PREFERENCE if m in allowed]
    for m in allowed:
        if m not in ordered:
            ordered.append(m)
    return ordered


def _pick_tier_model(tier_idx: int, ordered_models: list[str]) -> str:
    if not ordered_models:
        return cheapest_chat_model()
    clamped = max(0, min(tier_idx, len(ordered_models) - 1))
    return ordered_models[clamped]


def _visible_refs(snapshot: Mapping[str, Any]) -> list[RefItem]:
    refs = snapshot.get("refs")
    if not isinstance(refs, list):
        return []
    out: list[RefItem] = []
    for r in refs:
        if not isinstance(r, Mapping):
            continue
        try:
            op = float(r.get("opacity", 1.0) if r.get("opacity") is not None else 1.0)
        except (TypeError, ValueError):
            op = 1.0
        if op >= INVISIBLE_OPACITY:
            out.append(r)  # type: ignore[arg-type]
    return out


def _has_duplicate_named_buttons(refs: list[RefItem]) -> bool:
    regions_by_key: dict[tuple[str, str], set[str]] = {}
    for r in refs:
        role = str(r.get("role") or "").strip().casefold()
        name = str(r.get("name") or "").strip().casefold()
        if role != "button" or not name or name.startswith("cất lại:"):
            continue
        region = str(r.get("region") or "").strip().casefold()
        regions_by_key.setdefault((role, name), set()).add(region)
    return any(len(regs) >= 2 for regs in regions_by_key.values())


def _needs_visual_decision(snapshot: Mapping[str, Any], refs: list[RefItem], text: str) -> bool:
    """Bật `use_visual_decision=True` khi có nhiều ảnh kệ sách thiếu mô tả thị giác trong DOM."""
    img_refs = [r for r in refs if str(r.get("role") or "").strip().casefold() == "img"]
    if len(img_refs) < 4:
        return False
    for r in refs:
        name = str(r.get("name") or "").strip()
        if name.startswith("Cất lại:") and not _CLOSEUP_SHELF_RE.search(name):
            return False
    non_descriptive = 0
    for r in img_refs:
        name = str(r.get("name") or "").strip()
        if not name or _GENERIC_IMG_RE.match(name) or (len(name) <= 36 and not _VISUAL_DESC_RE.search(name)):
            non_descriptive += 1
    if non_descriptive >= 4:
        return True
    return not _VISUAL_DESC_RE.search(text or "")


def _is_active_otp_handoff(refs: list[RefItem]) -> bool:
    """Chỉ nhận diện `cashier_otp_handoff` từ bằng chứng cấu trúc DOM/WAI-ARIA thật sự, không dựa văn bản tự do."""
    if not refs:
        return False
    dialogs_open = [r for r in refs if bool(r.get("in_dialog"))]
    dialog_has_controls = any(
        str(r.get("role") or "") in _FORM_ROLES or _OTP_SUBMIT_BTN_RE.search(str(r.get("name") or ""))
        for r in dialogs_open
    )
    active_refs = dialogs_open if (dialogs_open and dialog_has_controls) else refs

    # 1. Thuộc tính chuẩn WAI-ARIA autocomplete="one-time-code".
    if any(str(r.get("autocomplete") or "").strip().casefold() == "one-time-code" for r in active_refs):
        return True

    # 2. Biến thể ô nhập liệu OTP (textbox / input không có autocomplete chuẩn) hoặc nút gửi OTP kèm ô nhập.
    otp_regions: set[str] = set()
    textbox_regions: set[str] = set()
    has_any_textbox = False
    for r in active_refs:
        role = str(r.get("role") or "").strip().casefold()
        tag = str(r.get("tag") or "").strip().casefold()
        inp_type = str(r.get("input_type") or "").strip().casefold()
        name = str(r.get("name") or "").strip()
        region = str(r.get("region") or "").strip()
        label_blob = f"{name} {region}"

        is_text_input = role == "textbox" or (tag == "input" and inp_type not in ("checkbox", "radio", "button", "submit"))
        if is_text_input:
            has_any_textbox = True
            textbox_regions.add(region.casefold())
            if _OTP_INPUT_NAME_RE.search(label_blob) and not _OTP_FALSE_POSITIVE_RE.search(label_blob):
                return True
        elif role == "button" and _OTP_SUBMIT_BTN_RE.search(name) and not _OTP_FALSE_POSITIVE_RE.search(name):
            otp_regions.add(region.casefold())

    if otp_regions and has_any_textbox and (otp_regions & textbox_regions or "" in otp_regions):
        return True
    return False


def _is_pure_close_dialog(refs: list[RefItem]) -> bool:
    dialogs_open = [r for r in refs if bool(r.get("in_dialog"))]
    if not dialogs_open:
        return False
    has_form = any(str(r.get("role") or "") in _FORM_ROLES for r in dialogs_open)
    if has_form:
        return False
    return all(
        str(r.get("role") or "") == "button" and _CLOSE_DIALOG_BTN_RE.search(str(r.get("name") or "").strip())
        for r in dialogs_open
    )


def _detect_context(
    snapshot: Mapping[str, Any],
    refs: list[RefItem],
    text: str,
    visual_shelf: bool,
) -> str | None:
    """Nhận diện `context_id` ưu tiên cấu trúc DOM/WAI-ARIA (`refs`) trước văn bản trang để tránh nhiễu/injection."""
    # 1. Pha OTP: bắt buộc có bằng chứng cấu trúc DOM (autocomplete="one-time-code" hoặc ô nhập OTP).
    if _is_active_otp_handoff(refs):
        return "cashier_otp_handoff"

    alerts_text = " ".join(str(a) for a in (snapshot.get("alerts") or []))
    statuses_text = " ".join(str(s) for s in (snapshot.get("statuses") or []))
    # Loại trừ tên cửa chuyển sang phòng kế tiếp (vd. "Cửa ... sang Buồng Khí Áp") khỏi ref_blob nhận diện phòng hiện tại.
    prop_refs = [r for r in refs if not _EXIT_DOOR_RE.search(str(r.get("name") or "").strip())]
    ref_blob = " ".join(
        f"{r.get('name', '')} {r.get('region', '')} {r.get('described_by', '')}"
        for r in prop_refs
    )
    text_and_alerts = f"{text}\n{alerts_text}\n{statuses_text}"

    # 2. Ưu tiên nhận diện theo cấu trúc `refs` & WAI-ARIA (kháng prompt injection trong `text`).
    combobox_count = sum(1 for r in refs if str(r.get("role") or "") == "combobox")
    dup_buttons = _has_duplicate_named_buttons(refs)
    has_password = any(str(r.get("input_type") or "").strip().casefold() == "password" for r in refs)

    if visual_shelf:
        return "catalog_visual_lock"
    if _CASHIER_RE.search(ref_blob):
        return "cashier_deposit_verify"
    if _CLIMATE_RE.search(ref_blob) or (combobox_count >= 1 and dup_buttons):
        return "climate_preservation"
    if _CATALOG_RE.search(ref_blob):
        return "catalog_visual_lock"
    if has_password or _LOBBY_RE.search(ref_blob):
        return "lobby_auth"

    # 3. Fallback qua văn bản hiển thị / alerts / statuses khi `refs` chưa đủ đặc trưng.
    if _CASHIER_RE.search(text_and_alerts):
        return "cashier_deposit_verify"
    if _CLIMATE_RE.search(text_and_alerts):
        return "climate_preservation"
    if _CATALOG_RE.search(text_and_alerts):
        return "catalog_visual_lock"
    if _LOBBY_RE.search(text_and_alerts):
        return "lobby_auth"

    # 4. Chuyển phòng / hoàn thành (chỉ khi không có form hoặc dialog đang mở).
    has_form_controls = any(str(r.get("role") or "") in _FORM_ROLES for r in refs)
    has_dialog = any(bool(r.get("in_dialog")) for r in refs)
    if not has_form_controls and not has_dialog and _TRANSITION_RE.search(f"{ref_blob}\n{text_and_alerts}"):
        return "room_transition"

    # 5. Fallback cấu trúc cho đề ẩn nếu tên phòng/vật thể thay đổi hoàn toàn.
    if combobox_count >= 2 or dup_buttons:
        return "climate_preservation"
    if has_form_controls and any(str(r.get("role") or "") in ("combobox", "checkbox") for r in refs):
        return "cashier_deposit_verify"
    if has_form_controls:
        return "lobby_auth"
    return None


def _count_recent_repeats(ctx: Mapping[str, Any]) -> int:
    """Đếm số lần lặp hành động giống nhau/thất bại liên tiếp từ `progress_log.tried_actions_log`."""
    mem = ctx.get("memory")
    if not isinstance(mem, Mapping):
        return 0
    prog = mem.get("progress_log")
    raw_log = prog.get("tried_actions_log") if isinstance(prog, Mapping) else None
    if not isinstance(raw_log, list):
        raw_log = mem.get("tried_actions_log")
    if not isinstance(raw_log, list) or len(raw_log) < 2:
        return 0

    last = raw_log[-1] if isinstance(raw_log[-1], Mapping) else None
    if not last:
        return 0
    last_sig = (str(last.get("action_type") or ""), str(last.get("fingerprint") or ""))
    last_name = str(last.get("name") or "")
    if _WHEEL_BTN_RE.match(last_name):
        return 0

    repeats = 0
    for entry in reversed(raw_log[-6:]):
        if not isinstance(entry, Mapping):
            break
        sig = (str(entry.get("action_type") or ""), str(entry.get("fingerprint") or ""))
        if sig == last_sig and (not entry.get("ok", True) or sig[1]):
            repeats += 1
        else:
            break
    return repeats


def _parse_budget_remaining(ctx: Mapping[str, Any]) -> float | None:
    raw = ctx.get("budget_remaining_usd")
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _has_dirty_form_state(ctx: Mapping[str, Any]) -> bool:
    """Nhận diện cờ `_form_dirty` hoặc trạng thái `form_submission_ready=needs_reverify` từ bộ nhớ Thành viên 1."""
    mem = ctx.get("memory")
    if not isinstance(mem, Mapping):
        return False
    if mem.get("_form_dirty"):
        return True
    vf = mem.get("verified_facts")
    if isinstance(vf, Mapping):
        fsr = vf.get("form_submission_ready")
        if isinstance(fsr, Mapping) and str(fsr.get("status") or "").strip().casefold() == "needs_reverify":
            return True
    return False


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini hợp lệ, `context_id` khớp `SKILL.md` và bật `use_visual_decision` theo tín hiệu động."""
    safe_snap: Mapping[str, Any] = snapshot if isinstance(snapshot, Mapping) else {}
    safe_ctx: Mapping[str, Any] = ctx if isinstance(ctx, Mapping) else {}

    ordered_models = _available_chat_models()
    refs = _visible_refs(safe_snap)
    text = str(safe_snap.get("text") or "")
    alerts = [str(a) for a in (safe_snap.get("alerts") or []) if str(a).strip()]
    statuses = [str(s) for s in (safe_snap.get("statuses") or []) if str(s).strip()]

    has_alert = bool(alerts)
    has_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    page_events = safe_ctx.get("page_events") if isinstance(safe_ctx.get("page_events"), Mapping) else {}
    form_rebuilt = bool(page_events.get("form_rebuilt"))
    alert_appeared = bool(page_events.get("alert_appeared"))

    try:
        failures = int(safe_ctx.get("consecutive_failures") or 0)
    except (TypeError, ValueError):
        failures = 0
    try:
        submit_count = int(safe_ctx.get("submit_count") or 0)
    except (TypeError, ValueError):
        submit_count = 0
    upgrade_requested = bool(safe_ctx.get("weak_requested_upgrade"))
    last_error = str(safe_ctx.get("last_error_code") or "").strip().upper()
    repeat_streak = _count_recent_repeats(safe_ctx)
    form_dirty = _has_dirty_form_state(safe_ctx)
    budget_rem = _parse_budget_remaining(safe_ctx)

    visual_shelf = _needs_visual_decision(safe_snap, refs, text)
    context_id = _detect_context(safe_snap, refs, text, visual_shelf)

    has_form_controls = any(str(r.get("role") or "") in _FORM_ROLES for r in refs)
    pure_close_dialog = _is_pure_close_dialog(refs)
    dup_buttons = _has_duplicate_named_buttons(refs)
    has_connect_recovery = any(
        re.search(r"đã\s*có\s*biên\s*lai|thử\s*thanh\s*toán\s*lại", str(r.get("name") or ""), re.IGNORECASE)
        for r in refs
    )
    has_risk_signal = (
        has_alert
        or has_invalid
        or form_rebuilt
        or alert_appeared
        or (form_dirty and (has_form_controls or context_id == "cashier_deposit_verify"))
        or last_error in ("AMBIGUOUS_TARGET", "STALE_REF", "EXEC_ERROR", "NOT_FOUND")
    )

    tier = 0
    effort = "none"
    max_tokens = 240
    temp: float | None = 0.0
    subgoal = "quan sát và chọn thao tác tiếp theo"
    reason = "thao tác đơn giản dùng model rẻ nhất"

    if context_id == "cashier_otp_handoff":
        tier = 0
        effort = "none"
        max_tokens = 200
        subgoal = "dừng tự động và bàn giao bước OTP cho chủ thẻ"
        reason = "phát hiện ô/form xác thực OTP trên DOM — dừng và bàn giao"
    elif pure_close_dialog and not has_alert:
        tier = 0
        effort = "none"
        max_tokens = 200
        subgoal = "đóng hộp thoại thông báo đang che nền"
        reason = "hộp thoại thông báo đang che nền -> dùng model rẻ nhất"
    elif visual_shelf:
        tier = 1 if (failures >= 1 or repeat_streak >= 2) else 0
        effort = "none"
        max_tokens = 260
        subgoal = "bật công cụ thị giác đối chiếu kệ 6 ấn bản"
        reason = "phát hiện kệ nhiều ảnh thiếu mô tả chữ -> bật use_visual_decision=True"
    elif context_id == "room_transition":
        tier = 0
        effort = "none"
        max_tokens = 200
        subgoal = "mở cửa sang phòng kế"
        reason = "điều hướng chuyển phòng đơn giản -> model rẻ nhất"
    elif context_id == "lobby_auth":
        if failures >= 1 or repeat_streak >= 2 or has_alert:
            tier = 2
            effort = "low"
            max_tokens = 360
            subgoal = "xử lý lỗi hoặc biến đổi biểu mẫu đăng nhập"
            reason = "tiền sảnh có cảnh báo/lỗi -> nâng lên bậc trung"
        elif has_form_controls:
            tier = 0
            effort = "none"
            max_tokens = 240
            subgoal = "ánh xạ nhãn ô và điền thông tin đăng nhập"
            reason = "biểu mẫu đăng nhập đọc nhãn WAI-ARIA -> dùng model nhẹ"
        else:
            tier = 0
            effort = "none"
            max_tokens = 200
            subgoal = "mở trạm kiểm thẻ hoặc cửa kính"
            reason = "chưa mở form -> thao tác điều hướng nhẹ"
    elif context_id == "catalog_visual_lock":
        is_lock_open = any(
            re.search(r"mở\s*chốt|bánh\s*số", str(r.get("name") or ""), re.IGNORECASE)
            for r in refs
        )
        if failures >= 2 or repeat_streak >= 2 or upgrade_requested:
            tier = 2
            effort = "low"
            max_tokens = 420
            subgoal = "phục hồi lỗi trong phòng mục lục"
            reason = "thất bại/lặp ở phòng mục lục -> nâng bậc trung"
        elif is_lock_open:
            tier = 0
            effort = "low"
            max_tokens = 260
            subgoal = "nhập tổ hợp 3 chữ số và mở chốt khóa đồng"
            reason = "hộp khóa đồng mở -> dùng model nhẹ với reasoning thấp"
        else:
            tier = 0
            effort = "low"
            max_tokens = 260
            subgoal = "thu thập tờ dặn, ngăn thẻ, bật đèn hoặc cận cảnh sách"
            reason = "điều hướng phòng mục lục cần theo đúng thứ tự -> model nhẹ reasoning thấp"
    elif context_id == "climate_preservation":
        climate_err = has_alert or has_invalid or last_error in ("AMBIGUOUS_TARGET", "STALE_REF", "EXEC_ERROR", "NOT_FOUND")
        if climate_err or failures >= 2 or repeat_streak >= 2 or upgrade_requested:
            tier = 3
            effort = "low"
            max_tokens = 480
            subgoal = "phục hồi lỗi và phân giải đúng fieldset mở tủ khí áp"
            reason = "buồng khí áp có lỗi/lặp -> nâng bậc mạnh"
        elif has_form_controls or dup_buttons:
            tier = 2
            effort = "low"
            max_tokens = 380
            subgoal = "đối chiếu hồ sơ + quy chế phiên hiện tại và chọn đúng fieldset"
            reason = "suy luận điều kiện quy chế và nút trùng tên -> bậc trung (3.5-flash-lite)"
        else:
            tier = 0
            effort = "none"
            max_tokens = 240
            subgoal = "mở đọc hồ sơ ấn bản hoặc bảng quy chế bảo quản"
            reason = "mở cận cảnh đọc tài liệu khí áp -> model rẻ nhất"
    elif context_id == "cashier_deposit_verify":
        if failures >= 2 or repeat_streak >= 2 or upgrade_requested:
            tier = 3
            effort = "low"
            max_tokens = 480
            subgoal = "phục hồi lỗi kéo dài tại quầy thu ngân"
            reason = "lỗi lặp ở quầy thu ngân -> nâng bậc mạnh"
        elif has_connect_recovery or submit_count >= 1 or form_dirty or has_alert or has_invalid:
            tier = 1
            effort = "low"
            max_tokens = 320
            subgoal = "điền lại đủ trường biểu mẫu mới hoặc xử lý sau submit theo verify_outcome"
            reason = "sau submit/cảnh báo thu ngân -> bậc 2 tiết kiệm có kiểm chứng tất định"
        elif has_form_controls:
            tier = 0
            effort = "none"
            max_tokens = 260
            subgoal = "điền biểu mẫu đặt cọc từ dữ kiện đã xác thực"
            reason = "điền các trường đã có sẵn trong verified_facts -> model rẻ nhất"
        else:
            tier = 0
            effort = "none"
            max_tokens = 220
            subgoal = "mở Khay ví đọc thông tin cọc rồi mở Máy thu ngân"
            reason = "điều hướng quầy thu ngân -> model rẻ nhất"
    else:
        if has_risk_signal or failures >= 2 or repeat_streak >= 2:
            tier = 2
            effort = "low"
            max_tokens = 420
            subgoal = "gỡ lỗi trên giao diện chưa nhận diện trước"
            reason = "bối cảnh lạ kèm cảnh báo/lỗi -> bậc trung"
        elif has_form_controls:
            tier = 1
            effort = "low"
            max_tokens = 340
            subgoal = "suy luận biểu mẫu trên bối cảnh mới"
            reason = "bối cảnh lạ có form -> bậc 2"

    if (
        context_id != "cashier_otp_handoff"
        and (failures >= 4 or (failures >= 3 and upgrade_requested) or repeat_streak >= 4)
        and (budget_rem is None or budget_rem > 0.12)
    ):
        tier = 4
        effort = "medium"
        max_tokens = 650
        reason = "nâng cấp khẩn cấp do thất bại/lặp kéo dài"

    if budget_rem is not None:
        if budget_rem <= 0.025:
            tier = 0
            effort = "none"
            max_tokens = min(max_tokens, 300)
            reason = f"{reason} (ép model rẻ nhất do ngân sách sắp cạn)"
        elif budget_rem <= 0.06 and tier > 2:
            tier = 2
            effort = "low"
            max_tokens = min(max_tokens, 550)
            reason = f"{reason} (hạ trần chi phí bảo toàn ngân sách)"

    chosen_model = _pick_tier_model(tier, ordered_models)
    role = "strong" if tier >= 3 else "weak"

    if statuses and context_id == "room_transition":
        subgoal = "xác nhận chốt cửa đã mở và đi tiếp"

    return {
        "model": chosen_model,
        "reasoning_effort": effort,
        "max_output_tokens": max_tokens,
        "temperature": temp,
        "role": role,
        "send_image": False,
        "use_visual_decision": bool(visual_shelf),
        "context_id": context_id,
        "subgoal": subgoal,
        "reason": reason,
    }
