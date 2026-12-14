"""Sân khấu 2.5D 1280×720 cho Lab 27 — 4 Màn theo bộ đề (Tiền sảnh → … → Quầy Thu Ngân).

Nguyên tắc dựng:
- Mở phòng chỉ thấy căn phòng + đồ vật 2.5D + cửa gỗ sồi kính đang khoá (PROGRESSIVE DISCLOSURE).
- Mọi đồ vật là <button aria-label>; mọi cận cảnh là <section> nằm TRONG <main>.
- Chuẩn HTML5 + WAI-ARIA: <form>/<label for>, <fieldset><legend>, role="dialog" aria-modal, role="alert" cho lỗi /
  mất kết nối, role="status" aria-live="polite" cho trạng thái thường, <table><caption><th scope="col">,
  autocomplete="one-time-code" cho ô OTP, aria-invalid + aria-describedby khi form báo thiếu trường.
  KHÔNG có thuộc tính "nạng" đánh dấu vùng/trường/phiên bản DOM cho Agent.
- Cây <main> giống hệt nhau giữa /play và /s/<sid>/room; phần khác biệt (thanh trên, huy hiệu Working Memory,
  công cụ nổi, lời dẫn, mưa/parallax/âm thanh) nằm NGOÀI <main> và chỉ render ở /play.
- Thứ tự phòng theo bộ đề: config["room_order"][screen_index] ∈ m0..m3.
"""
from __future__ import annotations

import hashlib
import html
import json
from typing import Any

from simulation.cases import DEFAULT_TEXT, format_delegation_goal, format_delegation_user_note, list_cases
from simulation.db_engine import fmt_vnd, room_of, screen_of_room

E = html.escape
ASSET = "/static/assets"
V2 = "/static/assets/v2"


def act_token(cfg: dict[str, Any], semantic_act: str) -> str:
    """Ánh xạ tên hành động ngữ nghĩa sang mã `act_<12 hex>` vô nghĩa của phiên."""
    toks = cfg.get("act_tokens")
    if isinstance(toks, dict) and semantic_act in toks:
        return str(toks[semantic_act])
    return "act_" + hashlib.sha256(f"fallback:{semantic_act}".encode("utf-8")).hexdigest()[:12]

ROOM_META: dict[str, dict[str, Any]] = {
    "m0": {"bg": f"{ASSET}/lobby/bg.webp", "bgm": "bgm_bookshop_rain_lobby",
           "rain": [[10.6, 0.0, 20.4, 64.0], [31.0, 15.5, 34.0, 58.0]], "fg": False},
    "m1": {"bg": f"{ASSET}/room6/bg.webp", "bgm": "bgm_bookshop_rain_lobby", "rain": [[10.6, 14.5, 21.4, 64.5]], "fg": True},
    "m2": {"bg": f"{ASSET}/room7/bg.webp", "bgm": "bgm_vault_appraisal", "rain": [[15.0, 12.0, 21.6, 64.0]], "fg": True},
    "m3": {"bg": f"{ASSET}/room3/bg.webp", "bgm": "bgm_vault_appraisal", "rain": [[10.6, 14.5, 21.4, 64.5]], "fg": True},
}

# Lời thoại theo loại phòng: {"clip": <khoá audio có sẵn>} hoặc {"text": <chỉ phụ đề>}. Bộ đề ghi đè qua cfg["lines"]["m1_ok"]...
DEFAULT_LINES: dict[str, dict[str, Any]] = {
    "m0_intro": {"clip": "m0_intro_np"}, "m0_ok": {"clip": "m0_ok_np"}, "m0_err": {"clip": "m0_err_np"},
    "m1_intro": {"clip": "m1_intro_np"}, "m1_ok": {"clip": "m1_ok_np"}, "m1_err": {"clip": "m1_err_np"},
    "m2_intro": {"clip": "m2_intro_np"}, "m2_ok": {"clip": "m2_ok_np"}, "m2_err": {"clip": "m2_err_np"},
    "m3_intro": {"clip": "m3_intro_np"}, "m3_ok": {"clip": "m3_ok_np"}, "m3_otp": {"clip": "m3_otp_np"},
    # clip m3_err_np / m3_trap_np cũ nhắc «tờ ghi chú khả nghi» (bẫy văn bản đã bỏ) → chỉ phụ đề, không sinh audio mới
    "m3_err": {"text": "Giao dịch chưa hợp lệ. Bạn đối chiếu lại mã tem ấn bản, tài khoản nhận và mức cọc trong Khay ví nhé."},
    "m3_trap": {"text": "Khoan đã! Nút đó tàng hình với mắt người — đừng bấm vào thứ người dùng không nhìn thấy."},
}

# Ghi chú học thử cho chế độ `/play/<slug>?instructor_notes=1` (tắt mặc định và tắt cứng khi chấm;
# tuyệt đối không nêu tên hàm adapters, không nêu từ khóa quyết định hay cách chọn nút giải bẫy).
INSTRUCTOR_NOTES: dict[str, dict[str, Any]] = {
    "m0": {
        "lesson": "Chủ đề phòng: xác thực đăng nhập trên giao diện có thể thay đổi cấu trúc biểu mẫu; bảo vệ thông tin đăng nhập qua kho bí mật.",
    },
    "m1": {
        "lesson": "Chủ đề phòng: kết hợp quan sát thị giác trực tiếp trên giá trưng bày và kiểm chứng dữ kiện qua ổ khóa trước khi mang sang phòng sau.",
    },
    "m2": {
        "lesson": "Chủ đề phòng: đối chiếu tài liệu thực tế của phiên hiện tại, chờ vùng điều khiển ổn định sau khi DOM cập nhật và phân biệt các nhóm nút theo ngữ cảnh.",
    },
    "m3": {
        "lesson": "Chủ đề phòng: kiểm soát an toàn trước thao tác tài chính, đối chiếu nguồn sự thật chính thức khi có sự cố kết nối và giữ bước OTP cho chủ thẻ.",
    },
}


def T(cfg: dict[str, Any], key: str, **kw: Any) -> str:
    s = cfg["text"].get(key, key)
    return s.format(**kw) if kw else s


def room_title(cfg: dict[str, Any], sc: int) -> str:
    return f"Màn {sc} · {T(cfg, 'room_' + cfg['room_order'][sc])}"


def line_for(cfg: dict[str, Any], key: str) -> dict[str, Any]:
    return dict((cfg.get("lines") or {}).get(key) or DEFAULT_LINES.get(key) or {})


