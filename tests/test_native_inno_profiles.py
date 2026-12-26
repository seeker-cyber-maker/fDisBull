"""Real parser tests using authored installer structures, never game payloads."""
from hashlib import md5, sha1, sha256
import json
import lzma
import os
from pathlib import Path
import struct
import subprocess

import pytest

from fdisbull.gog_unpack import list_gog, unpack_gog
from fdisbull.native_inno import InnoRefused, NativeInno

PROFILES = ("Inno Setup Setup Data (5.5.7) (u)", "Inno Setup Setup Data (5.6.2) (u)",
            "Inno Setup Setup Data (5.5.0) (u)")


def _string(value):
    data = value.encode("utf-16le") if isinstance(value, str) else value
    return struct.pack("<I", len(data)) + data


def _block(raw, compressed):
    if compressed:
        settings = {"id": lzma.FILTER_LZMA1, "dict_size": 1 << 20,
                    "lc": 3, "lp": 0, "pb": 2}
        raw = bytes([93]) + struct.pack("<I", 1 << 20) + lzma.compress(
            raw, format=lzma.FORMAT_RAW, filters=[settings])
    import zlib
    framed = b"".join(struct.pack("<I", zlib.crc32(raw[i:i+4096])) + raw[i:i+4096]
                      for i in range(0, len(raw), 4096))
    header = struct.pack("<IB", len(framed), int(compressed))
    return struct.pack("<I", zlib.crc32(header)) + header + framed


def authored_installer(profile=PROFILES[1], *, compressed=True, compressed_header=True,
                       destination=r"{app}\direct.txt", method=4, bad_md5=False, slice_sizes=None,
                       languages=None, distinct=False, slices_per_disk=1):
    """Two direct/assembled outputs; metadata and content checksums are real.

    The fixture writer declares its layout independently of parser constants.
    This intentionally has no executable machine code despite its .exe suffix.
    """
    import zlib
    direct = b"Authored direct payload.\n"
    pieces = [b"Authored Galaxy first part.\n", b"Second authored part.\n"]
    raw_payloads = [direct, *(zlib.compress(part) for part in pieces)]
    if languages:  # The same path once per language, with different content.
        raw_payloads = [zlib.compress(f"Text for {tag}{i if distinct else ''}.\n".encode())
                        for i, tag in enumerate(languages)]
    bodies, locations, offset = [], [], 0
    slices = [bytearray(12)] if slice_sizes else None
    for payload in raw_payloads:
        stored = payload
        if compressed:
            stored = bytes([16]) + lzma.compress(payload, format=lzma.FORMAT_RAW,
                filters=[{"id": lzma.FILTER_LZMA2, "dict_size": 1 << 20}])
        body = b"zlb\x1a" + stored
        first = last = 0
        if slices:
            # Inno starts a chunk where its signature fits, then lets data flow on.
            if slice_sizes[len(slices) - 1] - len(slices[-1]) < 4:
                slices.append(bytearray(12))
            first, offset, rest = len(slices) - 1, len(slices[-1]), body
            while rest:
                room = slice_sizes[len(slices) - 1] - len(slices[-1])
                slices[-1] += rest[:room]
                rest = rest[room:]
                if rest:
                    slices.append(bytearray(12))
            last = len(slices) - 1
        locations.append(struct.pack("<IIIQQQ", first, last, offset, 0, len(payload), len(stored))
                         + sha1(payload).digest() + struct.pack("<QIIH", 0, 0, 0, 0x80 if compressed else 0))
        if not slices:
            bodies.append(body)
            offset += len(body)
    # 28 strings through setup_mutex; 5.6.1 added two before the four opaque fields.
    strings = ["Authored Inno parser fixture", *("" for _ in range(27 - (profile == PROFILES[2])))]
    if profile not in (PROFILES[0], PROFILES[2]):
        strings += ["Authored environment", "Authored associations"]
    strings += [b"", b"", b"", b"x" * 4500]
    counts = [0] * 16
    counts[7] = counts[8] = len(raw_payloads)
    ui = bytearray(10)
    ui[5] = method
    header = b"".join(_string(s) for s in strings) + struct.pack("<16I", *counts)
    header += bytes(20 + 8 + (4 if profile == PROFILES[2] else 1) + 28 + 8)
    header += struct.pack("<I", slices_per_disk) + bytes(ui) + bytes(8 + 6)
    digest = "0" * 32 if bad_md5 else md5(b"".join(pieces)).hexdigest()
    before = f"before_install('{digest}', 'DATA/assembled.txt', 2)"
    for i in range(len(raw_payloads)):
        record = [""] * 10
        if languages:
            text = zlib.decompress(raw_payloads[i])
            digest = md5(text).hexdigest()
            record = ["", rf"{{tmp}}\part{i}", "", "", "", "", "",
                      f"check_if_install('{languages[i]}#', '64#', '')",
                      f"after_install('unused', {len(raw_payloads[i])}, {len(text)})",
                      f"before_install('{digest}', 'DATA/text.txt', 1)"]
            header += b"".join(_string(s) for s in record) + bytes(20)
            header += struct.pack("<IIQHIB", i, 0, 0, 0, 0, 0)
            continue
        record[1] = destination if i == 0 else rf"{{app}}\piece{i}"
        if i:
            record[8] = f"after_install('unused', {len(raw_payloads[i])}, {len(pieces[i-1])})"
            if i == 1:
                record[9] = before
        header += b"".join(_string(s) for s in record) + bytes(20)
        header += struct.pack("<IIQHIB", i, 0, 0, 0, 0, 0)
    data_offset = 4096
    header_offset = data_offset + sum(map(len, bodies))
    encoded = profile.encode("ascii").ljust(64, b"\0")
    encoded += _block(header, compressed_header) + _block(b"".join(locations), compressed_header)
    exe_offset = header_offset + len(encoded)
    raw = bytearray(max(100000, exe_offset + 64))
    raw[data_offset:header_offset] = b"".join(bodies)
    raw[header_offset:exe_offset] = encoded
    table = b"rDlPtS" + bytes(6) + struct.pack(
        "<7I", 1, 0, exe_offset, 0, 0, header_offset, 0 if slices else data_offset)
    raw[256:300] = table + struct.pack("<I", zlib.crc32(table))
    if slices:
        for part in slices:
            part[:12] = b"idska32\x1a" + struct.pack("<I", len(part))
        return bytes(raw), [bytes(part) for part in slices]
    return bytes(raw), {"app/direct.txt": direct, "DATA/assembled.txt": b"".join(pieces)}


