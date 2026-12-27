"""Tool selection only. Fixture tests independently verify assembled byte digests."""
import os

import pytest

from support.dos_binutils import x86_binutils


@pytest.fixture
def tools(tmp_path, monkeypatch):
    monkeypatch.delenv('FDISBULL_AS', raising=False)
    monkeypatch.delenv('FDISBULL_LD', raising=False)
    monkeypatch.setenv('PATH', str(tmp_path))

    def supply(name):
        p = tmp_path / name
        p.touch(mode=0o700)
        return str(p)

    return supply


def test_ordinary_tools_and_complete_cross_pair(tools):
    fallback = (tools('as'), tools('ld'))
    assert x86_binutils() == fallback
    assembler = tools('i686-elf-as')
    assert x86_binutils() == fallback
    linker = tools('i686-elf-ld')
    assert x86_binutils() == (assembler, linker)


def test_explicit_binutils_override_both_detected_pairs(tools, monkeypatch):
    for name in ('as', 'ld', 'i686-elf-as', 'i686-elf-ld'):
        tools(name)
    selected = (tools('my-as'), tools('my-ld'))
    monkeypatch.setenv('FDISBULL_AS', selected[0])
    monkeypatch.setenv('FDISBULL_LD', os.path.basename(selected[1]))
    assert x86_binutils() == selected


@pytest.mark.parametrize('key', ['FDISBULL_AS', 'FDISBULL_LD'])
def test_missing_override_is_never_replaced(tools, monkeypatch, key):
    for name in ('as', 'ld', 'i686-elf-as', 'i686-elf-ld'):
        tools(name)
    monkeypatch.setenv(key, 'missing')
    with pytest.raises(pytest.fail.Exception, match=key):
        x86_binutils()