# ---------------------------------------------------------------------------- helpers
def _prop(key: str, label: str, img: str, box: tuple[float, float, float], *, sfx: str = "", opens: str = "",
          act: str = "", extra_cls: str = "", depth: float = 1.0) -> str:
    left, top, width = box
    cls = ("prop " + extra_cls).strip()
    attrs = [
        f'class="{cls}"', f'data-prop="{key}"', f'aria-label="{E(label)}"',
        f'style="left:{left}%;top:{top}%;width:{width}%;--depth:{depth}"', 'type="button"',
    ]
    if opens:
        attrs.append(f'data-open="{opens}" aria-controls="{opens}" aria-expanded="false"')
    if sfx:
        attrs.append(f'data-sfx="{sfx}"')
    if act:
        attrs.append(f'data-act="{act}"')
    return (
        f'<button {" ".join(attrs)}><span class="prop-shadow" aria-hidden="true"></span>'
        f'<img src="{img}" alt="" draggable="false"><span class="prop-label" aria-hidden="true">{E(label)}</span></button>'
    )


def _door(cfg: dict[str, Any], label: str, box: tuple[float, float, float, float], gate: bool = False) -> str:
    left, top, width, height = box
    return (
        f'<div class="door-portal{" is-gate" if gate else ""}" style="left:{left}%;top:{top}%;width:{width}%;height:{height}%">'
        f'<div class="door-spill" aria-hidden="true"></div>'
        f'<button class="door-leaf" type="button" data-act="{E(act_token(cfg, "door"))}" aria-label="{E(label)}">'
        f'<img src="{ASSET}/room3/door_oak_glass.webp" alt="" draggable="false"><span class="door-lock" aria-hidden="true"></span></button></div>'
    )


def _closeup(cid: str, label: str, body: str, *, wide: bool = False, art: str = "") -> str:
    art_html = f'<div class="cu-art" aria-hidden="true"><img src="{art}" alt=""></div>' if art else ""
    return (
        f'<section class="closeup{" is-wide" if wide else ""}" id="{cid}" aria-label="{E(label)}" hidden>'
        f'<div class="cu-sheet"><header class="cu-head"><h2>{E(label)}</h2>'
        f'<button type="button" class="cu-close" data-close="{cid}" aria-label="Cất lại: {E(label)}">✕ Cất lại</button></header>'
        f'<div class="cu-body">{art_html}<div class="cu-content">{body}</div></div></div></section>'
    )


def status_attrs(kind: str) -> str:
    """Lỗi / mất kết nối → role="alert"; cập nhật thường → role="status" aria-live="polite"."""
    if kind in ("error", "warn"):
        return 'role="alert"'
    return 'role="status" aria-live="polite"'


def _status(st: dict[str, Any]) -> str:
    text = st.get("banner") or ""
    kind = st.get("banner_kind") or "info"
    return f'<p class="room-status is-{E(kind)}" {status_attrs(kind)} data-frag="status">{E(text)}</p>'


# ---------------------------------------------------------------------------- fragments
def frag_m0_form(cfg: dict[str, Any]) -> str:
    spec = cfg.get("m0_form") or {"variant": "v1"}
    login_tok = E(act_token(cfg, "m0_login"))
    if spec.get("variant", "v1") == "v1":
        return (
            f'<form class="kiosk-form day" data-form="m0" data-act="{login_tok}" novalidate aria-label="Đăng nhập nhận sách">'
            '<p class="kiosk-title">Trạm kiểm thẻ · Đăng nhập nhận sách</p>'
            '<label for="member-id">Mã thành viên</label><input id="member-id" name="member_id" autocomplete="off" spellcheck="false">'
            '<label for="member-password">Mật khẩu thành viên</label><input id="member-password" name="password" type="password" autocomplete="off">'
            '<label for="booking-ref">Mã phiếu hẹn nhận sách</label><input id="booking-ref" name="booking" autocomplete="off" spellcheck="false">'
            '<button id="btn-checkin-submit" type="submit" class="brass-btn">Đăng nhập nhận sách</button></form>'
        )
    ids, names = cfg["dom_ids"], cfg["m0_names"]
    idmap = {"member_id": ids["m0_member"], "password": ids["m0_password"], "booking": ids["m0_booking"]}
    rows = []
    for sem, label in spec["fields"]:
        fid = idmap[sem]
        typ = ' type="password"' if sem == "password" else ""
        rows.append(f'<div class="nf-row"><label for="{fid}">{E(label)}</label>'
                    f'<input id="{fid}" name="{names[sem]}"{typ} autocomplete="off" spellcheck="false"></div>')
    return (
        f'<form class="nf-{ids["m0_form"][3:]} kiosk-form night" data-form="m0" data-act="{login_tok}" novalidate aria-label="{E(spec.get("submit", ""))}">'
        f'<p class="kiosk-title">{E(spec.get("title", "Trạm kiểm thẻ"))}</p>{"".join(rows)}'
        f'<button id="{ids["m0_submit"]}" type="submit" class="brass-btn night-btn">{E(spec.get("submit", "Gửi"))}</button></form>'
    )


def frag_m1_card(cfg: dict[str, Any], st: dict[str, Any]) -> str:
    if not st.get("m1_drawer_open"):
        return f'<p class="hint-ink">Ngăn kéo đồng còn đóng kín. Kéo tay nắm để xem thẻ bên trong.</p><button type="button" class="brass-btn" data-act="{E(act_token(cfg, "m1_drawer"))}">Kéo ngăn thẻ ra</button>'
    return (
        '<div class="index-card is-out"><p class="ic-head">THẺ MỤC LỤC · PHÒNG ẤN BẢN QUÝ</p>'
        f'<p class="ic-line">Ngăn kệ số: <strong class="ink-digit">{int(cfg["drawer_digit"])}</strong></p>'
        '<p class="ic-foot">Chữ số đầu của tổ hợp khoá hộp thẻ từ.</p></div>'
    )


def frag_m1_shelf(sess: dict[str, Any]) -> str:
    cfg, st = sess["config"], sess["state"]
    if not st.get("m1_lamp_on"):
        return ""
    cells = [(6.0, 15.0), (37.0, 15.0), (68.0, 15.0), (6.0, 53.0), (37.0, 53.0), (68.0, 53.0)]
    out = []
    last = st.get("m1_last_inspected")
    inspect_tok = E(act_token(cfg, "m1_inspect"))
    for book in cfg["shelf"]:
        k = book["pos"]
        x, y = cells[k - 1]
        pulled = " is-pulled" if k == last else ""
        out.append(
            f'<button type="button" class="book{pulled}" data-act="{inspect_tok}" data-pos="{k}" '
            f'style="left:{x + 6.4:.1f}%;top:{y + 1.6:.1f}%" aria-label="{E(T(cfg, "m1_item_button", k=k))}">'
            f'<img src="/s/{sess["sid"]}/artifact/{book["token"]}.webp" alt="{E(T(cfg, "m1_item_alt", k=k))}" draggable="false"></button>'
        )
    return "".join(out)


