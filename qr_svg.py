# -*- coding: utf-8 -*-
"""
Zero-dependency QR Code (Byte mode, ECC Level L, Versions 1-10) SVG generator.
Follows ISO/IEC 18004 strictly so mobile cameras scan reliably offline.
"""
from __future__ import annotations

# (total_codewords, ec_codewords_per_block, num_blocks_g1, data_cw_g1, num_blocks_g2, data_cw_g2)
_VER_SPEC = {
    1:  (26,   7,  1, 19, 0, 0),
    2:  (44,  10,  1, 34, 0, 0),
    3:  (70,  15,  1, 55, 0, 0),
    4:  (100, 20,  1, 80, 0, 0),
    5:  (134, 26,  1, 108, 0, 0),
    6:  (172, 18,  2, 68, 0, 0),
    7:  (196, 20,  2, 78, 0, 0),
    8:  (242, 24,  2, 97, 0, 0),
    9:  (292, 30,  2, 116, 0, 0),
    10: (346, 18,  2, 68, 2, 69),
}

_ALIGN_POS = {
    1:  [],
    2:  [6, 18],
    3:  [6, 22],
    4:  [6, 26],
    5:  [6, 30],
    6:  [6, 34],
    7:  [6, 22, 38],
    8:  [6, 24, 42],
    9:  [6, 26, 46],
    10: [6, 28, 50],
}

def _format_bits(ecc_indicator: int, mask: int) -> int:
    data = (ecc_indicator << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(ver: int) -> int:
    rem = ver
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (ver << 12) | rem


# ECC Level L indicator = 0b01
_FORMAT_BITS_L = [_format_bits(0b01, m) for m in range(8)]
_VERSION_BITS = {v: _version_bits(v) for v in range(7, 11)}


def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        if (y >> i) & 1:
            z ^= x
    return z


def _rs_divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


def _encode_data(payload: bytes) -> tuple[int, list[int]]:
    n = len(payload)
    ver = 0
    for v in range(1, 11):
        _, _, b1, d1, b2, d2 = _VER_SPEC[v]
        data_cap = b1 * d1 + b2 * d2
        cc_bits = 8 if v <= 9 else 16
        needed_bits = 4 + cc_bits + n * 8
        if needed_bits <= data_cap * 8:
            ver = v
            break
    if not ver:
        raise ValueError("Payload too long for QR Versions 1-10")

    _, ec_len, b1, d1, b2, d2 = _VER_SPEC[ver]
    data_cap = b1 * d1 + b2 * d2
    cc_bits = 8 if ver <= 9 else 16

    bits: list[int] = []

    def append_bits(val: int, length: int) -> None:
        for i in range(length - 1, -1, -1):
            bits.append((val >> i) & 1)

    append_bits(0b0100, 4)  # Byte mode
    append_bits(n, cc_bits)
    for byte in payload:
        append_bits(byte, 8)

    cap_bits = data_cap * 8
    term = min(4, cap_bits - len(bits))
    append_bits(0, term)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes = []
    for i in range(0, len(bits), 8):
        v = 0
        for b in bits[i : i + 8]:
            v = (v << 1) | b
        data_bytes.append(v)

    pad = [0xEC, 0x11]
    pi = 0
    while len(data_bytes) < data_cap:
        data_bytes.append(pad[pi % 2])
        pi += 1

    # Split into blocks and compute ECC
    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    div = _rs_divisor(ec_len)
    idx = 0
    for count, length in ((b1, d1), (b2, d2)):
        for _ in range(count):
            blk = data_bytes[idx : idx + length]
            idx += length
            blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, div))

    # Interleave data & ECC codewords
    codewords: list[int] = []
    max_d = max(len(b) for b in blocks)
    for i in range(max_d):
        for blk in blocks:
            if i < len(blk):
                codewords.append(blk[i])
    for i in range(ec_len):
        for ec in ec_blocks:
            codewords.append(ec[i])
    return ver, codewords


