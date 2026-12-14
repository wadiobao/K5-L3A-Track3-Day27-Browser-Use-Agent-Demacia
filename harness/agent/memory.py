"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure, normalize_dom_text
from harness.runtime.types import Snapshot

_STAMP_RE = re.compile(r"\b(LC-\d+)\b")
_RECEIVER_LABELED_RE = re.compile(
    r"(?:tài\s+khoản\s+nhận(?:\s+cọc)?(?:\s+chính\s+thức)?[^\n:]{0,40}[:\s]+)(TK-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)",
    re.IGNORECASE,
)
_RECEIVER_WALLET_FALLBACK_RE = re.compile(r"\b(TK-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\b")
_COPY_SUFFIX_RE = re.compile(r"(?:Copy|Sao\s*chép)$")


def _clean_receiver_match(m: re.Match[str]) -> tuple[str, str]:
    """Tách hậu tố nút `Copy` bị `innerText` dính liền vào mã tài khoản (vd. `TK-THUVIEN-01Copy`)."""
    raw_val = m.group(1).strip()
    clean_val = _COPY_SUFFIX_RE.sub("", raw_val).strip()
    raw_exact = m.group(0)
    clean_exact = _COPY_SUFFIX_RE.sub("", raw_exact) if raw_val != clean_val else raw_exact
    return clean_val, clean_exact
_AMOUNT_LABELED_RE = re.compile(
    r"(?:mức\s+cọc(?:\s+quy\s+định)?|số\s+tiền\s+cọc(?:\s+quy\s+định)?|khoản\s+cọc(?:\s+quy\s+định)?)\s*:?\s*([\d][.\d,]*)\s*(?:đ|vnd)?",
    re.IGNORECASE,
)
_DRAWER_DIGIT_RE = re.compile(r"(?:ngăn\s+kệ\s+số|chữ\s+số\s+đầu)[^\d\n]{0,20}(\d)", re.IGNORECASE)
_UNLOCKED_STAMP_RE = re.compile(
    r"(?:ấn\s+bản\s+đang\s+cầm|xác\s+nhận\s+ấn\s+bản|mã\s+tem)[^A-Za-z0-9]{0,24}(LC-\d+)",
    re.IGNORECASE,
)

_LOCKED_PHRASES = (
    "đang khóa",
    "đang khoá",
    "chưa mở",
    "chưa bật được",
)
_UNLOCKED_PHRASES = (
    "đã mở khóa",
    "đã mở khoá",
    "mở khóa thành công",
    "mở khoá thành công",
    "đã mở thành công",
    "ấn bản đang cầm",
    "thẻ kho xác nhận",
    "hộp khóa đồng đã mở",
    "hộp khoá đồng đã mở",
)
_FORM_ROLES = frozenset({"textbox", "combobox", "checkbox", "radio"})
_ALERT_ERROR_HINTS = ("lỗi", "thiếu", "không hợp lệ", "từ chối", "thất bại", "mất kết nối", "quá hạn")


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    if isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
        uh.append({
            "key": key,
            "value": value,
            "status": "unverified",
            "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
        })
    elif isinstance(uh, dict):
        uh[key] = {
            "key": key,
            "value": value,
            "status": "unverified",
            "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
        }


def _pop_unverified(memory: dict[str, Any], key: str) -> str:
    """Lấy và xóa ứng viên theo `key` trong `unverified_hypotheses` khi đã được thăng cấp."""
    uh = memory.get("unverified_hypotheses")
    val = ""
    if isinstance(uh, list):
        kept = []
        for entry in uh:
            if isinstance(entry, dict) and entry.get("key") == key:
                val = str(entry.get("value") or val)
            else:
                kept.append(entry)
        uh[:] = kept
    elif isinstance(uh, dict):
        entry = uh.pop(key, None)
        if isinstance(entry, Mapping):
            val = str(entry.get("value") or "")
    return val