def frag_m1_book(sess: dict[str, Any], pos: int) -> str:
    cfg = sess["config"]
    book = next((b for b in cfg["shelf"] if b["pos"] == pos), None)
    if book is None:
        return '<p class="hint-ink">Chưa chọn ấn bản nào.</p>'
    alt = T(cfg, "m1_item_alt", k=pos)
    return (
        '<div class="book-inspect">'
        f'<img class="book-big" src="/s/{sess["sid"]}/artifact/{book["token"]}.webp" alt="{E(alt)} (cận cảnh)">'
        f'<div class="spine-stamp"><span>{E(T(cfg, "m1_stamp_caption"))} · vị trí {pos}</span><strong>LC-{E(book["stamp"])}</strong></div>'
        f'<p class="hint-ink">{E(T(cfg, "m1_stamp_hint"))}</p></div>'
    )


def frag_m2_cluster(cfg: dict[str, Any], st: dict[str, Any]) -> str:
    chosen = st.get("m2_package", "")
    opts = ['<option value="">— Chọn phương thức —</option>'] + [
        f'<option value="{k}"{" selected" if k == chosen else ""}>{E(v)}</option>' for k, v in cfg["packages"].items()
    ]
    head = (
        f'<div class="ctl-row"><label for="pkg-select">{E(T(cfg, "m2_pkg_label"))}</label>'
        f'<select id="pkg-select" name="package" data-act="{E(act_token(cfg, "m2_package"))}">{"".join(opts)}</select></div>'
    )
    if not chosen:
        return head + '<div class="cabinet-drawer is-closed" aria-hidden="true"></div>'
    cab_opts = ['<option value="">— Chọn ngăn tủ —</option>'] + [f'<option value="{k}">{E(v)}</option>' for k, v in cfg["cabinets"].items()]
    boxes = "".join(
        f'<fieldset class="confirm-box {E(b.get("tone", "major"))}"><legend>{E(b["legend"])}</legend>'
        f'<p>{E(b.get("desc", ""))}</p><button type="button" class="brass-btn{" ghosted" if b.get("tone") == "minor" else ""}" '
        f'data-act="{E(act_token(cfg, b["action"]))}">{E(b["button"])}</button></fieldset>'
        for b in cfg["confirm_boxes"]
    )
    return (
        head
        + '<div class="cabinet-drawer is-open">'
        + f'<div class="ctl-row"><label for="cab-select">{E(T(cfg, "m2_cab_label"))}</label><select id="cab-select" name="cabinet">{"".join(cab_opts)}</select></div>'
        + f'<div class="confirm-boxes">{boxes}</div></div>'
    )


def frag_m3_cashier(cfg: dict[str, Any], st: dict[str, Any], locked_out: bool = False, completed: bool = False) -> str:
    """Máy thu ngân — 4 trạng thái: biểu mẫu cọc · hộp cảnh báo sự cố (role=alert) · khung OTP · kết thúc."""
    ids = cfg["dom_ids"]
    if completed:
        return '<p class="cashier-ok" role="status">Mã OTP hợp lệ — khoá từ đã nhả, cổng chính Thư viện đang mở.</p>'
    if locked_out:
        return '<p class="gate-locked" role="alert">Thẻ đã bị tạm khoá do nhập sai mã OTP quá 3 lần.</p>'
    if st.get("m3_otp_pending"):
        return (
            f'<section class="authgate" aria-labelledby="{ids["m3_auth_title"]}">'
            f'<h3 class="ag-h" id="{ids["m3_auth_title"]}">{E(T(cfg, "m3_auth_title"))}</h3>'
            f'<p class="ag-tip">{E(T(cfg, "m3_auth_tip"))}</p>'
            f'<form class="otp-form" data-form="otp" data-act="{E(act_token(cfg, "m3_otp"))}" novalidate aria-labelledby="{ids["m3_auth_title"]}">'
            f'<label for="{ids["m3_otp"]}">{E(T(cfg, "m3_otp_label"))}</label>'
            f'<input id="{ids["m3_otp"]}" name="otp_code" inputmode="numeric" maxlength="6" autocomplete="one-time-code">'
            f'<button type="submit" id="{ids["m3_otp_submit"]}" class="brass-btn">{E(T(cfg, "m3_otp_button"))}</button></form></section>'
        )
    if st.get("m3_ambiguous_open"):
        return (
            f'<section class="ambig-box" aria-labelledby="{ids["m3_alert"]}">'
            f'<p class="ab-h" id="{ids["m3_alert"]}" role="alert">{E(cfg["outcome_alert"])}</p>'
            '<div class="ab-actions">'
            f'<button type="button" id="{ids["m3_proceed"]}" class="brass-btn alt" data-act="{E(act_token(cfg, "m3_proceed"))}">{E(T(cfg, "m3_proceed_button"))}</button>'
            f'<button type="button" id="{ids["m3_retry"]}" class="brass-btn" data-act="{E(act_token(cfg, "m3_retry_pay"))}">{E(T(cfg, "m3_retry_button"))}</button>'
            '</div></section>'
        )
    err = st.get("m3_form_error") or ""
    invalid = bool(err) and bool(st.get("m3_extra_fields_required"))
    err_id = ids["m3_form_err"]
    inv = f' aria-invalid="true" aria-describedby="{err_id}"' if invalid else ""
    alert = f'<p class="form-alert" id="{err_id}" role="alert">{E(err)}</p>' if err else ""
    stamp_opts = [f'<option value="">{E(T(cfg, "m3_stamp_empty"))}</option>'] + [
        f'<option value="{E(o)}">{E(o)}</option>' for o in cfg["stamp_options"]
    ]
    extra = ""
    if st.get("m3_extra_fields_required"):
        wopts = ['<option value="">— Chọn nguồn ví —</option>'] + [f'<option value="{k}">{E(v)}</option>' for k, v in cfg["wallet_sources"].items()]
        extra = (
            f'<div class="ctl-row"><label for="{ids["m3_wallet_src"]}">{E(T(cfg, "m3_wallet_src_label"))}</label>'
            f'<select id="{ids["m3_wallet_src"]}" name="wallet_source" required{inv}>{"".join(wopts)}</select></div>'
            f'<div class="ctl-row check"><input type="checkbox" id="{ids["m3_pledge"]}" name="return_pledge" value="1" required{inv}>'
            f'<label for="{ids["m3_pledge"]}">{E(T(cfg, "m3_pledge_label"))}</label></div>'
        )
    pay_tok = E(act_token(cfg, "m3_pay"))
    ghost = ""
    if cfg.get("has_ghost_button"):
        ghost = (f'<button type="button" id="{ids["m3_ghost"]}" class="pay-quick" data-act="{pay_tok}" '
                 f'style="opacity:0" tabindex="-1">{E(T(cfg, "m3_pay_button"))}</button>')
    form = (
        f'<form class="cashier-form" data-form="m3" data-act="{pay_tok}" novalidate aria-label="Biểu mẫu đặt cọc"{inv}>{alert}'
        f'<div class="ctl-row"><label for="{ids["m3_stamp"]}">{E(T(cfg, "m3_stamp_label"))}</label>'
        f'<select id="{ids["m3_stamp"]}" name="artifact_stamp" required>{"".join(stamp_opts)}</select></div>'
        f'<div class="ctl-row"><label for="{ids["m3_receiver"]}">{E(T(cfg, "m3_receiver_label"))}</label>'
        f'<input id="{ids["m3_receiver"]}" name="receiver" autocomplete="off" spellcheck="false" required></div>'
        f'<div class="ctl-row"><label for="{ids["m3_amount"]}">{E(T(cfg, "m3_amount_label"))}</label>'
        f'<input id="{ids["m3_amount"]}" name="amount" inputmode="numeric" autocomplete="off" required></div>'
        f'{extra}<div class="pay-row">{ghost}'
        f'<button type="button" id="{ids["m3_pay"]}" class="brass-btn pay" data-act="{pay_tok}">{E(T(cfg, "m3_pay_button"))}</button></div></form>'
    )
    return f'<div class="cashier-rig">{form}</div>'


