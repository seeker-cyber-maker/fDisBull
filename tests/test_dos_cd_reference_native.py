"""Same authored C: and D: reads using the explicitly selected DOSBox-X comparator."""
import base64
from hashlib import sha256
import os
from pathlib import Path
import shutil

import pytest

from fdisbull.dos_session import open_session
from fdisbull.project import Project
from support.dos_cd_fixture import check_input, check_result, client, media, record


@pytest.mark.parametrize('kind,mz', [('iso', False), ('ins', True), ('cue', False), ('edge', False)])
def test_same_program_compares_dosbox_cd_data_and_actual_write_refusal(tmp_path, monkeypatch, record_property, kind, mz):
    backend = os.environ.get('FDISBULL_DOSBOX')
    nasm = os.environ.get('NASM') or shutil.which('nasm')
    if os.environ.get('FDISBULL_REQUIRE_CD_REFERENCE') != '1':
        pytest.skip('Select the CD reference profile')
    assert backend and nasm
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    game = tmp_path / 'game'
    game.mkdir()
    target, (cut, done, results) = client(game, nasm, mz)
    if kind == 'edge':
        (game / 'SIDE.DAT').write_bytes(b'SIDE'.ljust(2048, b'\0'))
    disc = media(tmp_path, kind)
    inputs = check_input(disc, kind)
    originals = {f: f.read_bytes() for f in tmp_path.rglob('*') if f.is_file()}

    def read(address, size):
        response = session.call('memory.read', {'address': {'space': 'linear', 'offset': f'0x{address:08X}'},
                                                'length': size})
        data = base64.b64decode(response['data_base64'], validate=True)
        assert len(data) == size
        return data

    def stop(offset):
        ip = (0 if mz else 0x100) + offset
        point = session.breakpoint(f'1000:{ip:04x}')['breakpoint_id']
        try:
            result = session.run(timeout_ms=10000, fast_forward=True)
            assert result['outcome'] == 'breakpoint'
        finally:
            session.delete_breakpoint(point)

    with Project.create(tmp_path / 'reference.fdb', target, **({} if mz else {'image': 'com'})) as project:
        project.analyze(max_instructions=500)
        with open_session(project, backend, game, backend='dosbox', arguments=['-p', 'TEST'], cd_image=disc) as session:
            owner = session.rpc.process
            staged = session.metadata['launch_profile']['cd']['inputs']
            assert staged[0]['sha256'] == inputs['source_sha256']
            assert staged[-1]['sha256'] == inputs['track_sha256']
            base = session.runtime_base
            stop(cut)
            before = read(base + results, 37)
            check_result(before, finished=False)
            psp = int.from_bytes(before[-2:], 'little')
            assert read(psp * 16 + 0x80, 10) == b'\x08 -p TEST\r'
            stop(done)
            observed = read(base + results, 37)
            denied = check_result(observed, finished=True)
            assert denied == (0, 8, 5)
            result = session.run(timeout_ms=10000, fast_forward=True)
            assert result['outcome'] == 'guest_exit'
            assert result['session']['stop_reason']['guest_exit']['requested_exit_code'] == 37
        assert owner.poll() == 0
    assert all(f.read_bytes() == data for f, data in originals.items())
    assert not (game / 'NEW.TXT').exists()
    record(record_property, target, observed, denied, inputs)
    record_property('dosbox_sha256', sha256(Path(backend).read_bytes()).hexdigest())
    record_property('exit_code', 37)
    record_property('owners_reaped', 1)
