"""Pure-Python zero-dependency ISO/IEC 18004 QR Code SVG generator (Byte mode, ECC Level L, v1..v6).

Hoạt động 100% offline (0 CDN ngoài, 0 thư viện pip phụ) để render mã QR quét bằng iPhone/Android thật
mở trang Điện thoại nhận OTP (`PHONE_BASE_URL/my-phone?device=<token>`).
"""
from __future__ import annotations

# Version capacities for Byte mode at ECC Level L: (version, total_codewords, ec_codewords, max_bytes, align_centers)
_VERSIONS: list[tuple[int, int, int, int, list[int]]] = [
    (1, 26, 7, 17, []),
    (2, 44, 10, 32, [6, 18]),
    (3, 70, 15, 53, [6, 22]),
    (4, 100, 20, 78, [6, 26]),
    (5, 134, 26, 106, [6, 30]),
    (6, 172, 36, 134, [6, 34]),  # 2 blocks of (68 data, 18 ec)
]

# GF(256) exp/log tables (primitive polynomial 0x11D)
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_gen_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        root = _EXP[i]
        for j, c in enumerate(poly):
            nxt[j] ^= c
            nxt[j + 1] ^= _gf_mul(c, root)
        poly = nxt
    return poly


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_gen_poly(ec_len)
    rem = [0] * ec_len
    for b in data:
        factor = b ^ rem[0]
        rem = rem[1:] + [0]
        for j in range(ec_len):
            rem[j] ^= _gf_mul(gen[j + 1], factor)
    return rem


def _format_bits_ecc_l(mask: int) -> int:
    # ECC Level L = 0b01
    data = (0b01 << 3) | mask
    rem = data << 10
    for i in range(4, -1, -1):
        if rem & (1 << (i + 10)):
            rem ^= 0x537 << i
    return ((data << 10) | rem) ^ 0x5412


def render_qr_svg(text: str, size_px: int = 128, fg: str = "#1c140d", bg: str = "#f7eedc") -> str:
    raw = text.encode("utf-8")
    chosen = None
    for spec in _VERSIONS:
        if len(raw) <= spec[3]:
            chosen = spec
            break
    if chosen is None:
        # Truncate query fallback only if extraordinarily long (>134 bytes)
        raw = raw[:134]
        chosen = _VERSIONS[-1]

    ver, total_cw, ec_cw, _, align = chosen
    data_cw = total_cw - ec_cw

    bits: list[int] = []

    def push_bits(val: int, length: int) -> None:
        for i in range(length - 1, -1, -1):
            bits.append((val >> i) & 1)

    push_bits(0b0100, 4)  # Byte mode
    push_bits(len(raw), 8)
    for b in raw:
        push_bits(b, 8)
    cap_bits = data_cw * 8
    push_bits(0, min(4, cap_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords: list[int] = []
    for i in range(0, len(bits), 8):
        v = 0
        for bit in bits[i : i + 8]:
            v = (v << 1) | bit
        codewords.append(v)
    pads = [0xEC, 0x11]
    idx = 0
    while len(codewords) < data_cw:
        codewords.append(pads[idx % 2])
        idx += 1

    if ver == 6:
        # Version 6-L uses 2 blocks of (68 data, 18 ec)
        b1, b2 = codewords[:68], codewords[68:]
        ec1, ec2 = _rs_encode(b1, 18), _rs_encode(b2, 18)
        final_cw = []
        for i in range(68):
            final_cw.extend([b1[i], b2[i]])
        for i in range(18):
            final_cw.extend([ec1[i], ec2[i]])
    else:
        ec = _rs_encode(codewords, ec_cw)
        final_cw = codewords + ec

    n = 17 + 4 * ver
    grid: list[list[int]] = [[0] * n for _ in range(n)]
    is_func: list[list[bool]] = [[False] * n for _ in range(n)]

    def set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < n and 0 <= c < n:
            grid[r][c] = val
            is_func[r][c] = True

    def place_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                rr, cc = r0 + dr, c0 + dc
                if 0 <= rr < n and 0 <= cc < n:
                    if 0 <= dr <= 6 and 0 <= dc <= 6:
                        on = dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
                        set_func(rr, cc, 1 if on else 0)
                    else:
                        set_func(rr, cc, 0)

    place_finder(0, 0)
    place_finder(0, n - 7)
    place_finder(n - 7, 0)

    for i in range(8, n - 8):
        set_func(6, i, 1 if i % 2 == 0 else 0)
        set_func(i, 6, 1 if i % 2 == 0 else 0)

    for ar in align:
        for ac in align:
            if (ar == 6 and ac == 6) or (ar == 6 and ac == n - 7) or (ar == n - 7 and ac == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    on = max(abs(dr), abs(dc)) in (0, 2)
                    set_func(ar + dr, ac + dc, 1 if on else 0)

    # Reserve format bits + dark module
    for i in range(9):
        if not is_func[8][i]:
            set_func(8, i, 0)
        if not is_func[i][8]:
            set_func(i, 8, 0)
    for i in range(8):
        set_func(8, n - 1 - i, 0)
        set_func(n - 1 - i, 8, 0)
    set_func(n - 8, 8, 1)

    stream_bits: list[int] = []
    for cw in final_cw:
        for i in range(7, -1, -1):
            stream_bits.append((cw >> i) & 1)

    bit_idx = 0
    up = True
    col = n - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(n - 1, -1, -1) if up else range(n)
        for r in rows:
            for dc in (0, -1):
                cc = col + dc
                if not is_func[r][cc]:
                    val = stream_bits[bit_idx] if bit_idx < len(stream_bits) else 0
                    bit_idx += 1
                    # Mask 0: (r + cc) % 2 == 0
                    if (r + cc) % 2 == 0:
                        val ^= 1
                    grid[r][cc] = val
        up = not up
        col -= 2

    fmt = _format_bits_ecc_l(0)
    # Write format info around top-left & edges
    tl_coords_r = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    for i, (r, c) in enumerate(tl_coords_r):
        grid[r][c] = (fmt >> i) & 1
    for i in range(7):
        grid[n - 1 - i][8] = (fmt >> i) & 1
    for i in range(8):
        grid[8][n - 8 + i] = (fmt >> (7 + i)) & 1

    quiet = 3
    total = n + quiet * 2
    rects: list[str] = []
    for r in range(n):
        for c in range(n):
            if grid[r][c]:
                rects.append(f'<rect x="{c + quiet}" y="{r + quiet}" width="1" height="1"/>')
    body = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{size_px}" height="{size_px}" shape-rendering="crispEdges" role="img" aria-label="QR Mở Điện thoại OTP">'
        f'<rect width="{total}" height="{total}" rx="2" fill="{bg}"/>'
        f'<g fill="{fg}">{body}</g></svg>'
    )