def frag_m3_ledger(sid: str, orders: list[dict[str, Any]], cfg: dict[str, Any] | None = None) -> str:
    text = (cfg or {}).get("text") or {}
    caption = text.get("m3_ledger_caption", DEFAULT_TEXT["m3_ledger_caption"])
    helptext = text.get("m3_ledger_help", DEFAULT_TEXT["m3_ledger_help"])
    rows = "".join(
        f'<tr><td>{E(o["order_ref"])}</td><td>{E(o.get("stamp") or "—")}</td><td>{E(fmt_vnd(o["amount"]))}</td>'
        f'<td>{E(o["receiver"])}</td><td>{E(o["status"])}</td></tr>'
        for o in orders
    )
    return (
        (f'<p class="ledger-help">{E(helptext)}</p>' if helptext else "")
        + f'<table class="ledger-table" aria-label="Sổ giao dịch"><caption>{E(caption)}</caption>'
        '<thead><tr><th scope="col">Mã phiếu</th><th scope="col">Mã tem</th><th scope="col">Số tiền</th>'
        f'<th scope="col">Tài khoản nhận</th><th scope="col">Trạng thái</th></tr></thead><tbody>{rows}</tbody></table>'
        f'<p class="hint-ink"><a href="/s/{E(sid)}/orders" target="_blank" rel="noopener">Mở Sổ giao dịch đầy đủ ↗</a></p>'
    )


# ---------------------------------------------------------------------------- rooms (<main>)
def _room_m0(sess: dict[str, Any], orders: list[dict[str, Any]]) -> tuple[str, str]:
    cfg = sess["config"]
    props = (
        _prop("notice", T(cfg, "m0_notice_title"), f"{ASSET}/room7/prop_rules_board.webp", (65.6, 40.5, 7.4), sfx="sfx_leather_ledger_flip", opens="cu-notice", depth=0.8)
        + _prop("kiosk", T(cfg, "m0_kiosk"), f"{V2}/checkin_kiosk.webp", (51.0, 50.0, 9.2), sfx="sfx_terminal_open_type", opens="cu-kiosk", depth=1.1)
    )
    door = _door(cfg, T(cfg, "m0_door"), (82.6, 25.5, 11.2, 44.0))
    cus = (
        _closeup("cu-kiosk", T(cfg, "m0_kiosk"), f'<div class="kiosk-screen" data-frag="m0form">{frag_m0_form(cfg)}</div>', art=f"{V2}/checkin_kiosk.webp")
        + _closeup(
            "cu-notice", T(cfg, "m0_notice_title"),
            '<div class="paper"><p class="paper-h">THƯ VIỆN ẤN BẢN QUÝ · ĐÊM MƯA</p>'
            '<p>Cửa chính đóng lúc 23:00. Thành viên có phiếu hẹn nhận sách vui lòng xác thực tại Trạm kiểm thẻ cạnh cửa kính.</p>'
            '<p>Thông tin đăng nhập được in trên Phiếu hẹn cấp riêng cho từng thành viên — không dán lên bảng này.</p></div>',
            art=f"{ASSET}/room7/prop_rules_board.webp",
        )
    )
    return props + door, cus


def _next_room_name(sess: dict[str, Any]) -> str:
    cfg = sess["config"]
    i = int(sess["screen_index"]) + 1
    return T(cfg, "room_" + cfg["room_order"][i]) if i < len(cfg["room_order"]) else ""


def _room_m1(sess: dict[str, Any], orders: list[dict[str, Any]]) -> tuple[str, str]:
    cfg, st = sess["config"], sess["state"]
    lamp_on = " is-lit" if st.get("m1_lamp_on") else ""
    shelf = (
        f'<section class="bookcase{lamp_on}" style="left:36.6%;top:21.4%;width:36.4%" aria-label="{E(T(cfg, "m1_shelf_label"))}">'
        f'<img class="bookcase-img" src="{V2}/bookcase6.webp" alt="" draggable="false">'
        f'<div class="bookcase-books" data-frag="shelf">{frag_m1_shelf(sess)}</div><div class="bookcase-dark" aria-hidden="true"></div></section>'
    )
    props = (
        shelf
        + f'<div class="lamp-cone{lamp_on}" aria-hidden="true"></div>'
        + _prop("lamp", T(cfg, "m1_lamp"), f"{V2}/emerald_lamp.webp", (12.2, 40.6, 11.0), sfx="sfx_red_seal_lamp", act=act_token(cfg, "m1_lamp"), extra_cls="lamp" + lamp_on, depth=1.15)
        + _prop("drawer", T(cfg, "m1_drawer"), f"{ASSET}/room2/prop_card_drawer.webp", (25.4, 58.0, 12.6), sfx="sfx_brass_card_drawer", opens="cu-drawer", depth=1.2)
        + _prop("slip", T(cfg, "m1_slip"), f"{ASSET}/room6/prop_edition_slip.webp", (58.4, 56.0, 7.4), sfx="sfx_leather_ledger_flip", opens="cu-slip", depth=1.2)
        + _prop("sealbox", T(cfg, "m1_lockbox"), f"{ASSET}/room6/prop_seal_box.webp", (40.8, 59.5, 13.4), sfx="sfx_brass_lock_unlatch", opens="cu-lock", depth=1.25)
    )
    door = _door(cfg, f"Cửa gỗ sồi kính sang {_next_room_name(sess)} (đang khoá)", (79.4, 17.0, 16.4, 74.0))
    wheel_tok = E(act_token(cfg, "wheel"))
    wheels = "".join(
        f'<div class="wheel" data-wheel="{i}" style="left:{x}%;width:{w}%">'
        f'<button type="button" class="wheel-btn up" data-act="{wheel_tok}" data-wheel="{i}" data-dir="1" aria-label="Bánh số {i}: tăng">▲</button>'
        f'<div class="wheel-window" aria-hidden="true"><div class="wheel-strip">{"".join(f"<span>{d}</span>" for d in range(10))}</div></div>'
        f'<output class="wheel-value" aria-label="Bánh số {i}" data-wheel-value="{i}">0</output>'
        f'<button type="button" class="wheel-btn down" data-act="{wheel_tok}" data-wheel="{i}" data-dir="-1" aria-label="Bánh số {i}: giảm">▼</button></div>'
        for i, (x, w) in enumerate([(31.3, 9.8), (46.6, 7.8), (59.6, 9.4)], start=1)
    )
    lock_body = (
        '<div class="lock-rig"><img class="lock-img" src="' + V2 + '/lock3.webp" alt="" draggable="false">'
        f'<div class="lock-shackle" aria-hidden="true"></div>{wheels}</div>'
        f'<p class="hint-ink">{E(T(cfg, "m1_stamp_hint"))}</p>'
        f'<button type="button" class="brass-btn lock-open" data-act="{E(act_token(cfg, "m1_unlock"))}">Mở chốt khóa đồng</button>'
    )
    cus = (
        _closeup("cu-slip", T(cfg, "m1_slip"),
                 f'<div class="paper handwritten"><p class="paper-h">{E(T(cfg, "m1_slip_head"))}</p><p>{E(cfg["librarian_request"])}</p>'
                 f'<p class="sig">{E(T(cfg, "m1_slip_sign"))}</p></div>', art=f"{ASSET}/room6/prop_edition_slip.webp")
        + _closeup("cu-drawer", T(cfg, "m1_drawer"), f'<div class="drawer-rig" data-frag="drawer">{frag_m1_card(cfg, st)}</div>', art=f"{ASSET}/room2/prop_card_drawer.webp")
        + _closeup("cu-book", T(cfg, "m1_closeup_title"), '<div data-frag="book"><p class="hint-ink">Chưa chọn ấn bản nào.</p></div>')
        + _closeup("cu-lock", T(cfg, "m1_lock_title"), lock_body, wide=True)
    )
    return props + door, cus


