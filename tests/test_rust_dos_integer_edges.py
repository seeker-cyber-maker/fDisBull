"""Integer predictions checked using byte serialization and exact rational division."""
from fractions import Fraction
from itertools import product

import iced_x86 as ix
import pytest

from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_scalar import scalar_result


BASE = dict(eip=0x321, eax=0x87654321, edx=0xfedcba98, ecx=0x13572468, eflags=0x23ad7)
PREFIX = {1: "f6", 2: "f7", 4: "66f7"}


def _replace(value, data):
    return int.from_bytes(data + value.to_bytes(4, "little")[len(data):], "little")


def _pair(regs, data):
    """Write an AX or DX:AX / EDX:EAX byte string without disturbing other bytes."""
    if len(data) == 2:
        return dict(regs, eax=_replace(regs["eax"], data))
    size = len(data) // 2
    return dict(regs, eax=_replace(regs["eax"], data[:size]),
                edx=_replace(regs["edx"], data[size:]))


def _check(code, regs, expected, undefined, memory=None):
    data = bytes.fromhex(code)
    ins = ix.Decoder(16, data, ip=regs["eip"]).decode()
    assert ins.len == len(data) and not ins.is_invalid
    before = regs.copy()
    if expected is None:
        with pytest.raises(UnqualifiedBoundary):
            scalar_result(ins, regs, memory)
    else:
        after, actual, mask = scalar_result(ins, regs, memory)
        assert (actual, mask) == (memory, undefined)
        # Compare every defined and preserved bit, including control flags.
        assert dict(after, eflags=after["eflags"] & ~mask) == dict(
            expected, eip=before["eip"] + len(data), eflags=expected["eflags"] & ~mask)
    assert regs == before


def _fits(value, size, signed):
    try:
        value.to_bytes(size, "little", signed=signed)
    except OverflowError:
        return False
    return True


