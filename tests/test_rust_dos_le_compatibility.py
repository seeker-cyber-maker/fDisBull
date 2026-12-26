"""No real local process is launched. The probe's startup is replaced at the boundary."""
import struct
import sys

import pytest

from fdisbull.le import load_le, load_runtime_le_carrier
from fdisbull.project import Project
from fdisbull.rust_dos_le import RustDOSLESession
from fdisbull.rust_dos_probe import RustDOSProbe
from test_le_loader import le_file
from test_le_mixed_loader import mixed_le


class ReachedStartup(Exception):
    pass


def _launch(monkeypatch, tmp_path, source, *, direct, expect_launch):
    path = tmp_path / 'LOCAL.EXE'
    path.write_bytes(source)
    before = load_le(source)
    called = []

    def record(_self):
        called.append(True)
        raise ReachedStartup()

    monkeypatch.setattr(RustDOSProbe, 'start', record)
    with Project.create(tmp_path / 'flat.fdb', path, image='le') as app:
        def open_session():
            if direct:
                RustDOSLESession(app, sys.executable, tmp_path)
            else:
                app.debugger(sys.executable, tmp_path, backend='rust-dos')
        if expect_launch:
            with pytest.raises(ReachedStartup):
                open_session()
            assert called == [True]
        else:
            with pytest.raises(ValueError, match="flat 32-bit"):
                open_session()
            assert not called
        assert app.meta['format'] == 'LE'
        assert not app._live_debuggers
    assert path.read_bytes() == source
    after = load_le(source)
    assert before.metadata == after.metadata
    assert [r.data for r in before.regions] == [r.data for r in after.regions]


def _case(which):
    if which == 'mixed':
        return le_file(object_flags=(0x2045, 0x43))
    if which == 'alias':
        return le_file(object_flags=(0x2045, 0x3043))
    if which == 'symbolic':
        return le_file(fixups=[struct.pack('<BBhBH',5,0,1,2,2),b''])
    if which == 'combined':
        return mixed_le()
    raise ValueError(which)


@pytest.mark.parametrize('direct',[False,True])
@pytest.mark.parametrize('which',['mixed','alias','symbolic','combined'])
def test_unsupported_runtime_keeps_static_import(monkeypatch,tmp_path,which,direct):
    source=_case(which)
    record=load_runtime_le_carrier(source).metadata['le']
    if which in ('symbolic','combined'):
        fixup=next(f for f in record['fixups'] if f['width']==2)
        assert fixup['applied'] is False and fixup['relocated_value'] is None
    _launch(monkeypatch,tmp_path,source,direct=direct,expect_launch=False)


@pytest.mark.parametrize('direct',[False,True])
def test_uniform32_can_reach_startup(monkeypatch,tmp_path,direct):
    source=le_file()
    assert 'bits' not in load_le(source).metadata['le']['objects'][0]
    assert all(o['bits']==32 for o in load_runtime_le_carrier(source).metadata['le']['objects'])
    _launch(monkeypatch,tmp_path,source,direct=direct,expect_launch=True)


@pytest.mark.parametrize('case',['absent','stale','different'])
def test_source_must_match_before_runtime_classification(tmp_path,monkeypatch,case):
    game = tmp_path / 'LOCAL.EXE'
    raw = le_file()
    game.write_bytes(raw)
    called = []
    def record(_self):
        called.append(True)
        raise ReachedStartup()
    monkeypatch.setattr(RustDOSProbe, 'start', record)
    with Project.create(tmp_path / 'bound.fdb', game, image='le') as app:
        if case == 'absent':
            empty = tmp_path / 'empty'
            empty.mkdir()
            with pytest.raises(FileNotFoundError):
                app.debugger(sys.executable, empty, backend='rust-dos')
        else:
            game.write_bytes(raw + b'1' if case == 'stale' else mixed_le())
            with pytest.raises(ValueError,match='source hash'):
                app.debugger(sys.executable, tmp_path, backend='rust-dos')
    assert not called


def test_flat_loader_uses_verified_input(tmp_path,monkeypatch):
    from fdisbull import le

    seen=[]
    original=le.load_runtime_le_carrier
    def observe(data):
        seen.append(data)
        return original(data)
    monkeypatch.setattr(le,'load_runtime_le_carrier',observe)
    fit=le_file()
    _launch(monkeypatch,tmp_path,fit,direct=False,expect_launch=True)
    assert seen==[fit]