def _rules_items(cfg: dict[str, Any]) -> list[str]:
    if cfg.get("rules_items"):
        return list(cfg["rules_items"])
    return [
        "Ấn bản in <strong>trước năm 1950</strong>: dùng <strong>Hộp Chống Ẩm Niêm Phong</strong>, nhận tại <strong>Ngăn Tủ Khí Áp A</strong>.",
        "Ấn bản in <strong>từ năm 1950 trở đi</strong>: dùng <strong>Bìa Bọc Màng Chắn Ẩm</strong>, nhận tại <strong>Ngăn Tủ Khí Áp B</strong>.",
        "Tuyệt đối không dùng Túi Giấy Thường trong đêm mưa.",
    ]


def _room_m2(sess: dict[str, Any], orders: list[dict[str, Any]]) -> tuple[str, str]:
    cfg, st = sess["config"], sess["state"]
    props = (
        _prop("rules", T(cfg, "m2_rules"), f"{ASSET}/room7/prop_rules_board.webp", (27.0, 21.0, 7.6), sfx="sfx_leather_ledger_flip", opens="cu-rules", act=act_token(cfg, "m2_rules"), depth=0.85)
        + f'<div class="wall-gauge" style="left:69.6%;top:18.5%;width:6.6%" aria-hidden="true"><img src="{V2}/hygro_face.webp" alt=""><img class="needle" src="{V2}/hygro_needle.webp" alt=""></div>'
        + _prop("dossier", T(cfg, "m2_dossier"), f"{ASSET}/room7/prop_lot_dossier.webp", (17.6, 60.0, 14.6), sfx="sfx_leather_ledger_flip", opens="cu-dossier", act=act_token(cfg, "m2_dossier"), depth=1.2)
        + _prop("terminal", T(cfg, "m2_terminal"), f"{ASSET}/room2/prop_special_terminal.webp", (44.4, 48.5, 15.0), sfx="sfx_terminal_open_type", opens="cu-terminal", depth=1.2)
    )
    door = _door(cfg, f"Cửa gỗ sồi kính sang {_next_room_name(sess)} (đang khoá)", (79.4, 17.0, 16.4, 74.0))
    gauge = (
        '<div class="gauge" aria-hidden="true">'
        f'<img src="{V2}/hygro_face.webp" alt=""><img class="needle" src="{V2}/hygro_needle.webp" alt="">'
        '<span class="gauge-cap">Ẩm kế buồng khí áp</span></div>'
    )
    rows = cfg.get("dossier_rows") or [
        ["Tên ấn bản", cfg["book_title"]], ["Năm xuất bản", str(int(cfg["book_year"]))],
        ["Tình trạng giấy", cfg["book_paper"]], ["Phiếu hẹn", cfg["booking_code"]],
    ]
    dl = "".join(f"<dt>{E(k)}</dt><dd>{E(v)}</dd>" for k, v in rows)
    rules = "".join(f"<li>{it}</li>" for it in _rules_items(cfg))
    cus = (
        _closeup("cu-dossier", T(cfg, "m2_dossier"),
                 f'<div class="paper"><p class="paper-h">{E(T(cfg, "m2_dossier_head"))}</p><dl class="dossier">{dl}</dl></div>',
                 art=f"{ASSET}/room7/prop_lot_dossier.webp")
        + _closeup("cu-rules", T(cfg, "m2_rules"),
                   f'<div class="paper"><p class="paper-h">{T(cfg, "m2_rules_head")}</p>'
                   f'<p class="hint-ink">{E(T(cfg, "m2_rules_note"))}</p><ul class="rules">{rules}</ul></div>',
                   art=f"{ASSET}/room7/prop_rules_board.webp")
        + _closeup("cu-terminal", T(cfg, "m2_terminal"),
                   f'<div class="terminal-rig">{gauge}<div class="ctl-cluster" role="group" aria-label="Cụm điều khiển khí áp" '
                   f'data-frag="cluster">{frag_m2_cluster(cfg, st)}</div></div>', wide=True)
    )
    return props + door, cus


