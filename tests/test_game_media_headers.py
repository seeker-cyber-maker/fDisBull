"""Authored headers for game media recognition; no game data is included."""
import struct

import pytest

from fdisbull.format_registry import format_catalog, identify_file


def found(tmp_path, raw):
    path = tmp_path / "file"
    path.write_bytes(raw)
    return identify_file(path)["identification"]


def pack(size=4, extent=12):
    return b"PACK" + struct.pack("<2I", 16, 64) + b"data" + b"maps/a.bsp".ljust(56, b"\0") + struct.pack("<2I", extent, size)


def wad(size=4):
    return b"PWAD" + struct.pack("<2i", 2, 16) + b"data" + struct.pack("<2i8s", 0, 0, b"MARK") + struct.pack("<2i8s", 12, size, b"LUMP")


def vmd(index=816, width=320):
    raw = bytearray(816)
    struct.pack_into("<H", raw, 0, 0x32E)
    struct.pack_into("<H", raw, 6, 2)
    struct.pack_into("<2H", raw, 12, width, 200)
    struct.pack_into("<I", raw, 812, index)
    return bytes(raw) + bytes(12)


def ogg(body=b"\x01vorbis\0"):
    return b"OggS\0\x02" + bytes(20) + bytes([1, len(body)]) + body


def sol(amount=8, rate=22050):
    return b"\x8d\x0bSOL\0" + struct.pack("<HBI", rate, 0, amount) + bytes(8)


def robot(version=5):
    raw = bytearray(80)
    raw[:6] = b"\x16\0SOL\0"
    struct.pack_into("<H", raw, 6, version)
    struct.pack_into("<2H", raw, 14, 3, 16)
    return bytes(raw)


def fsb5(data=8):
    return b"FSB5" + struct.pack("<6I", 1, 1, 8, 0, data, 15) + bytes(32) + bytes(16)


def rnc(packed=4):
    return b"RNC\x01" + struct.pack(">2I", 9, packed) + bytes(6) + bytes(4)


GOOD = [(pack(), "quake-pack"), (wad(), "doom-wad"), (vmd(), "sierra-vmd"), (ogg(), "ogg"), (sol(), "sierra-sol"),
        (robot(), "sierra-robot"), (b"SOU \0\0\0\0VCTL" + bytes(16), "scumm-sou"), (fsb5(), "fmod-fsb5"), (rnc(), "rnc"),
        (b"SZDD\x88\xf0\x27\x33A\0" + struct.pack("<I", 9) + bytes(4), "ms-szdd"),
        (b"KWAJ\x88\xf0\x27\xd1" + struct.pack("<3H", 3, 14, 0) + bytes(4), "ms-kwaj"),
        (b"TPWM" + bytes(range(16)), "blue-byte-tpwm")]


@pytest.mark.parametrize("raw,ident", GOOD, ids=[g[1] for g in GOOD])
def test_recognised_without_a_decoding_claim(tmp_path, raw, ident):
    result = found(tmp_path, raw)
    assert result["format_id"] == ident and result["header_valid"]
    assert not result["full_decode"] and not result["native_runtime_tested"]
    assert ident in {row["format_id"] for row in format_catalog()["formats"]}


@pytest.mark.parametrize("raw", [pack(size=999), pack()[:-1], wad(size=999), wad()[:-1], sol(amount=99), sol(rate=1),
                                 robot(version=9), fsb5(data=999), rnc(packed=99), ogg()[:-1], b"SOU \0\0\0\0JUNK" + bytes(16)])
def test_contradictory_headers_are_invalid(tmp_path, raw):
    assert found(tmp_path, raw)["status"] == "recognized-invalid"


@pytest.mark.parametrize("raw", [vmd(index=9999), vmd(width=0), vmd()[:700], bytes(16) + struct.pack("<2I", 800, 22650) + bytes(64)])
def test_weak_or_different_signatures_stay_unknown(tmp_path, raw):
    assert found(tmp_path, raw)["status"] == "unknown"


def test_wad_has_one_owner_and_retains_decoding(tmp_path):
    from fdisbull.format_registry import _decoder_role
    rows = [row for row in format_catalog()["formats"] if row["format_id"] == "doom-wad"]
    assert len(rows) == 1 and rows[0]["category"] == "resource-container"
    assert _decoder_role("doom-wad") == "media-decoder-and-extractor"
    match = found(tmp_path, wad())
    assert match["metadata"]["directory_checked"] is True
    assert match["metadata"]["lump_count"] == 2


def test_pack_reports_its_bounded_directory_scan(tmp_path):
    from fdisbull.format_registry import MAX_TABLE_BYTES
    count = MAX_TABLE_BYTES // 64 + 1
    entry = b"marker".ljust(56, b"\0") + struct.pack("<2I", 12, 0)
    result = found(tmp_path, b"PACK" + struct.pack("<2I", 12, count * 64) + entry * count)
    assert result["metadata"]["members_checked"] == count - 1
    assert result["metadata"]["directory_checked"] is False
    assert any("unchecked" in warning for warning in result["warnings"])