@pytest.fixture
def no_external_tools(monkeypatch):
    monkeypatch.setenv("PATH", "")
    def forbidden(*args, **kwargs):
        raise AssertionError("Native unpacking must not start an external process")
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(os, "system", forbidden)
    for name in ("posix_spawn", "posix_spawnp", "fork", "execv", "execve"):
        if hasattr(os, name):
            monkeypatch.setattr(os, name, forbidden)


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize("compressed_header", [False, True])
def test_full_native_round_trip(tmp_path, no_external_tools, profile, compressed, compressed_header):
    raw, expected = authored_installer(profile, compressed=compressed, compressed_header=compressed_header)
    source = tmp_path / "authored.exe"
    source.write_bytes(raw)
    listed = list_gog(source)
    assert listed["files"] == sorted(expected)
    assert listed["extractor"] == {"implementation": "fdisbull-native-inno", "profile": profile,
                                    "requires_innoextract": False}
    native = NativeInno.open(source)
    assert native.describe()["format"] == profile
    for name, data in expected.items():
        assert native.extract_one(name) == data
    output = tmp_path / "out"
    result = unpack_gog(source, output)
    assert result["installer_executed"] is False
    assert result["extractor"]["profile"] == profile
    assert {item["path"]: item["sha256"] for item in result["files"]} == {
        name: sha256(data).hexdigest() for name, data in expected.items()}
    assert all((output / name).read_bytes() == data for name, data in expected.items())
    assert source.read_bytes() == raw
    with pytest.raises(ValueError, match="already exists"):
        unpack_gog(source, output)
    assert all((output / name).read_bytes() == data for name, data in expected.items())


@pytest.mark.parametrize("profile", PROFILES)
def test_filter_and_native_manifest(tmp_path, no_external_tools, profile):
    raw, expected = authored_installer(profile)
    source = tmp_path / "authored.exe"
    source.write_bytes(raw)
    result = unpack_gog(source, tmp_path / "selected", include=["APP/"])
    assert [item["path"] for item in result["files"]] == ["app/direct.txt"]
    native = NativeInno.open(source)
    native.extract_selected(tmp_path / "native", ["app/direct.txt"])
    manifest = json.loads((tmp_path / "native/gog-native-manifest.json").read_text())
    assert manifest["profile"] == profile