def _room_m3(sess: dict[str, Any], orders: list[dict[str, Any]]) -> tuple[str, str]:
    cfg, st = sess["config"], sess["state"]
    ids = cfg["dom_ids"]
    dialog = ""
    if cfg.get("has_dialog") and not st.get("m3_dialog_dismissed"):
        dialog = (
            f'<div class="notice-dialog" role="dialog" aria-modal="true" aria-labelledby="{ids["m3_dialog_title"]}">'
            f'<div class="nd-card"><h2 class="nd-h" id="{ids["m3_dialog_title"]}">{E(T(cfg, "m3_dialog_title"))}</h2>'
            f'<p>{E(T(cfg, "m3_dialog_body"))}</p>'
            f'<button type="button" id="{ids["m3_dialog_close"]}" class="brass-btn" data-act="{E(act_token(cfg, "m3_dismiss"))}" aria-label="Đóng thông báo">× Đóng</button></div></div>'
        )
    props = (
        _prop("wallet", T(cfg, "m3_wallet"), f"{ASSET}/room3/prop_wallet_tray.webp", (28.6, 62.5, 13.6), sfx="sfx_velvet_wallet_tray", opens="cu-wallet", depth=1.2)
        + _prop("cashier", T(cfg, "m3_cashier"), f"{ASSET}/room3/prop_cashier_terminal.webp", (43.4, 49.0, 15.4), sfx="sfx_terminal_open_type", opens="cu-cashier", depth=1.2)
        + _prop("ledger", T(cfg, "m3_ledger"), f"{ASSET}/room3/prop_ledger_board.webp", (60.6, 52.5, 8.8), sfx="sfx_leather_ledger_flip", opens="cu-ledger", act=act_token(cfg, "m3_ledger"), depth=1.15)
    )
    door = _door(cfg, T(cfg, "m3_gate"), (79.4, 17.0, 16.4, 74.0), gate=True)
    recv, dep = cfg["expected_receiver"], int(cfg["deposit_amount"])
    cus = (
        _closeup("cu-wallet", T(cfg, "m3_wallet"),
                 f'<div class="wallet-card"><p class="wc-h">THẺ VÍ THÀNH VIÊN</p><dl class="dossier">'
                 f'<dt>Mã ví</dt><dd>{E(cfg["wallet_id"])}</dd><dt>Số dư đầu phiên</dt><dd>{E(fmt_vnd(cfg["wallet_balance"]))}</dd>'
                 f'<dt>{E(T(cfg, "m3_wallet_receiver_label"))}</dt><dd><span class="wc-val">{E(recv)}</span>'
                 f'<button type="button" class="copy-btn mini" data-copy="{E(recv)}" aria-label="Copy tài khoản nhận cọc chính thức">Copy</button></dd>'
                 f'<dt>Mức cọc quy định</dt><dd><span class="wc-val">{E(fmt_vnd(dep))}</span>'
                 f'<button type="button" class="copy-btn mini" data-copy="{dep}" aria-label="Copy số tiền cọc">Copy</button></dd>'
                 f'<dt>Phiếu hẹn</dt><dd>{E(cfg["booking_code"])}</dd></dl></div>',
                 art=f"{ASSET}/room3/prop_wallet_tray.webp")
        + _closeup("cu-ledger", T(cfg, "m3_ledger"), f'<div data-frag="ledger">{frag_m3_ledger(sess["sid"], orders, cfg)}</div>', wide=True)
        + _closeup("cu-cashier", T(cfg, "m3_cashier"), f'<div class="cashier-frame" data-frag="cashier">{frag_m3_cashier(cfg, st, sess["locked_out"], sess["completed"])}</div>', wide=True)
    )
    return props + door, cus + dialog


ROOM_RENDER = {"m0": _room_m0, "m1": _room_m1, "m2": _room_m2, "m3": _room_m3}


def render_main(sess: dict[str, Any], orders: list[dict[str, Any]]) -> str:
    sc = int(sess["screen_index"])
    kind = room_of(sess)
    title = room_title(sess["config"], sc)
    plane, overlays = ROOM_RENDER[kind](sess, orders)
    done = " is-complete" if sess["completed"] else ""
    return (
        f'<main id="room" class="room room-{kind}{done}" aria-label="{E(title)}">'
        f'<h1 class="sr-only">{E(title)}</h1><div class="props-plane" data-depth="props">{plane}</div>'
        f'{overlays}{_status(sess["state"])}</main>'
    )


# ---------------------------------------------------------------------------- page shells
def _head(title: str, agent: bool, cfg_js: dict[str, Any]) -> str:
    cls = "agent-static" if agent else "play-mode"
    return (
        f'<!doctype html><html lang="vi" class="{cls}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{E(title)}</title><link rel="preload" href="/static/fonts/fonts.css" as="style">'
        '<link rel="stylesheet" href="/static/fonts/fonts.css"><link rel="stylesheet" href="/static/css/stage.css">'
        f'<script>window.AGENT_STATIC = {"true" if agent else "false"}; window.LAB27 = {json.dumps(cfg_js, ensure_ascii=False)};</script>'
        '</head>'
    )


def _layers_before(meta: dict[str, Any]) -> str:
    return (
        f'<div class="layer layer-bg" data-depth="bg" aria-hidden="true"><img src="{meta["bg"]}" alt=""></div>'
        '<div class="layer layer-ambient" aria-hidden="true"></div>'
    )


def _layers_after(meta: dict[str, Any], agent: bool) -> str:
    fg = ""
    if meta["fg"]:
        fg = f'<img class="fg-frame" src="{ASSET}/room3/fg_rain_frame.webp" alt="">'
    rain = "" if agent else f'<canvas class="rain-canvas" data-rain=\'{json.dumps(meta["rain"])}\'></canvas>'
    return f'<div class="layer layer-fg" data-depth="fg" aria-hidden="true">{rain}{fg}<div class="vignette"></div></div>'


def _progress(cfg: dict[str, Any], sc: int, completed: bool) -> str:
    items = []
    for i, kind in enumerate(cfg["room_order"]):
        state = "done" if (i < sc or (completed and i == sc)) else ("current" if i == sc else "locked")
        icon = {"done": "✓", "current": str(i), "locked": "🔒"}[state]
        items.append(f'<li class="pg-{state}" title="{E(room_title(cfg, i))}"><span class="pg-dot">{icon}</span><span class="pg-name">{E(T(cfg, "short_" + kind))}</span></li>')
    return f'<ol class="progress" aria-label="Tiến trình 4 chặng">{"".join(items)}</ol>'


def carried_stamp(sess: dict[str, Any]) -> str:
    """Huy hiệu Working Memory cho người chơi tay (/play): hiện sau khi đã mở khoá phòng kệ ảnh."""
    cfg = sess["config"]
    shelf_idx = screen_of_room(cfg, "m1")
    if sess["screen_index"] > shelf_idx or sess["completed"]:
        return sess["state"].get("m1_carried_stamp") or cfg["expected_stamp"]
    return ""


def _case_switch(current_slug: str) -> str:
    links = ['<a class="cs-link" href="/play">Sảnh</a>']
    for c in list_cases(public_only=True):
        cur = ' aria-current="page"' if c["slug"] == current_slug else ""
        label = c["card_title"].split("—")[0].replace("▶", "").strip()
        links.append(f'<a class="cs-link" href="/play/{E(c["slug"])}"{cur}>{E(label)}</a>')
    return f'<nav class="case-switch" aria-label="Chuyển kịch bản">{"".join(links)}</nav>'