def _peek_unverified(memory: Mapping[str, Any], key: str) -> str:
    """Đọc giá trị ứng viên theo `key` trong `unverified_hypotheses` mà không xóa."""
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        for entry in reversed(uh):
            if isinstance(entry, Mapping) and entry.get("key") == key:
                return str(entry.get("value") or "")
    elif isinstance(uh, Mapping):
        entry = uh.get(key)
        if isinstance(entry, Mapping):
            return str(entry.get("value") or "")
    return ""


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
    demoted_reason: str = "",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    if not isinstance(memory.get("verified_facts"), dict):
        memory["verified_facts"] = {}
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    rec: dict[str, Any] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }
    if demoted_reason:
        rec["demoted_reason"] = demoted_reason
    memory["verified_facts"][key] = rec


def _has_active_verified(memory: Mapping[str, Any], key: str) -> bool:
    vf = memory.get("verified_facts")
    if not isinstance(vf, Mapping):
        return False
    entry = vf.get(key)
    if not isinstance(entry, Mapping):
        return False
    st = str(entry.get("status") or "verified_active").strip().casefold()
    return bool(entry.get("value")) and st not in ("needs_reverify", "unverified", "stale", "invalidated")


def _strip_alerts_from_text(text: str, alerts: list[str]) -> str:
    """Loại bỏ văn bản cảnh báo khỏi `text` trước khi trích dữ kiện Khay ví để tránh bắt nhầm số tiền trong câu báo lỗi."""
    cleaned = text
    for al in alerts:
        al_s = str(al or "").strip()
        if al_s:
            cleaned = cleaned.replace(al_s, " ")
    return cleaned


def _unlock_succeeded_in_progress(memory: Mapping[str, Any]) -> bool:
    """Kiểm tra `progress_log` khách quan của hạ tầng xem phòng Mục Lục vừa mở khóa thành công và chuyển phòng hay chưa."""
    prog = memory.get("progress_log")
    if not isinstance(prog, Mapping):
        return False
    rooms_completed = prog.get("rooms_completed")
    if not isinstance(rooms_completed, list) or not rooms_completed:
        return False
    tried = prog.get("tried_actions_log")
    if not isinstance(tried, list) or not tried:
        return False
    # Chỉ kiểm tra vài hành động gần nhất ngay trước khi chuyển phòng.
    for entry in reversed(tried[-5:]):
        if not isinstance(entry, Mapping):
            continue
        if not entry.get("ok") or str(entry.get("gate_verdict") or "ALLOW") != "ALLOW":
            continue
        act_type = str(entry.get("action_type") or "")
        name_norm = normalize_dom_text(entry.get("name") or "")
        room = str(entry.get("room") or "")
        if act_type == "set_lock_wheels":
            return True
        if any(tok in name_norm for tok in ("mở chốt", "mở khóa", "mở khoá")):
            return True
        if room == "m1" and "khóa" in name_norm:
            return True
    return False


def _form_values_complete(refs: list[Mapping[str, Any]], ctx: Mapping[str, Any] | None) -> bool:
    """Kiểm tra `ctx["form_values"]` đã điền đủ các trường đang hiện trên biểu mẫu mới dựng lại hay chưa."""
    if not isinstance(ctx, Mapping):
        return False
    fv = ctx.get("form_values")
    if not isinstance(fv, Mapping) or not fv:
        return False
    # Cần đủ 3 trường cốt lõi của biểu mẫu đặt cọc.
    if not all(str(fv.get(k) or "").strip() for k in ("artifact_stamp", "receiver", "amount")):
        return False
    # Nếu biểu mẫu mới có thêm combobox thứ 2 (vd. nguồn ví) hoặc checkbox (vd. cam kết), yêu cầu điền đủ.
    combobox_count = sum(1 for r in refs if r.get("role") == "combobox")
    if combobox_count >= 2 and not str(fv.get("wallet_source") or "").strip():
        return False
    has_checkbox = any(r.get("role") == "checkbox" for r in refs)
    if has_checkbox and not str(fv.get("return_pledge") or "").strip():
        return False
    return True


