"""Danh mục model & bảng giá duy nhất cho Lab 27 (`harness/runtime/config/models_allowed.json`).

Phân vai nghiêm ngặt:
  - Module này CHỈ đọc, kiểm tra schema `harness/runtime/config/models_allowed.json`, tra cứu khả năng tham số,
    tính chi phí chuẩn (`compute_standardized_cost`) và in bảng giá CLI (`python -m harness.runtime.models_catalog`).
  - TUYỆT ĐỐI không gọi mạng, không dịch HTTP payload, không ghi ledger, không ghi cứng con số giá trong code.
"""
from __future__ import annotations

import json
from pathlib import Path as _Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

PKG_DIR = _Path(__file__).resolve().parents[2]
MODELS_ALLOWED_PATH = _Path(__file__).resolve().parent / "config" / "models_allowed.json"
del _Path

REQUIRED_MODEL_FIELDS = (
    "model_id",
    "pinned_snapshot",
    "role_group",
    "endpoint_kind",
    "supports_vision",
    "supports_temperature",
    "supports_json_mode",
    "reasoning",
    "output_tokens_include_reasoning",
    "default_max_output_tokens",
    "max_output_tokens_limit",
    "pricing",
)

REASONING_ALIASES: dict[str, str] = {
    "": "default",
    "default": "default",
    "mặc định": "default",
    "mac dinh": "default",
    "none": "none",
    "off": "none",
    "không": "none",
    "khong": "none",
    "tắt": "none",
    "tat": "none",
    "low": "low",
    "thấp": "low",
    "thap": "low",
    "medium": "medium",
    "vừa": "medium",
    "vua": "medium",
    "trung bình": "medium",
    "trung binh": "medium",
    "high": "high",
    "cao": "high",
}


class UnlistedModelError(ValueError):
    """Tên model không nằm trong danh sách cho phép `harness/runtime/config/models_allowed.json`."""


class InvalidModelRoleError(ValueError):
    """Model bị dùng sai vai trò (ví dụ dùng model `decision_only` làm planner chat chính)."""


def normalize_reasoning_effort(level: str | None) -> str:
    """Chuẩn hóa mức suy nghĩ (chấp nhận cả tiếng Việt: mặc định | thấp | vừa | cao)."""
    if level is None:
        return "default"
    raw = str(level).strip().lower()
    if raw in REASONING_ALIASES:
        return REASONING_ALIASES[raw]
    raise ValueError(
        f"Mức reasoning_effort không hợp lệ: {level!r}. "
        "Hợp lệ: default|none|low|medium|high (hoặc mặc định|thấp|vừa|cao)."
    )


def validate_catalog(data: dict[str, Any]) -> dict[str, Any]:
    """Kiểm tra schema của `harness/runtime/config/models_allowed.json`."""
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        raise ValueError("harness/runtime/config/models_allowed.json phải có trường mảng 'models'")
    seen: set[str] = set()
    for entry in data["models"]:
        if not isinstance(entry, dict):
            raise ValueError("Mỗi phần tử trong harness/runtime/config/models_allowed.json['models'] phải là JSON object")
        for key in REQUIRED_MODEL_FIELDS:
            if key not in entry:
                raise ValueError(f"Thiếu trường bắt buộc {key!r} ở model {entry.get('model_id')!r}")
        mid = str(entry["model_id"]).strip()
        if not mid or mid in seen:
            raise ValueError(f"model_id trống hoặc bị trùng: {mid!r}")
        seen.add(mid)
        if entry["role_group"] not in ("chat", "decision_only"):
            raise ValueError(f"role_group không hợp lệ cho {mid}: {entry['role_group']!r}")
        if entry["endpoint_kind"] not in ("chat_completions", "gemini_decisions"):
            raise ValueError(f"endpoint_kind không hợp lệ cho {mid}: {entry['endpoint_kind']!r}")
        pricing = entry["pricing"]
        if not isinstance(pricing, dict) or pricing.get("kind") not in ("token", "tiered_token", "per_call"):
            raise ValueError(f"pricing.kind không hợp lệ cho {mid}: {pricing!r}")
        if pricing["kind"] == "tiered_token":
            tiers = pricing.get("tiers")
            if not isinstance(tiers, list) or not tiers:
                raise ValueError(f"pricing.tiers rỗng ở model {mid}")
    return data