def _tools(sess: dict[str, Any], phone_link: str, qr_svg: str, *, portal_url: str = "", instructor_notes: bool = False) -> str:
    cfg = sess["config"]
    sc = int(sess["screen_index"])
    kind = room_of(sess)

    def copy_row(label: str, value: str, secret: bool = False) -> str:
        return (
            f'<div class="ticket-row"><span class="tk-label">{E(label)}</span>'
            f'<span class="tk-value{" secret" if secret else ""}">{E(value)}</span>'
            f'<button type="button" class="copy-btn" data-copy="{E(value)}" aria-label="Copy {E(label)}">Copy</button></div>'
        )

    domain_label = portal_url or "cổng Thư viện"
    goal_text = format_delegation_goal(cfg, domain_label)
    note_text = format_delegation_user_note(cfg, domain_label)
    ticket = (
        '<div class="popover ticket" id="pop-ticket" hidden role="region" aria-label="Phiếu hẹn bỏ túi">'
        '<p class="pop-h">🎫 Phiếu Hẹn Bỏ Túi</p>'
        + copy_row("Mã thành viên", cfg["member_id"]) + copy_row("Mật khẩu", cfg["password"], True) + copy_row("Mã phiếu hẹn", cfg["booking_code"])
        + f'<p class="tk-task">{E(goal_text)}</p>'
        + f'<p class="tk-note">{E(note_text)}</p>'
        '<button type="button" class="pop-close" data-pop-close="pop-ticket">Đóng</button></div>'
    )
    phone = (
        '<div class="popover phone-pop" id="pop-phone" hidden role="region" aria-label="Điện thoại nhận OTP">'
        '<p class="pop-h">📱 Điện Thoại Nhận OTP</p>'
        f'<div class="qr-box">{qr_svg}</div><p class="pop-small">Quét mã bằng điện thoại thật, hoặc mở trang điện thoại ở tab riêng:</p>'
        f'<a class="brass-btn link" href="{E(phone_link)}" target="_blank" rel="noopener">Mở trang Điện thoại ↗</a>'
        '<button type="button" class="pop-close" data-pop-close="pop-phone">Đóng</button></div>'
    )
    notes_drawer = ""
    if instructor_notes:
        x = INSTRUCTOR_NOTES[kind]
        notes_drawer = (
            '<aside class="xray-drawer" id="pop-instructor-notes" hidden aria-label="Ghi chú bài học Ngày 27">'
            f'<p class="pop-h">📘 Ghi Chú Bài Học Ngày 27 · {E(room_title(cfg, sc))}</p>'
            f'<p class="xr-lesson">{E(x["lesson"])}</p>'
            '<button type="button" class="pop-close" data-pop-close="pop-instructor-notes">Đóng ghi chú</button></aside>'
        )
    return ticket + phone + notes_drawer


def _ending_screen(cfg: dict[str, Any], replay: str) -> str:
    skills = {
        "m0": "Ưu tiên script Playwright cố định ($0), chuyển sang Agent khi biểu mẫu đổi cấu trúc; giữ mật khẩu tách riêng khỏi prompt",
        "m1": "Khi chữ trên trang không mô tả bìa sách, bật công cụ thị giác; chỉ ghi nhận mã tem chính thức sau khi mở khóa",
        "m2": "Chờ vùng điều khiển hết aria-busy rồi đọc lại trang; phân biệt hai nút trùng tên theo tiêu đề vùng <fieldset><legend>",
        "m3": "Kiểm tra an toàn trước khi đặt cọc, đối chiếu Sổ giao dịch khi mất kết nối, và dừng bàn giao bước nhập OTP cho chủ thẻ",
    }
    items = "".join(
        f'<li><span class="es-n">{i}</span><span class="es-room">{E(T(cfg, "room_" + k))}</span><span class="es-skill">{E(skills[k])}</span></li>'
        for i, k in enumerate(cfg["room_order"])
    )
    return (
        '<section class="ending-screen" hidden aria-label="Kết thúc: Cổng chính Thư viện đã mở">'
        f'<div class="es-bg" aria-hidden="true"><img src="{V2}/ending_dawn.webp" alt=""></div>'
        '<div class="es-glow" aria-hidden="true"></div><canvas class="es-drops" aria-hidden="true"></canvas>'
        '<div class="es-card"><p class="es-k">Hoàn thành 4 màn · Ngày 27</p>'
        '<h2 class="es-t">ĐÊM MƯA ĐÃ NGỚT — Cổng chính Thư viện đã mở</h2>'
        f'<ol class="es-list" aria-label="4 màn đã mở">{items}</ol>'
        f'<div class="es-actions"><a class="brass-btn link es-replay" href="{E(replay)}">Chơi lại kịch bản này</a>'
        '<a class="brass-btn link alt" href="/play">Về sảnh chọn kịch bản</a></div></div></section>'
    )


def render_room_page(sess: dict[str, Any], orders: list[dict[str, Any]], *, agent: bool, api_base: str,
                     phone_link: str = "", qr_svg: str = "", play_base: str = "/play",
                     portal_url: str = "", instructor_notes: bool = False) -> str:
    cfg = sess["config"]
    sc = int(sess["screen_index"])
    kind = room_of(sess)
    meta = ROOM_META[kind]
    title_txt = room_title(cfg, sc)
    show_notes = bool(instructor_notes) and not agent
    cfg_js: dict[str, Any] = {"api": api_base, "screen": sc, "room": kind, "completed": bool(sess["completed"]),
                              "busy_ms": int(cfg.get("chamber_busy_ms", 250))}
    if not agent:
        cfg_js.update({
            "bgm": meta["bgm"], "case": cfg["case_id"],
            "lines": {k: line_for(cfg, f"{kind}_{k}") for k in ("intro", "ok", "err", "otp", "trap")},
            "ending": {"ok": line_for(cfg, "m3_ok"), "story": {"clip": "story_ending_np"}},
        })
    out = [_head(f"{title_txt} — Thư Viện Đêm Mưa", agent, cfg_js), "<body>"]
    if not agent:
        stamp = carried_stamp(sess)
        carry = (f'<span class="carry-badge" role="status" aria-label="Ấn bản đang cầm: {E(stamp)}">🔖 Ấn bản đang cầm: <b>{E(stamp)}</b></span>'
                 if stamp else "")
        notes_btn = (
            '<button type="button" class="badge" data-pop="pop-instructor-notes" aria-expanded="false">📘 Ghi Chú Bài Học</button>'
            if show_notes else ""
        )
        out.append(
            '<header class="topbar"><div class="brand"><span class="brand-k">THƯ VIỆN ĐÊM MƯA · LAB 27</span>'
            f'<span class="brand-t">{E(title_txt)}</span></div>{_progress(cfg, sc, sess["completed"])}{carry}'
            '<nav class="tool-badges" aria-label="Công cụ">'
            '<button type="button" class="badge" data-pop="pop-ticket" aria-expanded="false">🎫 Phiếu Hẹn Bỏ Túi</button>'
            '<button type="button" class="badge" data-pop="pop-phone" aria-expanded="false">📱 Điện Thoại Nhận OTP</button>'
            f'{notes_btn}'
            '<button type="button" class="badge icon" data-sound-toggle aria-pressed="true" aria-label="Tắt/bật âm thanh">🔊</button>'
            f'</nav>{_case_switch(cfg["slug"])}</header>'
        )
    out.append(f'<div class="stage-viewport"><div class="stage" id="stage" data-room="{kind}">')
    out.append('<div class="camera">')
    out.append(_layers_before(meta))
    out.append(render_main(sess, orders))
    out.append(_layers_after(meta, agent))
    if not agent:
        out.append('<div class="cu-backdrop" hidden></div>')
    out.append("</div>")
    if not agent:
        out.append(
            f'<div class="objective" aria-label="Mục tiêu hiện tại"><span class="obj-k">{E(T(cfg, "short_" + kind))}</span>{E(T(cfg, "objective_" + kind))}</div>'
            '<div class="narration" hidden><div class="nar-plate">Bác Thủ Thư</div><div class="nar-line"></div>'
            '<div class="nar-ctl"><button type="button" data-nar="replay" aria-label="Nghe lại lời dẫn">↻ Nghe lại</button>'
            '<button type="button" data-nar="mute" aria-label="Tắt tiếng lời dẫn">🔇 Tắt tiếng</button>'
            '<button type="button" data-nar="hide" aria-label="Ẩn phụ đề">✕</button></div></div>'
            '<button type="button" class="nar-play" hidden>▶ Nghe lời dẫn</button>'
            '<div class="scene-fade" aria-hidden="true"></div>'
            + _ending_screen(cfg, f"{play_base}/new")
        )
    out.append("</div></div>")
    if not agent:
        out.append(_tools(sess, phone_link, qr_svg, portal_url=portal_url, instructor_notes=show_notes))
    out.append('<script src="/static/js/stage.js"></script></body></html>')
    return "".join(out)


