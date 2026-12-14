"""Chọn thao tác từ nhãn giao diện và dữ kiện của phiên. Bỏ qua khi thiếu bằng chứng."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import RefItem


def _button(refs: list[RefItem], pattern: str) -> RefItem | None:
    hits = [r for r in refs if r.get("role") == "button" and re.search(pattern, r.get("name", ""), re.I)]
    return hits[0] if len(hits) == 1 else None


def _action(item: RefItem | None, value: str = "") -> dict[str, Any] | None:
    if not item or not item.get("ref"):
        return None
    types = {"button": "click_ref", "combobox": "select_ref", "textbox": "fill_ref", "checkbox": "check_ref"}
    role = item.get("role", "")
    if role not in types or (role == "combobox" and value not in item.get("options", [])):
        return None
    result = {"type": types[role], "ref": item["ref"], "region": item.get("region", ""),
              "reason": "Thao tác theo nhãn và dữ kiện đã đọc của phiên"}
    if value:
        result["value"] = value
    return result


def _check_in(refs, fields, filled, trusted, history):
    password = fields["password"]
    region = password.get("region")
    if not region or any(fields[k].get("region") != region for k in ("member_id", "booking")):
        return None
    for key, source in (("member_id", "member_id"), ("booking", "booking_code")):
        if not trusted.get(source):
            return None
        if filled.get(key) != trusted[source]:
            return _action(fields[key], trusted[source])
    # Runtime không lưu mật khẩu trong form_values. Chỉ kiểm tra thao tác ngay trước đó.
    previous = history[-1] if history else {}
    if (previous.get("action_type") != "fill_ref" or not previous.get("ok")
            or previous.get("fingerprint") != password.get("fingerprint")):
        return _action(password, "{{VAULT_PASSWORD}}")
    submit = _button([r for r in refs if r.get("region") == region], "^Xác thực|^Đăng nhập")
    return _action(submit)


def _preservation(notes, fields, filled, refs):
    year = notes.get("year")
    if not year:
        return _action(_button(refs, "^Hồ sơ ấn bản"))
    if not notes.get("rules"):
        return _action(_button(refs, "^Bảng quy chế"))
    if "package" not in fields:
        return _action(_button(refs, "^Trạm điều khiển"))

    # Dùng mốc và tên lựa chọn đang niêm yết. Quy chế lạ hoặc mâu thuẫn để model đọc.
    pattern = r"(trước|từ)\s+năm\s+(\d{4})(?:\s+trở đi)?\s*:\s*dùng\s+([^,\n]+),\s*nhận tại\s+([^\n.]+)"
    matches = []
    for relation, threshold, package, cabinet in re.findall(pattern, notes["rules"], re.I):
        if (year < int(threshold)) == (relation.casefold() == "trước"):
            matches.append((package.strip(), cabinet.strip()))
    if len(matches) != 1:
        return None
    package, cabinet = matches[0]
    if filled.get("package") != package or "cabinet" not in fields:
        return _action(fields["package"], package)
    if filled.get("cabinet") != cabinet:
        return _action(fields["cabinet"], cabinet)
    activate = [r for r in refs if re.search("kích hoạt|mở khóa", r.get("region", ""), re.I)]
    return _action(_button(activate, "^Xác nhận$"))


def _catalog(notes, facts, memory, refs, close, route, prompt):
    pull = _button(refs, "^Kéo ngăn thẻ")
    if pull:
        return _action(pull)
    unlock = _button(refs, "^Mở chốt")
    if close and not unlock:
        return _action(close)
    if not notes.get("request"):
        return _action(_button(refs, "Tờ dặn"))
    if not facts.get("drawer_digit"):
        return _action(_button(refs, "Ngăn thẻ"))
    candidates = memory.get("unverified_hypotheses", [])
    if isinstance(candidates, Mapping):
        candidates = candidates.values()
    if any(isinstance(c, Mapping) and c.get("key") == "candidate_stamp" for c in candidates):
        return _action(unlock or _button(refs, "Hộp kho[áa]"))
    if close:
        return _action(close)
    if not any(r.get("role") == "img" and "vị trí" in r.get("name", "").casefold() for r in refs):
        return _action(_button(refs, "^Đèn\\b"))
    block = re.search(r"<route_and_tools>\s*(.*?)\s*</route_and_tools>", prompt, re.S)
    if not block:
        return None
    try:
        tools = json.loads(block.group(1))
    except ValueError:
        return None
    if not isinstance(tools, dict):
        return None
    slot = re.match(r"SLOT_(\d+)\b", str(tools.get("vision_shelf_result", "")))
    if slot:
        rejected = notes.get("rejected_slots", [])
        if slot.group(1) in rejected:
            if not route.get("use_visual_decision") or notes.get("rechecked"):
                return {"type": "done", "reason": "Kết quả ảnh vẫn trùng tem bị từ chối, dừng để tránh thử mò"}
            return {"type": "visual_triage_shelf",
                    "query": notes["request"] + f"\nLoại trừ SLOT_{slot[1]} vì tem đã bị từ chối. Đối chiếu lại các ảnh còn lại.",
                    "reason": "Đọc lại kệ sau khi chốt bác bỏ tem"}
        return _action(_button(refs, rf"vị trí\s+{slot.group(1)}$"))
    if route.get("use_visual_decision") and tools.get("visual_triage_shelf_available"):
        return {"type": "visual_triage_shelf", "query": notes["request"], "reason": "Đối chiếu bìa với tờ dặn"}
    return None


def _deposit(facts, fields, filled, refs, close):
    if close and "khay ví" in close["name"].casefold():
        return _action(close)
    if not facts.get("wallet_receiver") or not facts.get("deposit_amount"):
        return _action(_button(refs, "^Khay ví"))
    if not close:
        return _action(_button(refs, "^Máy thu ngân"))
    for field, key in (("artifact_stamp", "selected_stamp"), ("receiver", "wallet_receiver"), ("amount", "deposit_amount")):
        if not facts.get(key) or field not in fields:
            return None
        if filled.get(field) != facts[key]:
            return _action(fields[field], facts[key])
    if "wallet_source" in fields and not filled.get("wallet_source"):
        sources = [s for s in fields["wallet_source"].get("options", []) if re.search("ví thành viên", s, re.I)]
        return _action(fields["wallet_source"], sources[0]) if len(sources) == 1 else None
    pledge = fields.get("return_pledge")
    if pledge and not pledge.get("checked"):
        return _action(pledge)
    return _action(_button(refs, "^Thanh toán cọc$"))


def propose_action(refs, fields, facts, ctx, route, prompt, history):
    if any(r.get("in_dialog") for r in refs):
        return None
    # Ref cũ chưa thực thi. Phân giải lại duy nhất một lần trên ảnh chụp mới.
    if ctx.get("consecutive_failures") and not (
        ctx.get("consecutive_failures") == 1 and history
        and history[-1].get("error_code") == "STALE_REF"
        and history[-1].get("action_type") == "click_ref"
        and history[-1].get("room") == "m1"
    ):
        return None
    memory = ctx.get("memory") or {}
    notes = memory.get("room_notes") or {}
    filled = ctx.get("form_values") or {}
    close = _button(refs, "^Cất lại:")
    if {"member_id", "booking", "password"} <= fields.keys() and _button(refs, "^Trạm kiểm thẻ"):
        return _check_in(refs, fields, filled, ctx.get("trusted") or {}, history)
    if _button(refs, "^Trạm điều khiển") and _button(refs, "^Bảng quy chế"):
        if close and re.search("hồ sơ|quy chế", close["name"], re.I):
            return _action(close)
        return _preservation(notes, fields, filled, refs)
    props = [r for r in refs if r.get("region") == "Căn phòng"] or refs
    if _button(props, "Ngăn thẻ") and _button(props, "Tờ dặn"):
        return _catalog(notes, facts, memory, refs, close, route, prompt)
    if _button(refs, "^Khay ví") and _button(refs, "^Máy thu ngân"):
        return _deposit(facts, fields, filled, refs, close)
    return None
