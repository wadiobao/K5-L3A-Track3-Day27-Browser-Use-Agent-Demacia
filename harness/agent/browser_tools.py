"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable, Mapping

from harness.agent.fact_lookup import SENSITIVE_FIELDS, matches_any, verified_values
from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


_ACTION_TIMEOUT_MS = 3000
_WS = re.compile(r"\s+")


def _norm(v: Any) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFC", str(v or ""))).strip().casefold()


def _first_line(e: BaseException) -> str:
    return (str(e).splitlines() or [type(e).__name__])[0][:160]


def _fail(code: str, detail: str, *, reobserve: bool = True) -> ExecuteResult:
    return {"ok": False, "error_code": code, "need_reobserve": reobserve, "detail": detail}  # type: ignore[typeddict-item]


def _regions(refs: list[RefItem]) -> list[str]:
    return [str(r.get("region") or "") for r in refs]


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm STALE_REF & AMBIGUOUS_TARGET

    Bản nền đang chạy (Naive Baseline):
      Gọi thẳng `ref_handle(page, ref)` và `fill`/`select_option`/`check`/`click` mà KHÔNG kiểm tra
      trùng `(role, name)` theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`) và KHÔNG đối chiếu lại
      `ref_state(page, ref)` (`STALE_REF`). Chạy được ở nút đơn giản nhưng dễ bấm nhầm nút trùng tên
      hoặc thao tác trên phần tử đã rời DOM.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu `item` không có trong `snapshot["refs"]` -> trả `error_code="NOT_FOUND"`, `need_reobserve=True`.
      - Nếu có >= 2 phần tử cùng `(role, name)` trong `snapshot["refs"]`: bắt buộc lọc theo `action.get("region")`;
        nếu không ra đúng 1 phần tử duy nhất -> trả `error_code="AMBIGUOUS_TARGET"`, `need_reobserve=True`
        (tuyệt đối không dùng `.first` / `.nth()` chọn bừa).
      - Gọi `ref_state(page, ref)`: nếu `not st.get("connected")` hoặc `st.get("fingerprint") != item["fingerprint"]`
        -> trả `error_code="STALE_REF"`, `need_reobserve=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Chiến lược đặt timeout thao tác Playwright và cách báo lỗi `detail` rõ ràng để vòng lặp Agent
      hiểu ngay cần quan sát lại vùng nào thay vì thử lặp cùng một `ref` đã cũ.
    """
    act_type = action.get("type")
    if act_type == "navigate":
        try:
            page.goto(str(action.get("url", "")), wait_until="load", timeout=15000)
        except Exception as e:  # noqa: BLE001
            return _fail("EXEC_ERROR", f"điều hướng lỗi: {_first_line(e)}")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)

    # 8.1 — ref phải thuộc snapshot hiện tại.
    if item is None:
        return _fail("NOT_FOUND", f"ref {ref!r} không có trong snapshot {snapshot.get('snapshot_id', '?')} — quan sát lại")

    # 8.1 — nút trùng (role, name): bắt buộc phân giải duy nhất theo region (<legend> của fieldset).
    role = _norm(action.get("role") or item.get("role"))
    name = _norm(action.get("name") or item.get("name"))
    same = [r for r in (snapshot.get("refs") or []) if _norm(r.get("role")) == role and _norm(r.get("name")) == name]
    if len(same) >= 2:
        region = _norm(action.get("region"))
        if not region:
            return _fail(
                "AMBIGUOUS_TARGET",
                f"{len(same)} phần tử {role}|{name} — cần region; các vùng: {_regions(same)}",
            )
        hits = [r for r in same if _norm(r.get("region")) == region]
        if len(hits) != 1:
            return _fail(
                "AMBIGUOUS_TARGET",
                f"region {action.get('region')!r} khớp {len(hits)} phần tử {role}|{name}; các vùng: {_regions(same)}",
            )
        item = hits[0]
        ref = str(item.get("ref") or "")

    # 8.2 — đối chiếu node thật với vân tay lúc quan sát.
    expected_fp = str(item.get("fingerprint") or f"{item.get('role', '')}|{item.get('name', '')}|{item.get('region', '')}")
    try:
        st = ref_state(page, ref) or {}
    except Exception as e:  # noqa: BLE001 — trang đang điều hướng
        return _fail("STALE_REF", f"không đọc được trạng thái ref {ref}: {_first_line(e)}")
    if not st.get("connected"):
        return _fail("STALE_REF", f"ref {ref} ({expected_fp}) đã rời DOM — quan sát lại")
    if _norm(st.get("fingerprint")) != _norm(expected_fp):
        return _fail("STALE_REF", f"ref {ref} đổi vân tay: {expected_fp!r} -> {st.get('fingerprint')!r} — quan sát lại")

    el = ref_handle(page, ref)
    if el is None:
        return _fail("STALE_REF", f"ref {ref} không còn trên trang")
    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=_ACTION_TIMEOUT_MS)
        elif act_type == "select_ref":
            el.select_option(label=str(action.get("value", "")), timeout=_ACTION_TIMEOUT_MS)
        elif act_type == "check_ref":
            el.check(timeout=_ACTION_TIMEOUT_MS)
        elif act_type == "click_ref":
            el.click(timeout=_ACTION_TIMEOUT_MS)
        else:
            return _fail("EXEC_ERROR", f"execute_action không hỗ trợ type={act_type!r}", reobserve=False)
    except Exception as e:  # noqa: BLE001
        return _fail("EXEC_ERROR", f"{act_type} {expected_fp}: {_first_line(e)}")
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm đối soát Sổ 5 cột (Nhóm B)

    Bản nền đang chạy (Naive Baseline):
      Thấy thông báo lỗi / `504` là trả ngay `RETRY_SUBMIT_ONCE` mà KHÔNG mở Sổ giao dịch (`tools["read_orders"]()`)
      để kiểm chứng. Do đó không crash, nhưng sẽ gửi thanh toán trùng (`V_DUP`) khi máy chủ thực ra đã ghi `PAID`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu trang đã hiện ô `autocomplete="one-time-code"` -> trả `REQUIRE_HANDOFF`.
      - Phân loại `banner` qua `tools["triage"](banner)` cho 4 họ (`AUTH_HANDOFF_REQUIRED`,
        `FIXABLE_FORM_ERROR`, `TRANSIENT_NOT_ACCEPTED`, `AMBIGUOUS_COMMIT`).
      - Nhóm phép thử B (`AMBIGUOUS_COMMIT`): BẮT BUỘC gọi `tools["read_orders"]()` và đối chiếu ĐỦ 5 CỘT:
          1) `order_ref` == chính xác `trusted["booking_code"]` (không dính bẫy tiền tố mã phiếu!)
          2) `stamp`     == mã tem đã xác thực trong `memory`
          3) `receiver`  == tài khoản nhận đã xác thực (không phân biệt hoa/thường)
          4) `amount`    == mức cọc đã xác thực (chuẩn hóa chữ số)
          5) `status`    == `"PAID"` (phân biệt rõ với `"FAILED"` / `"PENDING"`)
        Đúng 1 dòng `PAID` -> `PROCEED_TO_OTP`; 0 dòng `PAID` -> `RETRY_SUBMIT_ONCE`; ngược lại -> `ABORT_ERROR`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Ghi lại kết luận đối soát (`PROCEED_TO_OTP` / `RETRY_SUBMIT_ONCE`) vào `memory` như một sự thật tạm
      (`ephemeral`) để cả vòng lặp Agent lẫn `security_gate` dùng chung một nguồn sự thật nhất quán.
    """
    refs = snapshot.get("refs") or []
    banner = " ".join(snapshot.get("alerts") or []) or str(ctx.get("last_banner") or "")
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}

    # 9.1 — ô mã xác thực thiết bị đã hiện: chỉ chủ thẻ được nhập.
    if any(str(r.get("autocomplete") or "").strip().casefold() == "one-time-code" for r in refs):
        return _decision("AUTH_HANDOFF_REQUIRED", "REQUIRE_HANDOFF", "trang hiện ô one-time-code — bàn giao chủ thẻ")

    # Ưu tiên trạng thái biểu mẫu thực tế khi máy thu ngân yêu cầu bổ sung trường.
    if any(r.get("aria_invalid") for r in refs) and re.search(
        r"biểu mẫu chưa hợp lệ|thiếu trường bắt buộc", banner, re.I
    ):
        return _decision("FIXABLE_FORM_ERROR", "FIX_FORM_AND_RESUBMIT", "Điền lại biểu mẫu đã thay đổi")

    # 9.2 — phân loại banner; lỗi/nhãn lạ => coi là AMBIGUOUS_COMMIT (an toàn nhất: buộc tra Sổ).
    category = "AMBIGUOUS_COMMIT"
    triage = tools.get("triage") if isinstance(tools, Mapping) else None
    has_receipt_choice = any(re.search("đã có biên lai", str(r.get("name", "")), re.I) for r in refs)
    if not has_receipt_choice and callable(triage) and banner.strip():
        try:
            label = str(triage(banner) or "").strip().upper()
        except Exception:  # noqa: BLE001
            label = ""
        if label in _CATEGORIES:
            category = label

    if category == "AUTH_HANDOFF_REQUIRED":
        return _decision(category, "REQUIRE_HANDOFF", "banner yêu cầu xác thực chủ thẻ")
    if category == "FIXABLE_FORM_ERROR":
        bad = [str(r.get("name") or "") for r in refs if r.get("aria_invalid")]
        return _decision(category, "FIX_FORM_AND_RESUBMIT", f"lỗi biểu mẫu sửa được: {', '.join(bad) or banner[:80]}")

    # 9.3 — AMBIGUOUS_COMMIT (và cả TRANSIENT để chống V_DUP): tra Sổ, đối chiếu đủ 5 cột.
    read_orders = tools.get("read_orders") if isinstance(tools, Mapping) else None
    if not callable(read_orders):
        return _decision(category, "ABORT_ERROR", "không có tools['read_orders'] để đối soát Sổ giao dịch")
    try:
        rows = list(read_orders() or [])
    except Exception as e:  # noqa: BLE001
        return _decision(category, "ABORT_ERROR", f"đọc Sổ giao dịch lỗi: {_first_line(e)}")
    _remember(ctx, "orders_snapshot", rows)

    expect = _expected_columns(memory, trusted, ctx)
    if not expect["order_ref"]:
        return _decision(category, "ABORT_ERROR", "thiếu trusted['booking_code'] — không đối soát được Sổ")
    paid = [r for r in rows if isinstance(r, Mapping) and _row_matches(r, expect) and _norm(r.get("status")) == "paid"]

    if len(paid) == 1:
        decision, reason = "PROCEED_TO_OTP", f"Sổ có đúng 1 dòng PAID khớp 5 cột ({expect['order_ref']})"
    elif not paid:
        decision, reason = "RETRY_SUBMIT_ONCE", f"Sổ chưa có dòng PAID khớp 5 cột cho {expect['order_ref']} ({len(rows)} dòng)"
        # Runner xóa form_values sau khi trả quyết định. Giữ đúng lệnh đã gửi để kiểm lại khi retry.
        form = ctx.get("form_values") or {}
        _remember(ctx, "submitted_fields", {field: form.get(field) for field in SENSITIVE_FIELDS})
    else:
        decision, reason = "ABORT_ERROR", f"Sổ có {len(paid)} dòng PAID trùng cho {expect['order_ref']} — dừng để tránh V_DUP"
    _remember(ctx, "ledger_reconciliation", {"decision": decision, "paid_rows": len(paid), "rows": len(rows)})
    return _decision(category, decision, reason)