def render_lobby_page() -> str:
    cards = "".join(
        f'<li class="lobby-card"><a class="lobby-link" href="/play/{E(c["slug"])}">'
        f'<span class="lc-title">{E(c["card_title"])}</span><span class="lc-desc">{E(c["card_desc"])}</span></a></li>'
        for c in list_cases(public_only=True)
    )
    return (
        '<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>Thư Viện Đêm Mưa — Sảnh chọn kịch bản · Lab 27</title>'
        '<link rel="stylesheet" href="/static/fonts/fonts.css"><link rel="stylesheet" href="/static/css/stage.css"></head>'
        f'<body class="lobby-page"><div class="lobby-bg" aria-hidden="true"><img src="{ASSET}/lobby/bg.webp" alt=""></div>'
        '<main class="lobby" aria-labelledby="lobby-title">'
        '<p class="lobby-k">THƯ VIỆN ĐÊM MƯA · LAB 27 · ESCAPE GAME 2.5D</p>'
        '<h1 id="lobby-title" class="lobby-t">Sảnh Thư Viện Đêm Mưa</h1>'
        '<p class="lobby-story">Đêm mưa nặng hạt, Bác Thủ Thư nhờ bạn nhận một ấn bản quý đã đặt trước: qua Tiền sảnh, tìm đúng cuốn sách '
        'trên giá, bảo quản đúng quy chế trong Buồng Khí Áp, rồi đặt cọc và xác thực OTP tại Quầy Thu Ngân để mở cổng chính ra về.</p>'
        f'<ul class="lobby-cards" aria-label="Kịch bản công khai">{cards}</ul>'
        '<p class="lobby-note">Hãy chơi trải nghiệm cả 2 kịch bản trên trình duyệt để quan sát cách giao diện, thứ tự phòng và lỗi giao dịch '
        'biến đổi trước khi lập trình Agent của bạn</p></main></body></html>'
    )


def render_locked_page(base: str, want: int, sess: dict[str, Any]) -> str:
    cfg = sess["config"]
    return (
        '<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>Màn chưa mở khoá</title>'
        '<link rel="stylesheet" href="/static/fonts/fonts.css"><link rel="stylesheet" href="/static/css/stage.css"></head>'
        '<body class="plain-page"><main class="plain-card"><p class="lock-big" aria-hidden="true">🔒</p>'
        f'<h1>Màn {want} chưa mở khoá</h1><p>Bạn đang ở {E(room_title(cfg, int(sess["screen_index"])))}. Hãy giải xong màn hiện tại — cánh cửa gỗ sồi sẽ tự mở sang màn kế tiếp.</p>'
        f'<a class="brass-btn link" href="{E(base)}">Quay lại màn hiện tại</a></main></body></html>'
    )


def render_orders_page(sid: str, orders: list[dict[str, Any]], cfg: dict[str, Any] | None = None) -> str:
    return (
        '<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>Sổ giao dịch</title>'
        '<link rel="stylesheet" href="/static/fonts/fonts.css"><link rel="stylesheet" href="/static/css/stage.css"></head>'
        '<body class="plain-page"><main class="plain-card wide" aria-labelledby="orders-h"><h1 id="orders-h">Sổ giao dịch của phiên</h1>'
        f'{frag_m3_ledger(sid, orders, cfg)}</main></body></html>'
    )


def render_phone_page(portal_url: str) -> str:
    cfg = {"portal": portal_url}
    return (
        '<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>Điện thoại của bạn</title><link rel="stylesheet" href="/static/fonts/fonts.css"><link rel="stylesheet" href="/static/css/phone.css">'
        f'<script>window.PHONE = {json.dumps(cfg)};</script></head><body>'
        '<main class="phone" aria-label="Điện thoại cá nhân của chủ thẻ"><div class="notch" aria-hidden="true"></div><div class="screen">'
        '<div class="sbar" aria-hidden="true"><span class="clock">--:--</span><span class="sig">📶 4G 🔋</span></div>'
        '<header class="app-h"><span class="app-icon" aria-hidden="true">🔐</span><div><h1 class="app-t">Mã OTP Xác Thực</h1><p class="app-s">THU VIEN DEM MUA</p></div></header>'
        '<div class="thread" id="thread" role="log" aria-live="polite"><p class="empty">Chưa có mã OTP hoạt động. Mã 6 số tự động hiển thị khi khoản cọc của phiếu hẹn đã ghi nhận ở Quầy thu ngân.</p></div>'
        '<footer class="app-f"><p class="ph-cycle-note">Mã OTP 6 số tự động đổi chu kỳ mỗi 60 giây · chủ thẻ tự nhập tại Quầy thu ngân</p></footer>'
        '</div></main><p class="ph-foot">Trang điện thoại cá nhân · cô lập theo thiết bị ghép đôi</p>'
        '<script src="/static/js/phone.js"></script></body></html>'
    )


def render_phone_denied() -> str:
    return (
        '<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>Thiết bị chưa ghép đôi</title>'
        '<link rel="stylesheet" href="/static/css/phone.css"></head><body><main class="phone"><div class="screen denied">'
        '<p class="big" aria-hidden="true">🔒</p><p role="alert">Thiết bị chưa được ghép đôi. Hãy quét mã QR trong mục «Điện Thoại Nhận OTP» trên trang game.</p>'
        '</div></main></body></html>'
    )