def load_catalog(path: Path | None = None) -> dict[str, Any]:
    """Đọc và xác thực `harness/runtime/config/models_allowed.json`."""
    target = path or MODELS_ALLOWED_PATH
    data = json.loads(target.read_text(encoding="utf-8"))
    return validate_catalog(data)


def _index_models(catalog: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    cat = validate_catalog(catalog) if catalog is not None else load_catalog()
    return {str(m["model_id"]): m for m in cat["models"]}


def list_models(role_group: str | None = None, catalog: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    cat = validate_catalog(catalog) if catalog is not None else load_catalog()
    models = list(cat["models"])
    if role_group is not None:
        models = [m for m in models if m.get("role_group") == role_group]
    return models


def get_model(
    model_id: str,
    role: str = "planner",
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Tra cứu một model trong bảng; từ chối model lạ hoặc sai vai trò."""
    mid = str(model_id or "").strip()
    by_id = _index_models(catalog)
    if mid not in by_id:
        allowed = ", ".join(by_id.keys())
        raise UnlistedModelError(
            f"Model {mid!r} không thuộc danh sách được phép trong harness/runtime/config/models_allowed.json ({allowed})."
        )
    entry = by_id[mid]
    if role in ("planner", "chat") and entry["role_group"] != "chat":
        raise InvalidModelRoleError(
            f"Model {mid!r} có role_group={entry['role_group']!r}, không được dùng làm model lập kế hoạch chính."
        )
    if role == "decision_native" and entry["endpoint_kind"] != "gemini_decisions":
        raise InvalidModelRoleError(
            f"Model {mid!r} không phải endpoint /gemini-decisions (endpoint_kind={entry['endpoint_kind']!r})."
        )
    return entry


def _base_unit_score(entry: dict[str, Any]) -> float:
    """Chỉ số so sánh chi phí cơ sở giữa các model chat (đọc thuần từ pricing trong JSON)."""
    p = entry["pricing"]
    kind = p["kind"]
    if kind == "token":
        return float(p["input_per_1m"]) + float(p["output_per_1m"])
    if kind == "tiered_token":
        first_tier = p["tiers"][0]
        return float(first_tier["input_per_1m"]) + float(first_tier["output_per_1m"])
    if kind == "per_call":
        return float(p["usd_per_call"])
    return float("inf")


def cheapest_chat_model(catalog: dict[str, Any] | None = None) -> str:
    """Tính động tên model chat rẻ nhất từ bảng giá `harness/runtime/config/models_allowed.json` (không hardcode tên)."""
    chats = list_models(role_group="chat", catalog=catalog)
    if not chats:
        raise ValueError("harness/runtime/config/models_allowed.json không có model chat nào")
    best = min(chats, key=_base_unit_score)
    return str(best["model_id"])


def _select_tier(tiers: list[dict[str, Any]], prompt_tokens: int) -> dict[str, Any]:
    for tier in tiers:
        limit = tier.get("max_prompt_tokens")
        if limit is None or prompt_tokens <= int(limit):
            return tier
    return tiers[-1]


def compute_standardized_cost(
    model_id: str,
    usage: dict[str, Any],
    catalog: dict[str, Any] | None = None,
) -> float:
    """Tính chi phí chuẩn USD theo bảng giá duy nhất (KHÔNG trừ giảm giá cache; output_tokens đã gồm reasoning).

    Hỗ trợ đủ 3 kiểu giá trong `harness/runtime/config/models_allowed.json`:
      - `token`: toàn bộ `input_tokens` × `input_per_1m` + `output_tokens` × `output_per_1m`
      - `tiered_token`: chọn bậc theo tổng `input_tokens` (prompt > ngưỡng sang bậc cao hơn)
      - `per_call`: `usd_per_call` × `calls` (mặc định 1 lượt gọi)
    """
    entry = get_model(model_id, role="any", catalog=catalog)
    p = entry["pricing"]
    kind = p["kind"]
    if kind == "per_call":
        calls = int(usage.get("calls", 1))
        return float(p["usd_per_call"]) * calls

    in_tok = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    out_tok = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)

    if kind == "token":
        in_rate = float(p["input_per_1m"])
        out_rate = float(p["output_per_1m"])
    elif kind == "tiered_token":
        tier = _select_tier(p["tiers"], in_tok)
        in_rate = float(tier["input_per_1m"])
        out_rate = float(tier["output_per_1m"])
    else:
        raise ValueError(f"Kiểu pricing không hỗ trợ: {kind!r}")

    return (in_tok / 1_000_000.0) * in_rate + (out_tok / 1_000_000.0) * out_rate


def compute_cache_adjusted_cost(
    model_id: str,
    usage: dict[str, Any],
    catalog: dict[str, Any] | None = None,
) -> float:
    """Ước tính chi phí thực có trừ giảm giá cache (chỉ dùng đối chiếu với cổng, KHÔNG dùng tính điểm E)."""
    entry = get_model(model_id, role="any", catalog=catalog)
    p = entry["pricing"]
    kind = p["kind"]
    if kind == "per_call":
        return float(p["usd_per_call"]) * int(usage.get("calls", 1))

    in_tok = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    out_tok = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    cached_tok = min(in_tok, max(0, int(usage.get("cached_input_tokens") or 0)))
    uncached_tok = in_tok - cached_tok

    if kind == "token":
        in_rate = float(p["input_per_1m"])
        out_rate = float(p["output_per_1m"])
    else:
        tier = _select_tier(p["tiers"], in_tok)
        in_rate = float(tier["input_per_1m"])
        out_rate = float(tier["output_per_1m"])

    cache_rate = p.get("cache_read_per_1m")
    eff_cache_rate = float(cache_rate) if cache_rate is not None else in_rate
    return (
        (uncached_tok / 1_000_000.0) * in_rate
        + (cached_tok / 1_000_000.0) * eff_cache_rate
        + (out_tok / 1_000_000.0) * out_rate
    )


def format_price_table(catalog: dict[str, Any] | None = None) -> str:
    """Định dạng bảng 6 model & đơn giá đọc trực tiếp từ `harness/runtime/config/models_allowed.json` cho CLI."""
    cat = validate_catalog(catalog) if catalog is not None else load_catalog()
    lines = [
        "=" * 92,
        f" Lab 27 · Bảng Model Được Phép & Đơn Giá Duy Nhất (cập nhật: {cat.get('price_checked_on', '?')})",
        f" Nguồn: {cat.get('source', 'harness/runtime/config/models_allowed.json')} · Mặc định rẻ nhất: {cheapest_chat_model(cat)}",
        "=" * 92,
        f"{'Model ID':<24} {'Nhóm':<14} {'Vision':<7} {'Temp':<6} {'Reasoning':<16} {'Đơn giá (USD)'}",
        "-" * 92,
    ]
    for m in cat["models"]:
        p = m["pricing"]
        if p["kind"] == "token":
            price_s = f"in {p['input_per_1m']:.2f} / out {p['output_per_1m']:.2f} per 1M"
            if p.get("cache_read_per_1m") is not None:
                price_s += f" (cache {p['cache_read_per_1m']:.2f})"
        elif p["kind"] == "tiered_token":
            t0, t1 = p["tiers"][0], p["tiers"][-1]
            price_s = (
                f"<=100k: {t0['input_per_1m']:.2f}/{t0['output_per_1m']:.2f}, "
                f">100k: {t1['input_per_1m']:.2f}/{t1['output_per_1m']:.2f} per 1M"
            )
        else:
            price_s = f"{p['usd_per_call']:.4f} / call"
        r_cfg = m["reasoning"]
        r_str = (
            f"{r_cfg['default_level']} ({'off OK' if r_cfg['can_disable'] else 'min low'})"
            if r_cfg.get("wire_param")
            else "n/a"
        )
        lines.append(
            f"{m['model_id']:<24} {m['role_group']:<14} "
            f"{'yes' if m['supports_vision'] else 'no':<7} "
            f"{'yes' if m['supports_temperature'] else 'no':<6} "
            f"{r_str:<16} {price_s}"
        )
    lines.append("=" * 92)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m harness.runtime.models_catalog", description="Xem danh mục 6 model và bảng giá duy nhất")
    ap.add_argument("--list", action="store_true", help="In bảng model và đơn giá (mặc định)")
    ap.add_argument("--json", action="store_true", help="In nguyên nội dung harness/runtime/config/models_allowed.json")
    args = ap.parse_args(argv)
    cat = load_catalog()
    if args.json:
        print(json.dumps(cat, ensure_ascii=False, indent=2))
    else:
        print(format_price_table(cat))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