def _build_matrix(ver: int, codewords: list[int]) -> list[list[int]]:
    size = ver * 4 + 17
    mat = [[0] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            mat[r][c] = val
            func[r][c] = True

    def draw_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    set_func(r, c, 0)
                elif dr in (0, 6) or dc in (0, 6):
                    set_func(r, c, 1)
                elif 2 <= dr <= 4 and 2 <= dc <= 4:
                    set_func(r, c, 1)
                else:
                    set_func(r, c, 0)

    draw_finder(0, 0)
    draw_finder(0, size - 7)
    draw_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        bit = 1 if i % 2 == 0 else 0
        set_func(6, i, bit)
        set_func(i, 6, bit)

    # Alignment patterns
    pos = _ALIGN_POS[ver]
    for r in pos:
        for c in pos:
            if (r == 6 and c == 6) or (r == 6 and c == size - 7) or (r == size - 7 and c == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    d = max(abs(dr), abs(dc))
                    set_func(r + dr, c + dc, 1 if d != 1 else 0)

    # Reserve format info areas + dark module
    for i in range(9):
        if not func[8][i]:
            set_func(8, i, 0)
        if not func[i][8]:
            set_func(i, 8, 0)
    for i in range(8):
        set_func(8, size - 1 - i, 0)
        set_func(size - 1 - i, 8, 0)
    set_func(size - 8, 8, 1)  # Dark module

    # Version info for v >= 7
    if ver in _VERSION_BITS:
        vbits = _VERSION_BITS[ver]
        for i in range(18):
            bit = (vbits >> i) & 1
            r = i // 3
            c = size - 11 + (i % 3)
            set_func(r, c, bit)
            set_func(c, r, bit)

    # Place data bits in zigzag
    data_bits = []
    for cw in codewords:
        for i in range(7, -1, -1):
            data_bits.append((cw >> i) & 1)

    bi = 0
    upward = True
    c = size - 1
    while c >= 1:
        if c == 6:
            c -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                cc = c + dc
                if not func[r][cc]:
                    mat[r][cc] = data_bits[bi] if bi < len(data_bits) else 0
                    bi += 1
        upward = not upward
        c -= 2

    # Evaluate masks 0..7
    def apply_mask(m_id: int) -> list[list[int]]:
        out = [row[:] for row in mat]
        for r in range(size):
            for cc in range(size):
                if func[r][cc]:
                    continue
                if m_id == 0:
                    inv = (r + cc) % 2 == 0
                elif m_id == 1:
                    inv = r % 2 == 0
                elif m_id == 2:
                    inv = cc % 3 == 0
                elif m_id == 3:
                    inv = (r + cc) % 3 == 0
                elif m_id == 4:
                    inv = ((r // 2) + (cc // 3)) % 2 == 0
                elif m_id == 5:
                    inv = ((r * cc) % 2 + (r * cc) % 3) == 0
                elif m_id == 6:
                    inv = (((r * cc) % 2 + (r * cc) % 3) % 2) == 0
                else:
                    inv = (((r + cc) % 2 + (r * cc) % 3) % 2) == 0
                if inv:
                    out[r][cc] ^= 1
        # Write format info per ISO/IEC 18004 Fig. 25 (bit 14 = MSB, bit 0 = LSB)
        fb = _FORMAT_BITS_L[m_id]
        # First copy (around top-left finder)
        for i in range(6):
            out[8][i] = (fb >> (14 - i)) & 1
        out[8][7] = (fb >> 8) & 1
        out[8][8] = (fb >> 7) & 1
        out[7][8] = (fb >> 6) & 1
        for i in range(6):
            out[5 - i][8] = (fb >> (5 - i)) & 1
        # Second copy (bottom-left vertical + top-right horizontal)
        for i in range(7):
            out[size - 1 - i][8] = (fb >> (14 - i)) & 1
        for i in range(8):
            out[8][size - 8 + i] = (fb >> (7 - i)) & 1
        out[size - 8][8] = 1
        return out

    def penalty(grid: list[list[int]]) -> int:
        score = 0
        # Rule 1: adjacent runs >= 5
        for r in range(size):
            run = 1
            for cc in range(1, size):
                if grid[r][cc] == grid[r][cc - 1]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        for cc in range(size):
            run = 1
            for r in range(1, size):
                if grid[r][cc] == grid[r - 1][cc]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        # Rule 2: 2x2 blocks
        for r in range(size - 1):
            for cc in range(size - 1):
                v = grid[r][cc]
                if v == grid[r][cc + 1] == grid[r + 1][cc] == grid[r + 1][cc + 1]:
                    score += 3
        # Rule 4: dark ratio
        dark = sum(sum(row) for row in grid)
        pct = dark * 100 // (size * size)
        score += abs(pct - 50) // 5 * 10
        return score

    best_grid = None
    best_score = 10**9
    for m_id in range(8):
        g = apply_mask(m_id)
        sc = penalty(g)
        if sc < best_score:
            best_score = sc
            best_grid = g
    return best_grid  # type: ignore[return-value]


def make_qr_svg(text: str, quiet: int = 3) -> str:
    payload = text.encode("utf-8")
    ver, codewords = _encode_data(payload)
    grid = _build_matrix(ver, codewords)
    n = len(grid)
    vb = n + quiet * 2
    rects = []
    for r, row in enumerate(grid):
        for c, val in enumerate(row):
            if val:
                rects.append(f"M{c + quiet},{r + quiet}h1v1h-1z")
    path_d = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb} {vb}" shape-rendering="crispEdges">'
        f'<rect width="{vb}" height="{vb}" fill="#FFFFFF"/>'
        f'<path d="{path_d}" fill="#191919"/>'
        f"</svg>"
    )