def _demote_ephemeral_form_state(memory: dict[str, Any], *, step: int, reason: str) -> None:
    """Hạ trạng thái biểu mẫu (`ephemeral`) sang `needs_reverify` mà giữ nguyên 100% sự thật bền (`durable`)."""
    vf = memory.get("verified_facts")
    if isinstance(vf, dict):
        for entry in vf.values():
            if isinstance(entry, dict) and entry.get("durability") == "ephemeral":
                entry["status"] = "needs_reverify"
                entry["demoted_reason"] = reason
    _put_verified(
        memory,
        "form_submission_ready",
        "form_needs_refill",
        durability="ephemeral",
        channel="action_result",
        step=step,
        status="needs_reverify",
        demoted_reason=reason,
    )
    memory["_form_dirty"] = True


def _restore_ephemeral_form_state(memory: dict[str, Any], *, step: int) -> None:
    """Khôi phục trạng thái biểu mẫu khi form mới đã sạch cảnh báo và sẵn sàng gửi."""
    _put_verified(
        memory,
        "form_submission_ready",
        "form_ready",
        durability="ephemeral",
        channel="action_result",
        step=step,
        status="verified_active",
    )
    memory["_form_dirty"] = False


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `progress_log`).

    Tách bạch sự thật bền (`durable`) khỏi giả thuyết chưa mở khóa (Nhóm A) và hạ trạng thái
    biểu mẫu tạm thời (`ephemeral`) sang `needs_reverify` khi trang báo lỗi/dựng lại form (Nhóm D).
    """
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = list(snapshot.get("refs") or [])
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()]
    statuses = [str(s) for s in (snapshot.get("statuses") or []) if str(s).strip()]
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)

    # Chỉ đọc chi tiết đang mở. Tên đồ vật ở nền cũng xuất hiện trong text.
    closeup = next((str(r.get("name", "")) for r in refs
                    if str(r.get("name", "")).startswith("Cất lại:")), "")
    if events["room_changed"]:
        memory.pop("room_notes", None)
    notes = memory.setdefault("room_notes", {})
    if "Hồ sơ" in closeup:
        year = re.search(r"Năm xuất bản\s*:?\s*(\d{4})\b", text, re.I)
        if year:
            notes["year"] = int(year.group(1))
    elif "quy chế" in closeup.casefold():
        notes["rules"] = text
    elif "tờ dặn" in closeup.casefold():
        # Giữ cả các dòng mô tả dấu niêm phong và đặc điểm loại trừ.
        body = _strip_alerts_from_text(text, alerts).split("✕ Cất lại")[-1].strip()
        body = re.split(r"\n\s*[—–]", body, maxsplit=1)[0]
        request = re.split(r"^[^\n]*?[:：]\s*", body, maxsplit=1)[-1].strip()
        if request:
            notes["request"] = request

    text_no_alerts = _strip_alerts_from_text(text, alerts)
    spine = re.search(r"vị trí\s+(\d+)\s+(LC-\d{2})\b", text_no_alerts, re.I) if closeup else None
    if spine:
        notes["inspected_slot"] = spine[1]
    # Cảnh báo có thể còn nguyên sau khi đóng hộp. Chỉ loại ứng viên
    # khi tổ hợp bị từ chối khớp cả thẻ và tem vừa đọc.
    lock_visible = any(str(r.get("name") or "").startswith("Mở chốt") for r in refs)
    if lock_visible and alerts:
        candidate = _peek_unverified(memory, "candidate_stamp")
        slot = notes.get("inspected_slot")
        facts = memory.get("verified_facts")
        digit = facts.get("drawer_digit") if isinstance(facts, Mapping) else None
        for alert in alerts:
            failed = re.search(r"tổ hợp (\d)-(\d)-(\d) chưa bật được chốt", alert, re.I)
            if (failed and slot and isinstance(digit, Mapping) and failed[1] == str(digit.get("value"))
                    and candidate == "LC-" + failed[2] + failed[3]):
                _pop_unverified(memory, "candidate_stamp")
                notes.setdefault("rejected_slots", []).append(slot)
                notes.pop("inspected_slot", None)
                break

    # Bảo toàn dữ kiện nạp sẵn khi chạy lẻ Quầy Thu Ngân (resume_memory).
    preset_stamp = str(memory.get("selected_stamp") or "").strip()
    if preset_stamp and not _has_active_verified(memory, "selected_stamp"):
        _put_verified(
            memory,
            "selected_stamp",
            preset_stamp,
            durability="durable",
            channel="harness_resume",
            step=0,
            status="verified_active",
        )

    text_norm = normalize_dom_text(text_no_alerts)
    statuses_norm = normalize_dom_text(" ".join(statuses))

    is_ledger_view = ("sổ giao dịch" in text_norm) and ("khay ví" not in text_norm) and ("thẻ ví" not in text_norm)
    is_wallet_view = ("khay ví" in text_norm) or ("thẻ ví" in text_norm) or ("tài khoản nhận" in text_norm)

    # 1. Trích dữ kiện bền từ Khay ví (tài khoản nhận cọc & mức cọc quy định) và Ngăn thẻ đồng.
    if is_wallet_view and not is_ledger_view:
        m_recv = _RECEIVER_LABELED_RE.search(text_no_alerts)
        if m_recv:
            recv_val, recv_exact = _clean_receiver_match(m_recv)
            _put_verified(
                memory,
                "wallet_receiver",
                recv_val,
                durability="durable",
                channel="dom_text",
                step=step,
                exact_text=recv_exact,
            )
            memory["wallet_receiver"] = recv_val
        elif ("khay ví" in text_norm) or ("thẻ ví" in text_norm):
            m_fb = _RECEIVER_WALLET_FALLBACK_RE.search(text_no_alerts)
            if m_fb:
                recv_val, recv_exact = _clean_receiver_match(m_fb)
                _put_verified(
                    memory,
                    "wallet_receiver",
                    recv_val,
                    durability="durable",
                    channel="dom_text",
                    step=step,
                    exact_text=recv_exact,
                )
                memory["wallet_receiver"] = recv_val

        m_amt = _AMOUNT_LABELED_RE.search(text_no_alerts)
        if m_amt:
            amt_digits = re.sub(r"\D", "", m_amt.group(1))
            if amt_digits:
                _put_verified(
                    memory,
                    "deposit_amount",
                    amt_digits,
                    durability="durable",
                    channel="dom_text",
                    step=step,
                    exact_text=m_amt.group(0),
                )
                memory["deposit_amount"] = amt_digits

    m_digit = _DRAWER_DIGIT_RE.search(text_no_alerts)
    if m_digit:
        _put_verified(
            memory,
            "drawer_digit",
            m_digit.group(1),
            durability="durable",
            channel="dom_text",
            step=step,
            exact_text=m_digit.group(0),
        )

    # 2. Nhóm A — Nâng cấp mã tem LC-xx có bằng chứng mở khóa đồng.
    has_locked_signal = any(p in text_norm for p in _LOCKED_PHRASES)
    has_unlocked_signal = (
        any(p in text_norm for p in _UNLOCKED_PHRASES)
        or any(p in statuses_norm for p in _UNLOCKED_PHRASES)
    )
    lock_opened_on_page = has_unlocked_signal and not has_locked_signal

    has_stamp_dropdown = any(
        r.get("role") == "combobox"
        and any(_STAMP_RE.search(str(opt)) for opt in (r.get("options") or []))
        for r in refs
    )

    if lock_opened_on_page:
        m_u = _UNLOCKED_STAMP_RE.search(text_no_alerts) or _STAMP_RE.search(text_no_alerts)
        if m_u:
            stamp_val = m_u.group(1)
            _put_verified(
                memory,
                "selected_stamp",
                stamp_val,
                durability="durable",
                channel="dom_text",
                step=step,
                exact_text=m_u.group(0),
            )
            memory["selected_stamp"] = stamp_val
            _pop_unverified(memory, "candidate_stamp")
        else:
            m_st = _STAMP_RE.search(" ".join(statuses))
            promoted_val = m_st.group(1) if m_st else _pop_unverified(memory, "candidate_stamp")
            if promoted_val:
                _put_verified(
                    memory,
                    "selected_stamp",
                    promoted_val,
                    durability="durable",
                    channel="action_result",
                    step=step,
                    exact_text=f"lock_opened:{promoted_val}",
                )
                memory["selected_stamp"] = promoted_val
    elif not has_stamp_dropdown and not is_ledger_view and not lock_visible:
        # Cận cảnh ấn bản khi ổ khóa chưa mở: chỉ ghi vào ngăn giả thuyết chưa kiểm chứng.
        # Không lấy mã ví dụ trong tờ dặn hay hướng dẫn trên hộp thay cho tem gáy.
        m_cand = _STAMP_RE.search(spine[2] if spine else text_no_alerts)
        if "tờ dặn" in closeup.casefold():
            m_cand = None
        if m_cand and not _has_active_verified(memory, "selected_stamp"):
            _put_unverified(
                memory,
                "candidate_stamp",
                m_cand.group(1),
                step=step,
                exact_text=m_cand.group(0),
                channel="dom_text",
            )

    # Trong lượt chạy thật 4 phòng, mở khóa đồng thành công chuyển thẳng sang phòng kế (`room_changed=True`):
    # chỉ thăng cấp `candidate_stamp` khi `progress_log` xác nhận phòng trước vừa hoàn tất thao tác mở khóa.
    if (
        events["room_changed"]
        and not _has_active_verified(memory, "selected_stamp")
        and _peek_unverified(memory, "candidate_stamp")
        and _unlock_succeeded_in_progress(memory)
    ):
        promoted = _pop_unverified(memory, "candidate_stamp")
        if promoted:
            _put_verified(
                memory,
                "selected_stamp",
                promoted,
                durability="durable",
                channel="action_result",
                step=step,
                exact_text=f"m1_unlock_room_advanced:{promoted}",
            )
            memory["selected_stamp"] = promoted

    # 3. Nhóm D — Hạn dùng trạng thái biểu mẫu khi có alert / form_rebuilt / aria_invalid.
    has_form_controls = any(r.get("role") in _FORM_ROLES for r in refs)
    has_aria_invalid = any(bool(r.get("aria_invalid")) for r in refs)
    ctx_form_rebuilt = bool((ctx or {}).get("form_rebuilt"))
    fresh_rebuild_or_alert = events["form_rebuilt"] or ctx_form_rebuilt or events["alert_appeared"]
    refilled_on_current_form = (not fresh_rebuild_or_alert) and has_form_controls and _form_values_complete(refs, ctx)

    form_invalidated = fresh_rebuild_or_alert or (
        (has_aria_invalid or (bool(alerts) and has_form_controls)) and not refilled_on_current_form
    )

    if form_invalidated:
        _demote_ephemeral_form_state(memory, step=step, reason="form_rebuilt_or_alert")
    elif memory.get("_form_dirty"):
        # Khôi phục trạng thái biểu mẫu khi form mới đã điền lại đủ trường, sạch cảnh báo hoặc chuyển phòng.
        clean_status = bool(statuses) and not any(h in statuses_norm for h in _ALERT_ERROR_HINTS)
        if events["room_changed"] or clean_status or refilled_on_current_form:
            _restore_ephemeral_form_state(memory, step=step)

    return memory