def _edges(size, signed):
    limit = 2 ** (8 * size - int(signed))
    common = [0, 1, 2, 3, limit - 2, limit - 1]
    return common + ([-1, -2, -3, -limit, 1 - limit] if signed else [limit // 2])


@pytest.mark.parametrize("size,signed", list(product((1, 2, 4), (False, True))))
def test_implicit_multiply(size, signed):
    code = PREFIX[size] + ("2f" if signed else "27")  # IMUL/MUL [BX]
    for a, b in product(_edges(size, signed), repeat=2):
        regs = dict(BASE, eax=_replace(BASE["eax"], a.to_bytes(size, "little", signed=signed)))
        expected = _pair(regs, (a * b).to_bytes(2 * size, "little", signed=signed))
        if _fits(a * b, size, signed):
            expected["eflags"] &= ~0x801
        else:
            regs["eflags"] &= ~0x801  # also require transitions from clear to set
        _check(code, regs, expected, 0xd4, b.to_bytes(size, "little", signed=signed))


@pytest.mark.parametrize("size,signed", list(product((1, 2, 4), (False, True))))
def test_division_rounding_and_quotient_limits(size, signed):
    code = PREFIX[size] + ("3f" if signed else "37")  # IDIV/DIV [BX]
    limit = 2 ** (8 * size - int(signed))
    for divisor in _edges(size, signed):
        dividends = set(_edges(2 * size, signed))
        # Straddle both quotient limits by one dividend unit. Fraction avoids
        # rounding even for the 64-bit dividend directly below a multiple.
        for q in ([limit, -limit, -limit - 1] if signed else [limit]):
            dividends.update(q * divisor + delta for delta in (-1, 0, 1))
        for dividend in sorted(dividends):
            if not _fits(dividend, 2 * size, signed):
                continue
            regs = _pair(BASE, dividend.to_bytes(2 * size, "little", signed=signed))
            expected = None
            if divisor:
                q = int(Fraction(dividend, divisor))
                if _fits(q, size, signed):
                    r = abs(dividend) % abs(divisor)
                    if dividend < 0:
                        r = -r
                    expected = _pair(regs, q.to_bytes(size, "little", signed=signed)
                                     + r.to_bytes(size, "little", signed=signed))
            _check(code, regs, expected, 0x8d5, divisor.to_bytes(size, "little", signed=signed))


@pytest.mark.parametrize("size", [2, 4])
def test_explicit_imul_sources_and_truncation(size):
    prefix = "66" if size == 4 else ""
    for a, b in product(_edges(size, True), [-128, -1, 0, 1, 127]):
        source = a.to_bytes(size, "little", signed=True)
        regs = dict(BASE, eax=_replace(BASE["eax"], source),
                    edx=_replace(BASE["edx"], b.to_bytes(size, "little", signed=True)))
        low = (a * b).to_bytes(size * 2, "little", signed=True)[:size]
        expected = dict(regs, eax=_replace(regs["eax"], low))
        if _fits(a * b, size, True):
            expected["eflags"] &= ~0x801
        _check(prefix + "0fafc2", regs, expected, 0xd4)  # IMUL AX,DX
        _check(prefix + "6bc0" + b.to_bytes(1, "little", signed=True).hex(),
               regs, expected, 0xd4)  # IMUL AX,AX,imm8
        # The old destination must not participate in three-operand IMUL.
        stale = dict(regs, eax=regs["eax"] ^ 0x55)
        _check(prefix + "6907" + b.to_bytes(size, "little", signed=True).hex(),
               stale, expected, 0xd4, source)  # IMUL AX,[BX],imm16/32


@pytest.mark.parametrize("code,ax,dx,new_ax,new_dx,mask", [
    ("86e0", 0x1234, 0xabcd, 0x3412, 0xabcd, 0),    # XCHG AH,AL
    ("0fbec4", 0x8012, 0xabcd, 0xff80, 0xabcd, 0),  # MOVSX AX,AH
    ("0fb6c4", 0x8012, 0xabcd, 0x80, 0xabcd, 0),    # MOVZX AX,AH
    ("f6e4", 0xff02, 0xabcd, 510, 0xabcd, 0xd4),   # MUL AH
    ("f6f0", 0x0103, 0xabcd, 0x0156, 0xabcd, 0x8d5),  # DIV AL, 259 / 3
    ("f7f8", 0xfffd, 0xffff, 1, 0, 0x8d5),         # IDIV AX, -3 / -3
])
def test_alias_reads_before_writes(code, ax, dx, new_ax, new_dx, mask):
    regs = dict(BASE, eax=0xaaaa0000 + ax, edx=0xbbbb0000 + dx)
    expected = dict(regs, eax=0xaaaa0000 + new_ax, edx=0xbbbb0000 + new_dx)
    _check(code, regs, expected, mask)


def test_doubleword_alias_signed_divisor_and_product():
    # EDX:EAX = -8, divisor EAX = -8. Both implicit outputs overlap inputs.
    regs = dict(BASE, edx=0xffffffff, eax=0xfffffff8)
    _check("66f7f8", regs, dict(regs, eax=1, edx=0), 0x8d5)
    # Signed multiplication by the original high half, -8 * -1.
    _check("66f7ea", regs, dict(regs, eax=8, edx=0, eflags=regs["eflags"] & ~0x801), 0xd4)


@pytest.mark.parametrize("code,size", [("98", 1), ("6698", 2), ("99", 2), ("6699", 4)])
def test_sign_conversions_preserve_flags_and_unused_bytes(code, size):
    for value in _edges(size, True):
        data = value.to_bytes(size, "little", signed=True)
        regs = dict(BASE, eax=_replace(BASE["eax"], data))
        wide = value.to_bytes(2 * size, "little", signed=True)
        if code.endswith("98"):
            expected = dict(regs, eax=_replace(regs["eax"], wide))
        else:
            expected = dict(regs, edx=_replace(regs["edx"], wide[size:]))
        _check(code, regs, expected, 0)


def test_flag_transfer_reserved_bits_and_preserved_overflow():
    for byte in range(256):
        regs = dict(BASE, eax=0x12340056 + byte * 256)
        flags = (BASE["eflags"] & ~0xd5) | (byte & 0xd5)
        _check("9e", regs, dict(regs, eflags=flags), 0)  # SAHF
        _check("9f", dict(regs, eflags=flags),
               dict(regs, eflags=flags, eax=0x12340056 + ((byte & 0xd5) | 2) * 256), 0)
