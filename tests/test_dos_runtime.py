"""The opt-in raw DOS archive must be independent of the default Wine/DOS base."""
import gzip
import hashlib
import json
from pathlib import PurePosixPath
import stat
import sys

import pytest

from fdisbull import dos_runtime, wine_runtime


def archive(entries):
    buf = bytearray()
    for inode, (name, data) in enumerate([*entries, ("TRAILER!!!", b"")], 1):
        name = name.encode() + b"\0"
        fields = (inode, stat.S_IFREG | 0o755, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name), 0)
        buf.extend(b"070701" + b"".join(f"{n:08x}".encode() for n in fields) + name)
        buf.extend(bytes(-len(buf) % 4))
        buf.extend(data)
        buf.extend(bytes(-len(buf) % 4))
    return bytes(buf)


def members(data):
    offset = 0
    while offset < len(data):
        assert offset % 4 == 0 and data[offset:offset + 6] == b"070701"
        fields = [int(data[i:i + 8], 16) for i in range(offset + 6, offset + 110, 8)]
        size, namesize = fields[6], fields[11]
        offset += 110
        name = data[offset:offset + namesize]
        assert name.endswith(b"\0")
        offset = (offset + namesize + 3) & ~3
        assert offset + size <= len(data)
        yield str(PurePosixPath(name[:-1].decode())), fields[1], data[offset:offset + size]
        offset = (offset + size + 3) & ~3
    assert offset == len(data)


@pytest.fixture
def runtime_inputs(tmp_path):
    base = tmp_path / "base.cpio.gz"
    binary = tmp_path / "dosbox-x"
    binary.write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00" + b"selected ELF")
    retained = [("usr/lib/x86_64-linux-gnu/winedata", b"separate"),
                ("usr/lib/gcc-helpers/libgcc.so", b"library"),
                ("usr/bin/python3", b"python"),
                ("opt/fdisbull/dosbox-x.cfg", b"configuration")]
    old = [("./init", b"old init"), ("./opt//fdisbull/./dosbox-x", b"old executable"),
           ("opt/fdisbull/remote/dosbox_rpc.py", b"old module")]
    omit = [("usr/lib/x86_64-linux-gnu/wine/foo", b"wine"),
            ("./usr/lib/gcc/foo", b"compiler"), ("usr/include/foo", b"headers"),
            ("opt/probes/foo", b"old probe")]
    # A base can contain both a Linux member and a previous application overlay.
    base.write_bytes(gzip.compress(archive(retained + omit)) + gzip.compress(archive(old)))
    return base, binary, retained, omit + old


def test_dos_only_cpio_prepares_an_independent_guest(runtime_inputs, tmp_path, monkeypatch, capsys):
    base, elf, retained, removed = runtime_inputs
    original = base.read_bytes()
    output = tmp_path / "guest.cpio"
    monkeypatch.setattr(sys, "argv", ["dos_runtime", "--dos-only-cpio", "--base-initramfs",
                                     str(base), "--dosbox", str(elf), "--output", str(output)])
    dos_runtime.main()
    result = json.loads(capsys.readouterr().out)
    assert result == json.loads((tmp_path / "guest.cpio.json").read_text())
    assert base.read_bytes() == original and result["compression"] == "none"
    assert result["base_sha256"] == hashlib.sha256(original).hexdigest()
    raw = output.read_bytes()
    assert result["runtime_sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["omitted_bytes"] == sum(len(data) for _, data in removed)
    assert result["retained_base_bytes"] == sum(len(data) for _, data in retained)
    expected = {**dos_runtime.resources(), "opt/fdisbull/dosbox-x": elf}
    assert result["resources"] == {k: hashlib.sha256(v.read_bytes()).hexdigest()
                                   for k, v in expected.items()}
    rows = [(name, data) for name, mode, data in members(raw)
            if stat.S_ISREG(mode) and name != "TRAILER!!!"]
    assert rows == retained + [(k, v.read_bytes()) for k, v in expected.items()]


def test_dos_only_cpio_does_not_change_default_wine_or_dos(runtime_inputs, tmp_path):
    base, elf, _, _ = runtime_inputs
    before = wine_runtime.OMIT
    dos_runtime.prepare(base, tmp_path / "raw", elf, dos_only_cpio=True)
    for name, prepare, args in (("dos", dos_runtime.prepare, [elf]), ("wine", wine_runtime.prepare, [])):
        output = tmp_path / name
        result = prepare(base, output, *args)
        assert result["omitted_prefixes"] == before and wine_runtime.OMIT is before
        assert "compression" not in result
        values = dict((n, data) for n, mode, data in members(gzip.decompress(output.read_bytes())))
        assert values["usr/lib/x86_64-linux-gnu/wine/foo"] == b"wine"
        assert values["usr/lib/gcc/foo"] == b"compiler"
        assert "opt/probes/foo" not in values
        assert values["init"] == (dos_runtime if name == "dos" else wine_runtime).resources()["init"].read_bytes()


@pytest.mark.parametrize("name", ["../init", "/init", "usr/lib/../init", "init\0other"])
def test_dos_only_cpio_rejects_invalid_member(runtime_inputs, tmp_path, name):
    base, elf, _, _ = runtime_inputs
    original = gzip.compress(archive([(name, b"data")]))
    base.write_bytes(original)
    with pytest.raises(ValueError, match="Non-local"):
        dos_runtime.prepare(base, tmp_path / "out", elf, dos_only_cpio=True)
    assert base.read_bytes() == original
    assert not (tmp_path / "out").exists() and not (tmp_path / "out.json").exists()


@pytest.mark.parametrize("suffix", ["", ".json"])
def test_dos_only_cpio_preserves_existing_files(runtime_inputs, tmp_path, suffix):
    base, elf, _, _ = runtime_inputs
    prior = tmp_path / ("out" + suffix)
    prior.write_bytes(b"keep me")
    with pytest.raises(FileExistsError):
        dos_runtime.prepare(base, tmp_path / "out", elf, dos_only_cpio=True)
    assert prior.read_bytes() == b"keep me"
    assert not (tmp_path / ("out" if suffix else "out.json")).exists()


def test_dos_only_cpio_requires_an_explicit_flag_and_linux_elf(runtime_inputs, tmp_path):
    base, elf, _, _ = runtime_inputs
    with pytest.raises(ValueError, match="Boolean"):
        dos_runtime.prepare(base, tmp_path / "out", elf, dos_only_cpio="false")
    elf.write_bytes(b"not an ELF")
    with pytest.raises(ValueError, match="Linux x86-64"):
        dos_runtime.prepare(base, tmp_path / "out", elf, dos_only_cpio=True)
    assert not (tmp_path / "out").exists()