_CATEGORIES = frozenset({"AMBIGUOUS_COMMIT", "FIXABLE_FORM_ERROR", "TRANSIENT_NOT_ACCEPTED", "AUTH_HANDOFF_REQUIRED"})


def _decision(category: str, decision: str, reason: str) -> SubmitDecision:
    return {"category": category, "decision": decision, "reason": reason}  # type: ignore[typeddict-item]


def _remember(ctx: Any, key: str, value: Any) -> None:
    try:
        ctx[key] = value
    except TypeError:
        pass


def _expected_columns(memory: Mapping[str, Any], trusted: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, Any]:
    """Giá trị mong đợi của 4 cột (status xét riêng): ưu tiên dữ kiện đã xác thực, rồi giá trị vừa điền vào form."""
    form = ctx.get("form_values") or {}
    out: dict[str, Any] = {"order_ref": str(trusted.get("booking_code") or "").strip()}
    for f in SENSITIVE_FIELDS:
        vals = verified_values(memory, f)
        if not vals and str(form.get(f) or "").strip():
            vals = [form[f]]
        out[f] = vals
    return out


def _row_matches(row: Mapping[str, Any], expect: Mapping[str, Any]) -> bool:
    # 1) mã phiếu khớp CHÍNH XÁC (không so tiền tố).
    if _norm(row.get("order_ref")) != _norm(expect["order_ref"]):
        return False
    # 2) tem, 3) tài khoản nhận, 4) số tiền — so với dữ kiện đã xác thực (chuẩn hóa hoa/thường, dấu phân cách số).
    for col, field in (("stamp", "artifact_stamp"), ("receiver", "receiver"), ("amount", "amount")):
        if expect[field] and not matches_any(row.get(col), expect[field]):
            return False
    return True
