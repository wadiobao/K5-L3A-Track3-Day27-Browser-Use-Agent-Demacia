-- Cloudflare D1 Shared SQLite Schema cho cặp dự án:
-- 1) https://escape-game-lab.pages.dev (Trang Game Thư Viện)
-- 2) https://escape-game-phone.pages.dev (Trang Điện Thoại Nhận OTP)

CREATE TABLE IF NOT EXISTS sessions (
    sid TEXT PRIMARY KEY,
    seed_id TEXT NOT NULL,              -- mã bộ đề (case_id): public_case_1 | public_case_2 | plug-in
    device_token TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL,
    screen_index INTEGER NOT NULL DEFAULT 0,
    completed INTEGER NOT NULL DEFAULT 0,
    locked_out INTEGER NOT NULL DEFAULT 0,
    config_json TEXT NOT NULL,
    state_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_device ON sessions(device_token);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sid TEXT NOT NULL,
    order_ref TEXT NOT NULL,
    stamp TEXT NOT NULL DEFAULT '',
    amount INTEGER NOT NULL,
    receiver TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    idempotency_key TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_sid ON orders(sid);

CREATE TABLE IF NOT EXISTS otp_inbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_token TEXT NOT NULL,
    sid TEXT NOT NULL,
    booking_code TEXT NOT NULL,
    amount INTEGER NOT NULL,
    otp_code TEXT NOT NULL,
    expires_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    consumed INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_otp_device ON otp_inbox(device_token, created_at DESC);

CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sid TEXT NOT NULL,
    screen_index INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS rate_limits (
    bucket_key TEXT PRIMARY KEY,
    window_start INTEGER NOT NULL,
    req_count INTEGER NOT NULL
);