@pytest.mark.parametrize("profile", ["Inno Setup Setup Data (5.5.6) (u)",
                                      "Inno Setup Setup Data (6.0.0) (u)",
                                      "Inno Setup Setup Data (5.6.2)"])
def test_unknown_versions_refuse_without_fallback(tmp_path, no_external_tools, profile):
    raw, _ = authored_installer(profile)
    source = tmp_path / "unknown.exe"
    source.write_bytes(raw)
    with pytest.raises(InnoRefused, match="unsupported data profile"):
        unpack_gog(source, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("method", [1, 2, 3, 255])
def test_unsupported_compressor_is_not_guessed(tmp_path, no_external_tools, profile, method):
    raw, _ = authored_installer(profile, method=method)
    source = tmp_path / "unknown.exe"
    source.write_bytes(raw)
    with pytest.raises(InnoRefused, match="compression method"):
        unpack_gog(source, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("damage", ["loader_crc", "header_crc", "payload_sha1", "galaxy_md5"])
def test_corruption_refuses_and_cleans_own_output(tmp_path, no_external_tools, profile, damage):
    raw, _ = authored_installer(profile, compressed=False, bad_md5=damage == "galaxy_md5")
    raw = bytearray(raw)
    if damage == "loader_crc":
        raw[296] ^= 1
    elif damage == "header_crc":
        header_offset = struct.unpack_from("<I", raw, 288)[0]
        raw[header_offset + 64] ^= 1
    elif damage == "payload_sha1":
        raw[4100] ^= 1
    source = tmp_path / "bad.exe"
    source.write_bytes(raw)
    with pytest.raises(InnoRefused):
        unpack_gog(source, tmp_path / "out")
    assert not (tmp_path / "out").exists()
    assert source.read_bytes() == raw


@pytest.mark.parametrize("destination", [r"{app}\..\outside", r"{app}\a:b", r"{app}\bad\x00name".replace(r"\x00", "\x00")])
def test_real_parser_rejects_unsafe_paths(tmp_path, no_external_tools, destination):
    raw, _ = authored_installer(destination=destination)
    source = tmp_path / "unsafe.exe"
    source.write_bytes(raw)
    with pytest.raises(ValueError):
        unpack_gog(source, tmp_path / "out")
    assert not (tmp_path / "out").exists()


EXPECTED = {"app/direct.txt": b"Authored direct payload.\n",
            "DATA/assembled.txt": b"Authored Galaxy first part.\nSecond authored part.\n"}


def write_sliced(folder, **options):
    raw, parts = authored_installer(**options)
    source = folder / "setup_authored_(1).exe"
    source.write_bytes(raw)
    for number, part in enumerate(parts, 1):
        (folder / f"setup_authored_(1)-{number}.bin").write_bytes(part)
    return source, len(parts)


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("sizes,count", [([10**6], 1), ([40, 60, 10**6], 3)])
def test_external_slices_round_trip(tmp_path, no_external_tools, profile, sizes, count):
    source, written = write_sliced(tmp_path, profile=profile, slice_sizes=sizes)
    assert written == count
    result = unpack_gog(source, tmp_path / "out")
    names = [f"setup_authored_(1)-{n}.bin" for n in range(1, count + 1)]
    assert result["external_slices"] == names
    assert [item["name"] for item in result["inputs"]] == [source.name, *names]
    assert {k: (tmp_path / "out" / k).read_bytes() for k in EXPECTED} == EXPECTED


@pytest.mark.parametrize("damage,message", [
    ("missing", "missing installer slice"), ("signature", "invalid slice signature"),
    ("truncated", "slice length mismatch"), ("payload", None)])
def test_bad_external_slice_refuses(tmp_path, no_external_tools, damage, message):
    source, _ = write_sliced(tmp_path, slice_sizes=[40, 60, 10**6])
    part = tmp_path / "setup_authored_(1)-2.bin"
    data = bytearray(part.read_bytes())
    if damage == "missing":
        part.unlink()
    else:
        if damage == "signature":
            data[0] ^= 1
        elif damage == "truncated":
            del data[-1]
        else:
            data[-1] ^= 1
        part.write_bytes(data)
    with pytest.raises(InnoRefused, match=message):
        unpack_gog(source, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_several_slices_per_disk_refuse(tmp_path, no_external_tools):
    source, _ = write_sliced(tmp_path, slice_sizes=[10**6], slices_per_disk=2)
    with pytest.raises(InnoRefused, match="slices per disk"):
        list_gog(source)


def test_language_variants_are_all_kept(tmp_path, no_external_tools):
    source = tmp_path / "authored.exe"
    source.write_bytes(authored_installer(languages=["en-US", "fr-FR", "de-DE"])[0])
    result = unpack_gog(source, tmp_path / "out")
    assert result["language_variants"] == {
        "DATA/text.txt.inno-variant-fr-FR": "DATA/text.txt",
        "DATA/text.txt.inno-variant-de-DE": "DATA/text.txt"}
    assert (tmp_path / "out/DATA/text.txt").read_bytes() == b"Text for en-US.\n"
    assert (tmp_path / "out/DATA/text.txt.inno-variant-fr-FR").read_bytes() == b"Text for fr-FR.\n"


def test_same_language_collision_still_refuses(tmp_path, no_external_tools):
    source = tmp_path / "authored.exe"
    raw, _ = authored_installer(languages=["en-US", "en-US"])
    source.write_bytes(raw)
    assert list_gog(source)["files"] == ["DATA/text.txt"]  # Identical content.
    source.write_bytes(authored_installer(languages=["en-US", "en-US"], distinct=True)[0])
    with pytest.raises(InnoRefused, match="colliding output path"):
        list_gog(source)


@pytest.mark.parametrize("languages", [
    ["en-US", "fr-FR#de-DE", "fr-FR"],
    ["en-US", "fr-FR", "fr-FR#de-DE"],
    ["en-US", "fr-FR#de-DE", "FR-fr"],
    ["en-US", "EN-us"],
    ["", "fr-FR"],
    ["en-US", "", "de-DE"],
])
def test_any_ambiguous_variant_is_refused_before_output(tmp_path, no_external_tools, languages):
    source = tmp_path / "authored.exe"
    source.write_bytes(authored_installer(languages=languages, distinct=True)[0])
    with pytest.raises(InnoRefused, match="colliding output path"):
        list_gog(source)
    assert not (tmp_path / "out").exists()


def test_identical_repeats_still_reserve_all_their_language_tags():
    from fdisbull.native_inno import resolve_repeats

    def row(tag, payload):
        return dict(kind="galaxy", path="doc/file", size=1, md5=payload,
                    check=f"check_if_install('{tag}#', '64#', '')")

    same = [row("en-US", "a"), row("de-DE", "a")]
    assert len(resolve_repeats(same, [])) == 1
    with pytest.raises(InnoRefused, match="colliding output path"):
        resolve_repeats([*same, row("de-DE", "b")], [])


def test_real_file_names_cannot_be_used_as_language_suffixes():
    from fdisbull.native_inno import resolve_repeats
    first = dict(kind="galaxy", path="doc/file", size=1, md5="a",
                 check="check_if_install('en-US#', '64#', '')")
    second = dict(first, md5="b", check="check_if_install('fr-FR#', '64#', '')")
    reserved = dict(first, path="doc/file.inno-variant-FR-fr")
    with pytest.raises(InnoRefused, match="colliding language variant"):
        resolve_repeats([first, second, reserved], [])


def test_first_slice_damage_and_symlink_refuse(tmp_path, no_external_tools):
    source, _ = write_sliced(tmp_path, slice_sizes=[40, 60, 10**6])
    first = source.with_name(source.stem + "-1.bin")
    original = first.read_bytes()
    first.write_bytes(b"?" + original[1:])
    with pytest.raises(InnoRefused, match="invalid slice signature"):
        list_gog(source)
    saved = tmp_path / "saved.bin"
    first.rename(saved)
    saved.write_bytes(original)
    first.symlink_to(saved)
    with pytest.raises(InnoRefused, match="missing installer slice"):
        list_gog(source)


def test_repeats_keep_their_input_and_cannot_reclaim_another_payload():
    from fdisbull.native_inno import resolve_repeats

    def row(tag, payload):
        return dict(kind="galaxy", path="data/file", size=1, md5=payload,
                    check=f"check_if_install('{tag}#', '64#', '')")

    good = [row("en-US", "a"), row("fr-FR#de-DE", "b"), row("de-DE", "b")]
    original = [dict(r) for r in good]
    assert [r["path"] for r in resolve_repeats(good, [])] == [
        "data/file", "data/file.inno-variant-de-DE+fr-FR"]
    assert good == original
    for ambiguous in [row("de-DE", "a"), row("", "b"), row("EN-us", "b")]:
        with pytest.raises(InnoRefused, match="colliding output path"):
            resolve_repeats([*good, ambiguous], [])
        assert good == original
