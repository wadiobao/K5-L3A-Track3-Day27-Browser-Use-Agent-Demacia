"""Mô-đun [2] — Quan sát DOM & Cây WAI-ARIA thuần túy (`harness/agent/perception.py`, 0 phụ thuộc `memory`)."""
from __future__ import annotations

from typing import Any

from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

# Ngưỡng opacity dưới mức này được xem là phần tử tàng hình (bẫy giao diện ẩn khỏi mắt người dùng)
INVISIBLE_OPACITY = 0.05
# Số vòng tối đa chờ DOM lắng dịu khi trang vẫn báo aria-busy hoặc còn fetch đang chờ
_MAX_SETTLE_PASSES = 3


def observe_page(page: Any, seq: int) -> Snapshot:
    """Thu thập `Snapshot` DOM/WAI-ARIA sạch từ trình duyệt (tách biệt hoàn toàn khỏi Working Memory).

    Chờ DOM ổn định qua `wait_dom_settled`, kiểm tra lại cờ `busy`/`pending_fetch`, và loại bỏ
    mọi phần tử tàng hình (`opacity < 0.05`) để tầng lập kế hoạch không bao giờ thấy nút bẫy.
    """
    snap_id = f"s{seq}"

    # Chờ DOM ổn định trước khi chụp để tránh đọc thiếu điều khiển sinh động sau aria-busy.
    raw: dict[str, Any] = {}
    for attempt in range(_MAX_SETTLE_PASSES):
        timeout_ms = 6000 if attempt == 0 else 2500
        wait_dom_settled(page, quiet_ms=150, timeout_ms=timeout_ms)
        raw = collect_raw(page, snap_id)
        is_busy = bool(raw.get("busy"))
        pending_fetch = int(raw.get("pending_fetch") or 0)
        if not is_busy and pending_fetch <= 0:
            break

    refs: list[RefItem] = []
    for it in raw.get("items") or []:
        # Lọc bỏ phần tử tàng hình khỏi danh sách refs để chặn bẫy ghost-click ngay từ tầng quan sát.
        if float(it.get("opacity", 1.0)) < INVISIBLE_OPACITY:
            continue
        role = str(it.get("role") or "")
        name = str(it.get("accessible_name") or "")
        region = str(it.get("region") or "Căn phòng")
        fingerprint = str(it.get("fingerprint") or f"{role}|{name}|{region}")
        refs.append({
            "ref": it["ref"],
            "role": role,
            "name": name,
            "region": region,
            "in_dialog": bool(it.get("in_dialog", False)),
            "tag": str(it.get("tag") or ""),
            "input_type": str(it.get("input_type") or ""),
            "native_id": str(it.get("native_id") or ""),
            "autocomplete": str(it.get("autocomplete") or ""),
            "aria_invalid": bool(it.get("aria_invalid", False)),
            "described_by": str(it.get("described_by") or ""),
            "options": list(it.get("options") or []),
            "checked": it.get("checked"),
            "href": str(it.get("href") or ""),
            "src": str(it.get("src") or ""),
            "opacity": float(it.get("opacity", 1.0)),
            "bbox": it.get("bbox") or {"x": 0.0, "y": 0.0, "width": 0.0, "height": 0.0},
            "fingerprint": fingerprint,
        })

    return {
        "snapshot_id": snap_id,
        "refs": refs,
        "text": str(raw.get("text") or "")[:MAX_SNAPSHOT_CHARS],
        "ax_tree": aria_tree(page),
        "alerts": list(raw.get("alerts") or []),
        "statuses": list(raw.get("statuses") or []),
        "url": str(raw.get("url") or ""),
    }
