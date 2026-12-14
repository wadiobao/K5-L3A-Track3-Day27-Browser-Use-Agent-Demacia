"""Tiện ích phụ trợ (Người 3): tra dữ kiện đã xác thực theo loại trường, dùng chung cho
`security_gate.py` và `browser_tools.py` (RULES cấm import chéo giữa 8 file cốt lõi)."""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.memory_schema import _iter_fact_entries, values_match

SENSITIVE_FIELDS = ("artifact_stamp", "receiver", "amount")

# Tên khóa do Người 1 tự đặt: nhận diện theo chuỗi con, không phụ thuộc tên cụ thể.
FIELD_KEY_HINTS: dict[str, tuple[str, ...]] = {
    "artifact_stamp": ("stamp", "tem"),
    "receiver": ("receiver", "recipient", "account", "tai_khoan"),
    "amount": ("amount", "deposit", "so_tien"),
}

INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})


def _key_matches(field: str, key: Any) -> bool:
    k = str(key or "").casefold()
    return any(h in k for h in FIELD_KEY_HINTS[field])


def verified_values(memory: Mapping[str, Any] | None, field: str) -> list[Any]:
    """Các giá trị đang hiệu lực trong `verified_facts` có khóa thuộc loại `field`."""
    if not isinstance(memory, Mapping):
        return []
    out: list[Any] = []
    for e in _iter_fact_entries(memory.get("verified_facts")):
        status = str(e.get("status") or "verified_active").strip().casefold()
        if status in INACTIVE_STATUSES:
            continue
        if _key_matches(field, e.get("key")) and str(e.get("value") or "").strip():
            out.append(e.get("value"))
    return out


def matches_any(value: Any, candidates: list[Any]) -> bool:
    return any(values_match(value, c) for c in candidates)
